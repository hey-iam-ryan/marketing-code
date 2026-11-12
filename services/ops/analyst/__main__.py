"""CLI chạy tay của Analyst (T023).

Chạy từ ``services/ops``::

    python3 -m analyst collect            # thu checkpoint đã đến hạn
    python3 -m analyst collect --dry-run  # xem sẽ thu gì, không gọi mạng/không ghi
    python3 -m analyst weekly             # dựng báo cáo tuần + đề xuất cho Giám đốc
    python3 -m analyst weekly --dry-run   # chỉ in số liệu, không gọi model/không ghi

Chỉ đọc **tên** biến môi trường; không in token. Lỗi cấu hình trả mã 2. Không có vòng
LLM cho việc tất định: ``collect`` chỉ gọi API số liệu, ``weekly`` gọi model tối đa một
lần cho phần đề xuất.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from collections.abc import Mapping
from typing import Any, Optional, Sequence

from analyst.collector import (
    CollectionReport,
    collect_channel,
    collect_due,
    due_checkpoints,
    load_published_videos,
)
from analyst.metrics import YoutubeMetricsClient
from analyst.settings import (
    ENV_TOKEN,
    AnalystSettings,
    access_token_from_env,
    cli_settings_from_env,
)
from analyst.store import ANALYST_PLATFORM_YOUTUBE, AnalystStore
from analyst.weekly import (
    build_weekly_analysis,
    format_weekly_text,
    proposal_outcome_for_week,
    week_start_epoch,
    write_proposals_files,
)

EXIT_OK = 0
EXIT_CONFIG = 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m analyst",
        description="Analyst: thu số liệu YouTube và dựng báo cáo tuần (T023).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("collect", "thu số liệu các checkpoint đã đến hạn"),
        ("weekly", "dựng báo cáo tuần và đề xuất học"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument(
            "--dry-run",
            action="store_true",
            help="chỉ in kế hoạch/kết quả, không gọi mạng và không ghi",
        )
    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    clock: Any = time.time,
    transport: Any = None,
    stdout: Any = None,
    stderr: Any = None,
) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    environment = dict(os.environ) if env is None else env
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr

    try:
        settings = cli_settings_from_env(environment)
    except (TypeError, ValueError) as exc:
        print(f"Cấu hình Analyst không hợp lệ: {exc}", file=err)
        return EXIT_CONFIG

    try:
        now = float(clock())
    except (TypeError, ValueError, OverflowError):
        print("Đồng hồ không hợp lệ", file=err)
        return EXIT_CONFIG

    if args.command == "collect":
        return _collect(settings, environment, now, args.dry_run, transport, out, err)
    if args.command == "weekly":
        return _weekly(settings, environment, now, args.dry_run, out, err)
    return EXIT_CONFIG


def _collect(
    settings: AnalystSettings,
    environment: Mapping[str, str],
    now: float,
    dry_run: bool,
    transport: Any,
    out: Any,
    err: Any,
) -> int:
    token = access_token_from_env(environment)
    if not dry_run and not token:
        print(
            f"Thiếu {ENV_TOKEN} (chỉ cần tên biến; xem docs/credentials.md)",
            file=err,
        )
        return EXIT_CONFIG

    report = CollectionReport()
    try:
        videos = load_published_videos(
            settings.queues, platform=ANALYST_PLATFORM_YOUTUBE, report=report
        )
    except (TypeError, ValueError) as exc:
        print(f"Không đọc được cấu hình hàng đợi: {exc}", file=err)
        return EXIT_CONFIG

    store: Optional[AnalystStore] = None
    try:
        if not dry_run or os.path.exists(settings.db_path):
            store = AnalystStore(settings.db_path)
        if dry_run:
            pending = 0
            for video in videos:
                captured = (
                    store.captured_checkpoints(video.platform, video.video_id)
                    if store is not None
                    else ()
                )
                pending += len(
                    due_checkpoints(
                        video.published_at,
                        now,
                        captured,
                        video.platform,
                    )
                )
            print(
                f"[chạy thử] {len(videos)} video đã đăng, {pending} checkpoint đến hạn"
                f" sẽ được thu (DB {settings.db_path}).",
                file=out,
            )
            _print_skipped(report, out)
            return EXIT_OK

        assert store is not None
        client = YoutubeMetricsClient(token, transport=transport)
        result = collect_due(store, videos, client.fetch_video, now, report=report)
        channel = collect_channel(store, client.fetch_channel, now)
        print(f"Đã thu: {result.summary()}.", file=out)
        if channel is None:
            print("Chưa có số liệu kênh (subscriber/giờ xem) trong lượt này.", file=out)
        _print_skipped(report, out)
        return EXIT_OK
    except sqlite3.Error:
        print(f"Không mở hoặc ghi được {settings.db_path}", file=err)
        return EXIT_CONFIG
    finally:
        if store is not None:
            store.close()


def _weekly(
    settings: AnalystSettings,
    environment: Mapping[str, str],
    now: float,
    dry_run: bool,
    out: Any,
    err: Any,
) -> int:
    if not os.path.exists(settings.db_path):
        print(
            f"Chưa có DB Analyst tại {settings.db_path}; chạy 'python3 -m analyst collect' trước",
            file=err,
        )
        return EXIT_CONFIG
    store: Optional[AnalystStore] = None
    try:
        store = AnalystStore(settings.db_path)
        outcome = proposal_outcome_for_week(
            store,
            now,
            timezone=settings.timezone,
            env=environment,
            dry_run=dry_run,
            write_files=False,
            proposals_dir=settings.proposals_dir,
        )
        analysis = build_weekly_analysis(
            store, now, timezone=settings.timezone, proposals=outcome
        )
        if not dry_run:
            written = write_proposals_files(
                settings.proposals_dir,
                outcome,
                analysis,
                week_start_epoch(now, settings.timezone),
                settings.timezone,
            )
            for path in written:
                print(f"Đã ghi đề xuất: {path}", file=out)
        print(format_weekly_text(analysis), file=out)
        return EXIT_OK
    except sqlite3.Error:
        print(f"Không đọc được DB Analyst tại {settings.db_path}", file=err)
        return EXIT_CONFIG
    finally:
        if store is not None:
            store.close()


def _print_skipped(report: CollectionReport, out: Any) -> None:
    if report.skipped_videos:
        print(f"Bỏ qua {report.skipped_videos} video thiếu mã/mốc đăng.", file=out)
    if report.skipped_queues:
        print(
            "Bỏ qua DB hàng đợi không đọc được: "
            + ", ".join(sorted(report.skipped_queues))
            + ".",
            file=out,
        )


if __name__ == "__main__":
    raise SystemExit(main())
