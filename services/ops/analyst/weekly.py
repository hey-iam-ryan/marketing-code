"""Dựng phần Analyst cho báo cáo tuần và ghi đề xuất cho Giám đốc (T023).

Phần số liệu hoàn toàn tất định, đọc từ SQLite của Analyst. Phần đề xuất gọi vai trò
``cheap`` tối đa một lần mỗi tuần; hết hạn mức thì bỏ qua đề xuất nhưng **không** làm mất
số liệu. Không có đường đăng bài hay thông báo mới: kết quả chỉ đi vào báo cáo tuần T022
và hai tệp trong ``ANALYST_PROPOSALS_DIR`` (JSON + văn bản tiếng Việt) để Giám đốc duyệt.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
from collections.abc import Callable, Mapping
from typing import Any, Optional

from analyst.proposals import (
    PROPOSAL_CANDIDATE,
    PROPOSAL_REJECTED,
    PROPOSAL_TO_TEST,
    Proposal,
    ProposalOutcome,
    format_proposals_document,
    format_proposals_text,
    generate_proposals,
    skipped,
)
from analyst.scoring import (
    MONETISATION_SUBSCRIBERS,
    MONETISATION_WATCH_HOURS,
    WEEK_SECONDS,
    Ranking,
    VideoPerformance,
    load_weekly_performances,
    monetisation_progress,
    rank,
)
from analyst.settings import AnalystSettings, require_timezone
from analyst.store import ANALYST_PLATFORM_YOUTUBE, AnalystStore

WEEKLY_VERSION = 1
MAX_REPORT_LINES = 24

SectionSource = Callable[[float], Optional[Mapping[str, Any]]]


def week_start_epoch(now: float, timezone: str) -> float:
    """Mốc 00:00 Thứ Hai (giờ địa phương) của tuần chứa ``now``."""
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise TypeError("now phải là số epoch giây")
    tz = require_timezone(timezone)
    local = dt.datetime.fromtimestamp(float(now), tz)
    monday = (local - dt.timedelta(days=local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return float(monday.timestamp())


def build_weekly_analysis(
    store: AnalystStore,
    now: float,
    *,
    timezone: str = "Asia/Saigon",
    proposals: Optional[ProposalOutcome] = None,
    platform: str = ANALYST_PLATFORM_YOUTUBE,
) -> dict[str, Any]:
    """Dict số liệu tuần (JSON-able) kèm các dòng tiếng Việt cho báo cáo."""
    if not isinstance(store, AnalystStore):
        raise TypeError("store phải là AnalystStore")
    tz = require_timezone(timezone)
    performances = load_weekly_performances(store, now, platform=platform)
    ranking = rank(performances)
    monetisation = monetisation_progress(store.latest_channel_snapshot())
    top = [item.to_dict() for item in ranking.top]
    bottom = [item.to_dict() for item in ranking.bottom]
    all_videos = sorted(
        performances, key=lambda item: (-item.score, item.video_id)
    )
    lines = _report_lines(ranking, monetisation, proposals)
    return {
        "version": WEEKLY_VERSION,
        "generated_at": float(now),
        "timezone": timezone,
        "window": {
            "seconds": int(WEEK_SECONDS),
            "from": float(now) - WEEK_SECONDS,
            "to": float(now),
        },
        "videos_considered": len(performances),
        "top": top,
        "bottom": bottom,
        "videos": [item.to_dict() for item in all_videos],
        "monetisation": monetisation,
        "proposals": None if proposals is None else proposals.to_dict(),
        "lines": lines,
    }


def format_weekly_text(analysis: Mapping[str, Any]) -> str:
    """Văn bản tiếng Việt cho CLI/kiểm tra tay (cùng nội dung với phần báo cáo)."""
    if not isinstance(analysis, Mapping):
        raise TypeError("analysis phải là mapping")
    lines = analysis.get("lines")
    if not isinstance(lines, list):
        raise ValueError("analysis thiếu lines")
    return "\n".join(str(line) for line in lines)


def proposal_outcome_for_week(
    store: AnalystStore,
    now: float,
    *,
    timezone: str = "Asia/Saigon",
    env: Optional[Mapping[str, str]] = None,
    client: Any = None,
    dry_run: bool = False,
    write_files: bool = True,
    proposals_dir: Optional[str] = None,
) -> ProposalOutcome:
    """Lấy đề xuất của tuần: tái dùng kết quả đã lưu, hoặc gọi model một lần.

    Kết quả ``ok`` được lưu theo ``week_start`` nên chạy lại trong cùng tuần không đổi
    "một thay đổi" đã chọn. Kết quả bỏ qua (quota/lỗi) không được lưu để lần sau thử lại.
    """
    if not isinstance(store, AnalystStore):
        raise TypeError("store phải là AnalystStore")
    week_start = week_start_epoch(now, timezone)
    stored = store.get_proposal_run(week_start)
    if stored is not None:
        outcome = _outcome_from_dict(stored)
        if outcome is not None:
            return outcome
    if dry_run:
        return skipped("dry-run")

    numbers = build_weekly_analysis(store, now, timezone=timezone, proposals=None)
    if client is None:
        client = build_cheap_client(env if env is not None else os.environ)
    outcome = generate_proposals(numbers, client)
    if outcome.status == "ok":
        store.save_proposal_run(week_start, outcome.to_dict(), float(now))
        if write_files and proposals_dir:
            write_proposals_files(
                proposals_dir, outcome, numbers, week_start, timezone
            )
    return outcome


def write_proposals_files(
    proposals_dir: str,
    outcome: ProposalOutcome,
    analysis: Mapping[str, Any],
    week_start: float,
    timezone: str,
) -> list[str]:
    """Ghi ``YYYY-MM-DD-proposals.json`` + ``.txt``; lỗi ghi tệp không làm hỏng báo cáo."""
    if not isinstance(proposals_dir, str) or not proposals_dir.strip():
        return []
    tz = require_timezone(timezone)
    local_date = dt.datetime.fromtimestamp(float(week_start), tz).date().isoformat()
    payload = {
        "version": 1,
        "week_start": float(week_start),
        "date": local_date,
        "timezone": timezone,
        "numbers": {
            "videos_considered": analysis.get("videos_considered"),
            "top": analysis.get("top"),
            "bottom": analysis.get("bottom"),
            "monetisation": analysis.get("monetisation"),
        },
        "proposals": outcome.to_dict(),
    }
    document = format_proposals_document(
        outcome,
        generated_at=dt.datetime.fromtimestamp(float(week_start), tz).strftime(
            "%d/%m/%Y"
        ),
    )
    written: list[str] = []
    try:
        os.makedirs(proposals_dir, exist_ok=True)
    except OSError:
        return []
    for extension, text in (
        ("json", json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"),
        ("txt", document),
    ):
        target = os.path.join(proposals_dir, f"{local_date}-proposals.{extension}")
        if _write_atomic(target, text):
            written.append(target)
    return written


def section_source_from_env(
    settings: AnalystSettings,
    *,
    env: Optional[Mapping[str, str]] = None,
    client: Any = None,
) -> SectionSource:
    """Tạo hàm ``section(now)`` cho ``ReportRunner``; DB thiếu thì trả ``None``.

    Chỉ được gọi khi ``ANALYST_ENABLED`` bật. Mọi lỗi DB được để nơi gọi (reports.py)
    bắt và bỏ phần Analyst, báo cáo T022 vẫn gửi bình thường.
    """
    if not isinstance(settings, AnalystSettings):
        raise TypeError("settings phải là AnalystSettings")
    environment = os.environ if env is None else env

    def section(now: float) -> Optional[Mapping[str, Any]]:
        if not os.path.exists(settings.db_path):
            return None
        store = AnalystStore(settings.db_path)
        try:
            outcome = proposal_outcome_for_week(
                store,
                now,
                timezone=settings.timezone,
                env=environment,
                client=client,
                proposals_dir=settings.proposals_dir,
            )
            return build_weekly_analysis(
                store, now, timezone=settings.timezone, proposals=outcome
            )
        finally:
            store.close()

    return section


def build_cheap_client(env: Mapping[str, str]) -> Any:
    """Dựng client vai trò ``cheap`` từ tên biến môi trường; thiếu cấu hình -> ``None``."""
    try:
        from content.llm import ModelConfigError, role_client_from_env
    except Exception:
        return None
    try:
        return role_client_from_env("cheap", environ=env)
    except ModelConfigError:
        return None


def _report_lines(
    ranking: Ranking,
    monetisation: Mapping[str, object],
    proposals: Optional[ProposalOutcome],
) -> list[str]:
    lines = ["Phân tích tuần (YouTube, 7 ngày):"]
    if not ranking.top and not ranking.bottom:
        lines.append("- Chưa có video nào đủ số liệu trong tuần.")
    else:
        lines.extend(_ranking_lines("Top", ranking.top))
        lines.extend(_ranking_lines("Bottom", ranking.bottom))
    lines.append(_monetisation_line(monetisation))
    if proposals is None:
        lines.append("- Đề xuất: chưa tạo trong lượt này.")
    else:
        lines.extend(format_proposals_text(proposals))
    return lines[:MAX_REPORT_LINES]


def _ranking_lines(label: str, items: tuple[VideoPerformance, ...]) -> list[str]:
    if not items:
        return [f"- {label}: chưa đủ video để xếp hạng."]
    lines = []
    for index, item in enumerate(items, start=1):
        title = item.title or item.video_id
        details = []
        if item.views is not None:
            details.append(f"{_format_int(item.views)} lượt xem")
        if item.retention is not None:
            details.append(f"giữ chân {_format_percent(item.retention)}")
        details.append(f"mốc {item.checkpoint or '?'}")
        lines.append(f'- {label} {index}: “{title}” — ' + ", ".join(details))
    return lines


def _monetisation_line(monetisation: Mapping[str, object]) -> str:
    subscribers = monetisation.get("subscribers")
    watch_hours = monetisation.get("watch_hours")
    if subscribers is None and watch_hours is None:
        return "- Tiến độ kiếm tiền: chưa có số liệu người đăng ký và giờ xem."
    parts = []
    if isinstance(subscribers, int):
        percent = monetisation.get("subscribers_percent")
        parts.append(
            f"người đăng ký {_format_int(subscribers)}/"
            f"{_format_int(MONETISATION_SUBSCRIBERS)} ({_format_percent(percent)})"
        )
    else:
        parts.append("chưa có số người đăng ký")
    if isinstance(watch_hours, (int, float)):
        percent = monetisation.get("watch_hours_percent")
        parts.append(
            f"giờ xem 365 ngày {_format_number(float(watch_hours))}/"
            f"{_format_int(MONETISATION_WATCH_HOURS)} ({_format_percent(percent)})"
        )
    else:
        parts.append("chưa có giờ xem")
    return "- Tiến độ kiếm tiền: " + " · ".join(parts) + "."


def _format_int(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def _format_number(value: float) -> str:
    if float(value).is_integer():
        return _format_int(int(value))
    return f"{value:.1f}".replace(".", ",")


def _format_percent(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "chưa rõ"
    return f"{float(value):.1f}".replace(".", ",") + "%"


def _outcome_from_dict(payload: Mapping[str, Any]) -> Optional[ProposalOutcome]:
    try:
        status = payload["status"]
        reason = payload.get("reason", "")
        proposals_raw = payload.get("proposals", [])
        to_test_raw = payload.get("to_test")
        if status not in ("ok", "skipped") or not isinstance(reason, str):
            return None
        proposals: list[Proposal] = []
        if isinstance(proposals_raw, list):
            for entry in proposals_raw:
                item = _proposal_from_dict(entry)
                if item is None:
                    return None
                proposals.append(item)
        to_test = None
        if to_test_raw is not None:
            to_test = _proposal_from_dict(to_test_raw)
            if to_test is None:
                return None
        return ProposalOutcome(
            status=status,
            reason=reason,
            proposals=tuple(proposals),
            to_test=to_test,
        )
    except (KeyError, TypeError, ValueError):
        return None


def _proposal_from_dict(entry: object) -> Optional[Proposal]:
    if not isinstance(entry, Mapping):
        return None
    rule = entry.get("rule")
    change = entry.get("change")
    rationale = entry.get("rationale", "")
    evidence = entry.get("evidence_video_ids", [])
    supporting = entry.get("supporting_videos")
    status = entry.get("status")
    if (
        not isinstance(rule, str)
        or not isinstance(change, str)
        or not isinstance(rationale, str)
        or not isinstance(evidence, list)
        or not all(isinstance(item, str) for item in evidence)
        or isinstance(supporting, bool)
        or not isinstance(supporting, int)
        or status not in (PROPOSAL_TO_TEST, PROPOSAL_CANDIDATE, PROPOSAL_REJECTED)
    ):
        return None
    return Proposal(
        rule=rule,
        change=change,
        rationale=rationale,
        evidence_video_ids=tuple(evidence),
        supporting_videos=supporting,
        status=status,
    )


def _write_atomic(path: str, text: str) -> bool:
    directory = os.path.dirname(path) or "."
    try:
        fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=".analyst-", suffix=".tmp")
    except OSError:
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        return True
    except OSError:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return False
