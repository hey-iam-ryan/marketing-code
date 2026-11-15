"""CLI chạy tay của Planner (T020).

Chạy từ ``services/ops``::

    python3 -m planner --candidates candidates.json   # dry-run, không gọi mạng
    python3 -m planner --fetch                        # lấy trend trực tiếp rồi dry-run
    python3 -m planner --apply                        # tạo Issue trong repo nội dung

Mặc định là **dry-run**: chỉ in kế hoạch, thẻ Kanban và tin nhắn sẵn sàng cho ``#duyệt``;
không ghi GitHub, không gửi Telegram. ``--apply`` cần token ``PLANNER_GITHUB_TOKEN`` trong
``ops.env`` ngoài repo; ``PLANNER_REPO`` để trống thì dùng repo mặc định. Thiếu token thì
từ chối với mã thoát khác 0 và không in giá trị token. Không lệnh nào tự đặt thẻ sang
``tt:ready`` hay tự đăng nội dung.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from content.http import DEFAULT_TIMEOUT_SECONDS, Transport, default_transport
from content.sources import Candidate, fetch_candidates
from planner.cards import KanbanCard, render_cards
from planner.github import (
    PlannerGitHubError,
    apply_cards,
    validate_repo,
)
from planner.plan import build_plan, format_plan_message
from planner.settings import (
    ENV_REPO,
    PlannerSettings,
    planner_settings_from_env,
    token_from_env,
)
from planner.trends import detect_trends

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_APPLY = 1
MAX_CANDIDATES = 50
ENV_CANDIDATES = "PLANNER_CANDIDATES"


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"phải là số nguyên, nhận {value!r}") from None
    if number < 1:
        raise argparse.ArgumentTypeError("phải >= 1")
    return number


def _positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"phải là số, nhận {value!r}") from None
    if number <= 0:
        raise argparse.ArgumentTypeError("phải > 0")
    return number


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m planner",
        description="Phát hiện trend và lập kế hoạch tuần cho kênh VN (T020).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="tạo Issue trong PLANNER_REPO (mặc định chỉ dry-run, không gọi GitHub)",
    )
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="lấy ứng viên từ content.sources khi dry-run (mặc định dry-run không gọi mạng)",
    )
    parser.add_argument(
        "--candidates",
        metavar="PATH",
        help="tệp JSON ứng viên (mặc định đọc PLANNER_CANDIDATES); tránh mọi lời gọi mạng",
    )
    parser.add_argument(
        "--recent",
        metavar="PATH",
        help="tệp JSON danh sách tiêu đề/URL đã lên kế hoạch gần đây để khử trùng",
    )
    parser.add_argument(
        "--slots",
        type=_positive_int,
        metavar="N",
        help="số slot tuần này (1–5; mặc định đọc PLANNER_SLOTS)",
    )
    parser.add_argument(
        "--timeout",
        type=_positive_float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"timeout mỗi lời gọi mạng (mặc định {DEFAULT_TIMEOUT_SECONDS:g} giây)",
    )
    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    clock: Any = time.time,
    transport: Optional[Transport] = None,
    stdout: Any = None,
    stderr: Any = None,
) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    environment = dict(os.environ) if env is None else env
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr

    try:
        settings = planner_settings_from_env(environment)
    except (TypeError, ValueError) as exc:
        print(f"Cấu hình Planner không hợp lệ: {exc}", file=err)
        return EXIT_CONFIG

    if args.slots is not None:
        try:
            settings = replace(settings, slots=args.slots)
        except ValueError as exc:
            print(f"Cấu hình Planner không hợp lệ: {exc}", file=err)
            return EXIT_CONFIG

    token = ""
    if args.apply:
        if not settings.repo:
            print(
                f"Từ chối --apply: thiếu {ENV_REPO} (chỉ dry-run khi chưa cấu hình repo).",
                file=err,
            )
            return EXIT_CONFIG
        try:
            validate_repo(settings.repo)
        except ValueError as exc:
            print(f"Từ chối --apply: {exc}", file=err)
            return EXIT_CONFIG
        token = token_from_env(environment)
        if not token:
            print(
                "Từ chối --apply: thiếu PLANNER_GITHUB_TOKEN"
                " (đặt trong ops.env ngoài repo, quyền 600).",
                file=err,
            )
            return EXIT_CONFIG
        print(f"Planner --apply sẽ ghi Issue vào {settings.repo}.", file=err)

    try:
        now = float(clock())
    except (TypeError, ValueError, OverflowError):
        print("Đồng hồ không hợp lệ", file=err)
        return EXIT_CONFIG

    candidates: Sequence[Candidate] = ()
    scores: dict[str, int] = {}
    warnings: list[str] = []
    candidate_path = args.candidates or _env_text(environment, ENV_CANDIDATES)

    try:
        if candidate_path:
            candidates, scores = load_candidates(candidate_path)
        elif args.fetch or args.apply:
            fetched = fetch_candidates(
                transport or default_transport(),
                limit=min(MAX_CANDIDATES, max(10, settings.slots * 3)),
                rss_feeds=settings.rss_feeds,
                timeout=args.timeout,
            )
            candidates = fetched.candidates
            warnings.extend(fetched.warnings)
        else:
            warnings.append(
                "chưa có ứng viên: dùng --candidates, --fetch hoặc PLANNER_CANDIDATES"
            )
    except (OSError, ValueError, TypeError) as exc:
        print(f"Không đọc được ứng viên: {exc}", file=err)
        return EXIT_CONFIG

    recent_values: list[object] = []
    if args.recent:
        try:
            recent_values = load_recent(args.recent)
        except (OSError, ValueError, TypeError) as exc:
            print(f"Không đọc được danh sách gần đây: {exc}", file=err)
            return EXIT_CONFIG

    trends = detect_trends(
        candidates,
        bible=settings.bible,
        scores=scores,
        recent=recent_values,
        allowed_domains=settings.allowed_domains,
    )
    plan = build_plan(
        trends,
        settings,
        reference_epoch=now,
        extra_warnings=warnings,
    )

    print(format_plan_message(plan), file=out)
    _print_warnings(plan.warnings, err)
    _print_quarantine(plan.quarantined, err)

    cards = render_cards(plan)
    if args.apply:
        return _apply(settings, token, cards, transport, out, err)
    _print_cards(cards, out)
    return EXIT_OK


def _apply(
    settings: PlannerSettings,
    token: str,
    cards: Sequence[KanbanCard],
    transport: Optional[Transport],
    out: Any,
    err: Any,
) -> int:
    if not cards:
        print("Không có thẻ nào để tạo (thiếu ứng viên trend).", file=out)
        print("Đã tạo: 0 · Bỏ qua: 0 · Lỗi: 0", file=out)
        return EXIT_OK
    try:
        report = apply_cards(
            transport or default_transport(),
            repo=settings.repo,
            token=token,
            cards=cards,
        )
    except (PlannerGitHubError, ValueError, TypeError) as exc:
        print(f"Tạo Issue thất bại: {exc}", file=err)
        return EXIT_APPLY
    for issue in report.created:
        print(f"Đã tạo Issue #{issue.number}: {issue.title}", file=out)
    for skipped in report.skipped:
        print(
            f"Bỏ qua Issue #{skipped.number} (đã có {skipped.marker}).",
            file=out,
        )
    for failure in report.failed:
        print(f"Lỗi {failure.marker}: {failure.reason}", file=err)
    created_count, skipped_count, failed_count = report.counts()
    print(
        f"Đã tạo: {created_count} · Bỏ qua: {skipped_count}"
        f" · Lỗi: {failed_count}",
        file=out,
    )
    return EXIT_OK if report.ok else EXIT_APPLY


def _print_cards(cards: Sequence[KanbanCard], out: Any) -> None:
    if not cards:
        print("\nKhông có thẻ Kanban nào (thiếu ứng viên trend).", file=out)
        return
    print(f"\n=== Thẻ Kanban sẽ tạo ({len(cards)}) ===", file=out)
    for card in cards:
        print(f"\n--- {card.title}", file=out)
        print(f"Labels: {', '.join(card.labels)}", file=out)
        print(card.body, file=out)


def _print_warnings(warnings: Sequence[str], err: Any) -> None:
    for warning in warnings:
        print(f"Cảnh báo: {warning}", file=err)


def _print_quarantine(quarantined: Sequence[object], err: Any) -> None:
    if not quarantined:
        return
    print(
        f"Cảnh báo: cách ly {len(quarantined)} mục trend không an toàn"
        " (không đưa vào kế hoạch).",
        file=err,
    )
    reasons = Counter(
        str(getattr(item, "reason", "không rõ lý do")) for item in quarantined
    )
    for reason, count in sorted(reasons.items()):
        print(f"- {reason}: {count}", file=err)


def load_candidates(path: str) -> tuple[tuple[Candidate, ...], dict[str, int]]:
    """Đọc fixture JSON; mọi trường lạ bị bỏ, trường bắt buộc sai thì từ chối."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("candidates")
    if not isinstance(raw, list):
        raise ValueError("JSON phải là danh sách ứng viên hoặc object có 'candidates'")
    if len(raw) > MAX_CANDIDATES:
        raise ValueError(f"tối đa {MAX_CANDIDATES} ứng viên mỗi lượt")

    candidates: list[Candidate] = []
    scores: dict[str, int] = {}
    for index, row in enumerate(raw, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"ứng viên {index} phải là object")
        title = row.get("title")
        url = row.get("url")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"ứng viên {index} thiếu 'title'")
        if not isinstance(url, str) or not url.strip():
            raise ValueError(f"ứng viên {index} thiếu 'url'")
        summary = row.get("summary", "")
        publisher = row.get("publisher", "")
        if not isinstance(summary, str) or not isinstance(publisher, str):
            raise ValueError(f"ứng viên {index}: 'summary'/'publisher' phải là chuỗi")
        candidates.append(
            Candidate(
                title=title.strip(),
                summary=summary.strip(),
                url=url.strip(),
                publisher=publisher.strip(),
            )
        )
        if "score" in row and row["score"] is not None:
            score = row["score"]
            if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5:
                raise ValueError(f"ứng viên {index}: 'score' phải là số nguyên 1–5")
            scores[f"c{index}"] = score
    return tuple(candidates), scores


def load_recent(path: str) -> list[object]:
    """Đọc danh sách mục đã lên kế hoạch gần đây (chuỗi hoặc object title/url)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("JSON phải là danh sách tiêu đề/URL hoặc object title/url")
    recent: list[object] = []
    for index, row in enumerate(raw, start=1):
        if isinstance(row, str):
            recent.append(row)
            continue
        if isinstance(row, dict) and (
            isinstance(row.get("title"), str) or isinstance(row.get("url"), str)
        ):
            recent.append(row)
            continue
        raise ValueError(f"mục gần đây {index} phải là chuỗi hoặc object title/url")
    return recent


def _env_text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} phải là chuỗi")
    return value.strip()


if __name__ == "__main__":
    raise SystemExit(main())
