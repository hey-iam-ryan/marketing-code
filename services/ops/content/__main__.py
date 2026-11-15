"""CLI thủ công của gói ``content`` (T030).

Chạy từ ``services/ops``::

    python3 -m content stories --limit 10 --top 5
    python3 -m content assets-check /packages/vn-0001
    python3 -m content assets-fetch --package /packages/vn-0001 --query "Tên sự kiện"

``stories`` là lệnh nghiệm thu thật của Giám đốc: lấy 10 ứng viên và in top 5 kèm
tình tiết đã kiểm chứng. Không in key; key/model chỉ đọc theo **tên** biến môi trường
``OPENROUTER_API_KEY`` và ``MODEL_CHEAP``.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path
from content import assets
from content.http import DEFAULT_TIMEOUT_SECONDS, Transport, default_transport, wikimedia_throttled
from content.pipeline import DEFAULT_CANDIDATES, DEFAULT_TOP, StoryRun, source_stories
from content.scoring import (
    ENV_MAX_REQUESTS,
    ModelConfigError,
    OpenRouterClient,
    ScoringError,
    client_from_env,
)
from content.sources import DEFAULT_RSS_FEEDS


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


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"ngày phải dạng YYYY-MM-DD, nhận {value!r}") from None


def _rss_feeds(raw: list[str] | None, environ: dict[str, str]) -> list[str] | None:
    if raw:
        return raw
    configured = (environ.get("STORY_RSS_FEEDS") or "").strip()
    if configured:
        return [feed.strip() for feed in configured.split(",") if feed.strip()]
    return list(DEFAULT_RSS_FEEDS)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m content",
        description="Tìm chuyện, kiểm chứng 2 nguồn và quản lý tài nguyên có giấy phép (T030).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    stories = sub.add_parser("stories", help="lấy ứng viên và in top chuyện đã kiểm chứng")
    stories.add_argument("--limit", type=_positive_int, default=DEFAULT_CANDIDATES,
                         help=f"số ứng viên cần lấy (mặc định {DEFAULT_CANDIDATES})")
    stories.add_argument("--top", type=_positive_int, default=DEFAULT_TOP,
                         help=f"số chuyện in ra (mặc định {DEFAULT_TOP})")
    stories.add_argument("--rss", action="append", metavar="URL",
                         help="feed RSS/Atom (lặp lại được); mặc định đọc STORY_RSS_FEEDS hoặc danh sách mẫu")
    stories.add_argument("--language", default="en", help="mã ngôn ngữ Wikipedia (mặc định en)")
    stories.add_argument("--today", type=_iso_date, help="ngày cho Wikipedia (YYYY-MM-DD)")
    stories.add_argument("--no-wikipedia", action="store_true", help="không lấy ứng viên từ Wikipedia (vẫn tra Wikipedia API để lấy nguồn đối chiếu)")
    stories.add_argument("--max-requests", type=_positive_int, default=None,
                         help=f"trần request LLM của lượt chạy (mặc định đọc {ENV_MAX_REQUESTS})")
    stories.add_argument("--timeout", type=_positive_float, default=DEFAULT_TIMEOUT_SECONDS)
    stories.add_argument("--json", action="store_true", help="in JSON cho máy đọc")

    check = sub.add_parser("assets-check", help="kiểm tra sidecar tài nguyên thủ công của một gói")
    check.add_argument("package", type=Path, help="thư mục gói, ví dụ /packages/vn-0001")
    check.add_argument("--json", action="store_true")

    fetch = sub.add_parser("assets-fetch", help="tải một tệp Wikimedia Commons có giấy phép")
    fetch.add_argument("--package", type=Path, required=True, help="thư mục gói đích")
    fetch.add_argument("--query", required=True, help="từ khóa tìm trên Commons")
    fetch.add_argument("--limit", type=_positive_int, default=5)
    fetch.add_argument("--max-bytes", type=_positive_int, default=assets.DEFAULT_MAX_BYTES)
    fetch.add_argument("--timeout", type=_positive_float, default=DEFAULT_TIMEOUT_SECONDS)
    fetch.add_argument("--json", action="store_true")
    return parser


def _print_warnings(warnings: tuple[str, ...], err) -> None:
    for warning in warnings:
        print(f"⚠️  {warning}", file=err)


def _print_stories(run: StoryRun, out) -> None:
    print(f"Ứng viên đã lấy: {run.candidates_seen}", file=out)
    if not run.stories:
        print("Không có chuyện nào đủ điều kiện (fact ≥ 2 nguồn khác tên miền).", file=out)
        return
    print(f"Top {len(run.stories)}:", file=out)
    for rank, story in enumerate(run.stories, start=1):
        print(f"\n{rank}. [{story.score}/5] {story.candidate.title}", file=out)
        print(f"   Nguồn: {story.candidate.url}", file=out)
        print(f"   Vì sao: {story.reason}", file=out)
        print("   Tình tiết đã kiểm chứng:", file=out)
        for fact in story.facts:
            print(f"   - {fact.text}", file=out)
            for source in fact.sources:
                print(f"     · {source}", file=out)


def _run_stories(args, *, transport: Transport, environ: dict[str, str], out, err) -> int:
    if args.max_requests is not None:
        environ = {**environ, ENV_MAX_REQUESTS: str(args.max_requests)}
    try:
        client: OpenRouterClient = client_from_env(transport, environ=environ)
    except ModelConfigError as exc:
        print(f"❌ {exc}", file=err)
        return 2

    try:
        run = source_stories(
            transport,
            client,
            limit=args.limit,
            top=args.top,
            rss_feeds=_rss_feeds(args.rss, environ),
            include_wikipedia=not args.no_wikipedia,
            day=args.today,
            language=args.language,
            timeout=args.timeout,
        )
    except (ScoringError, OSError, ValueError) as exc:
        print(f"❌ {exc}", file=err)
        return 1

    _print_warnings(run.warnings, err)
    if args.json:
        print(json.dumps(run.as_dict(), ensure_ascii=False, indent=2), file=out)
    else:
        _print_stories(run, out)
    return 0 if run.stories else 1


def _run_assets_check(args, *, out, err) -> int:
    try:
        report = assets.validate_assets(args.package)
    except (assets.AssetError, OSError, ValueError) as exc:
        print(f"❌ {exc}", file=err)
        return 1
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2), file=out)
    else:
        for error in report.errors:
            print(f"❌ {error}", file=out)
        for warning in report.warnings:
            print(f"⚠️  {warning}", file=out)
        if report.ok:
            print(f"✅ {len(report.assets)} tài nguyên hợp lệ trong {report.sidecar}", file=out)
    return 0 if report.ok else 1


def _run_assets_fetch(args, *, transport: Transport, out, err) -> int:
    try:
        asset = assets.fetch_commons_asset(
            transport,
            args.package / "assets",
            args.query,
            limit=args.limit,
            max_bytes=args.max_bytes,
            timeout=args.timeout,
        )
        sidecar = assets.record_auto_asset(args.package, asset)
    except (assets.AssetError, OSError, ValueError) as exc:
        print(f"❌ {exc}", file=err)
        return 1
    payload = asset.record() | {"sidecar": str(sidecar)}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=out)
    else:
        print(f"✅ Đã tải {asset.file}", file=out)
        print(f"   Nguồn: {asset.source}", file=out)
        print(f"   Giấy phép: {asset.license} ({asset.license_name})", file=out)
        print(f"   Sidecar: {sidecar}", file=out)
    return 0


def main(
    argv: list[str] | None = None,
    *,
    transport: Transport | None = None,
    environ: dict[str, str] | None = None,
    out=None,
    err=None,
) -> int:
    """Điểm vào test được: transport và môi trường đều injectable, không có mạng trong test."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    environment = dict(os.environ if environ is None else environ)
    output = out or sys.stdout
    errors = err or sys.stderr
    real_transport = wikimedia_throttled(default_transport()) if transport is None else transport

    if args.command == "stories":
        return _run_stories(
            args, transport=real_transport, environ=environment, out=output, err=errors
        )
    if args.command == "assets-check":
        return _run_assets_check(args, out=output, err=errors)
    if args.command == "assets-fetch":
        return _run_assets_fetch(args, transport=real_transport, out=output, err=errors)
    parser.error(f"lệnh không hỗ trợ: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
