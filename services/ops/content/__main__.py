"""CLI thủ công của gói ``content`` (T030).

Chạy từ ``services/ops``::

    python3 -m content stories --limit 10 --top 5 [--save <file ngoài repo>]
    python3 -m content cards --from <file> --pick 1,3,4 [--apply]
    python3 -m content assets-check /packages/vn-0001
    python3 -m content assets-fetch --package /packages/vn-0001 --query "Tên sự kiện"

``stories`` là lệnh nghiệm thu thật của Giám đốc: lấy 10 ứng viên và in top 5 kèm
tình tiết đã kiểm chứng. ``cards`` dựng thẻ ``tt:inbox`` có label ``loai:noi-dung`` trong
repo nội dung từ đúng file ``stories --save``; mặc định chỉ in, ``--apply`` mới tạo Issue
và tự tính ``content_id`` từ các thẻ nội dung hiện có (marker ẩn chống tạo trùng). Không lệnh nào tự đặt
``tt:ready`` hay tự đăng. Không in key; key/model chỉ đọc theo **tên** biến môi trường
``OPENROUTER_API_KEY``, ``MODEL_CHEAP``, ``PLANNER_GITHUB_TOKEN``.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import date
from pathlib import Path
from content import assets
from content.http import DEFAULT_TIMEOUT_SECONDS, Transport, default_transport, gdelt_throttled, wikimedia_throttled
from content.pipeline import DEFAULT_CANDIDATES, DEFAULT_TOP, StoryRun, source_stories
from content.scoring import (
    ENV_MAX_REQUESTS,
    ModelConfigError,
    OpenRouterClient,
    ScoringError,
    client_from_env,
)
from content.sources import DEFAULT_RSS_FEEDS
from content.trends import TrendConfig
from planner.labels import CONTENT_LABEL, DEFAULT_CONTENT_REPO

ENV_PLANNER_REPO = "PLANNER_REPO"
ENV_PLANNER_TOKEN = "PLANNER_GITHUB_TOKEN"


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
    stories.add_argument("--save", metavar="PATH",
                         help="ghi kết quả JSON ra PATH ngoài repo (để Giám đốc chọn)")

    cards = sub.add_parser(
        "cards",
        help="dựng thẻ nội dung có label loai:noi-dung từ chuyện đã chọn",
    )
    cards.add_argument("--from", dest="source", type=Path, required=True, metavar="PATH",
                       help="tệp JSON của `stories --save` (hoặc `stories --json`)")
    cards.add_argument("--pick", required=True, metavar="1,3,4",
                       help="index chuyện Giám đốc chấp nhận, cách nhau dấu phẩy")
    cards.add_argument("--start-id", metavar="vn-0001",
                       help="content_id đầu cho dry-run (mặc định vn-0001);"
                       " --apply tự tính từ GitHub")
    cards.add_argument("--apply", action="store_true",
                       help="tạo Issue thật trong PLANNER_REPO (mặc định chỉ in)")
    cards.add_argument("--timeout", type=_positive_float, default=DEFAULT_TIMEOUT_SECONDS)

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
        label = f"{story.score}/5"
        if story.trend_score:
            label += f" · xu hướng {story.trend_score:.2f}"
        print(f"\n{rank}. [{label}] {story.candidate.title}", file=out)
        print(f"   Nguồn: {story.candidate.url}", file=out)
        if story.trend_sources:
            print(f"   Nguồn xu hướng: {', '.join(story.trend_sources)}", file=out)
        print(f"   Vì sao: {story.reason}", file=out)
        if story.hook_detail:
            print(f"   Chi tiết lạ (có nguồn): {story.hook_detail}", file=out)
        print("   Tình tiết đã kiểm chứng:", file=out)
        for fact in story.facts:
            print(f"   - {fact.text}", file=out)
            for source in fact.sources:
                print(f"     · {source}", file=out)


def _run_stories(args, *, transport: Transport, environ: dict[str, str], out, err) -> int:
    if args.max_requests is not None:
        environ = {**environ, ENV_MAX_REQUESTS: str(args.max_requests)}
    try:
        feed_budget = float(environ.get("STORY_FEED_BUDGET_SECONDS", "90"))
        if not math.isfinite(feed_budget) or feed_budget <= 0:
            raise ValueError("STORY_FEED_BUDGET_SECONDS phải là số hữu hạn > 0")
    except ValueError:
        print("❌ STORY_FEED_BUDGET_SECONDS phải là số hữu hạn > 0", file=err)
        return 2
    try:
        trend_config = TrendConfig.from_env(environ)
    except ValueError as exc:
        print(f"❌ {exc}", file=err)
        return 2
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
            trend_config=trend_config,
            environ=environ,
            gdelt_enabled=environ.get("STORY_GDELT_ENABLED", "1").strip() != "0",
            feed_budget_seconds=feed_budget,
        )
    except (ScoringError, OSError, ValueError) as exc:
        print(f"❌ {exc}", file=err)
        return 1

    _print_warnings(run.warnings, err)
    if args.json:
        print(json.dumps(run.as_dict(), ensure_ascii=False, indent=2), file=out)
    else:
        _print_stories(run, out)
    if args.save:
        from content.cards import StoryPathError, save_story_run

        try:
            saved = save_story_run(run, args.save)
        except StoryPathError as exc:
            print(f"❌ {exc}", file=err)
            return 2
        except Exception as exc:
            print(f"❌ Không ghi được file chuyện: {exc}", file=err)
            return 1
        print(f"💾 Đã lưu {len(run.stories)} chuyện vào {saved}", file=err)
    return 0 if run.stories else 1


def _run_cards(args, *, transport: Transport, environ: dict[str, str], out, err) -> int:
    from content import cards as card_builder

    try:
        stories = card_builder.load_saved_stories(args.source)
        picks = card_builder.parse_picks(
            args.pick, [story.index for story in stories]
        )
    except (ValueError, OSError) as exc:
        print(f"❌ {exc}", file=err)
        return 1

    by_index = {story.index: story for story in stories}
    selected = [by_index[index] for index in picks]
    if not args.apply:
        try:
            built = card_builder.build_content_cards(
                selected, start_id=args.start_id or "vn-0001"
            )
        except (ValueError, TypeError) as exc:
            print(f"❌ {exc}", file=err)
            return 1
        if not args.start_id:
            print(
                "ℹ️  Dry-run dùng --start-id vn-0001;"
                " --apply tự tính content_id kế tiếp từ GitHub.",
                file=err,
            )
        _print_content_cards(built, out)
        return 0

    from planner import github as planner_github

    repo = (environ.get(ENV_PLANNER_REPO) or DEFAULT_CONTENT_REPO).strip()
    try:
        repo = planner_github.validate_repo(repo)
    except ValueError as exc:
        print(f"Từ chối --apply: {exc}", file=err)
        return 2
    token = (environ.get(ENV_PLANNER_TOKEN) or "").strip()
    if not token:
        print(
            "Từ chối --apply: thiếu PLANNER_GITHUB_TOKEN"
            " (đặt trong ops.env ngoài repo, quyền 600).",
            file=err,
        )
        return 2
    print(f"Content cards --apply sẽ tạo thẻ trong {repo}.", file=err)

    try:
        issues = planner_github.list_issues(
            transport,
            repo=repo,
            token=token,
            state="all",
            label=CONTENT_LABEL,
            timeout=args.timeout,
        )
    except (planner_github.PlannerGitHubError, ValueError, TypeError) as exc:
        print(f"❌ Không đọc được thẻ hiện có: {exc}", file=err)
        return 1

    existing_markers = card_builder.find_story_markers(issues)
    skipped: list[tuple[int, int]] = []
    fresh = []
    for story in selected:
        number = existing_markers.get(card_builder.story_marker(story))
        if number is None:
            fresh.append(story)
        else:
            skipped.append((story.index, number))

    try:
        built = card_builder.build_content_cards(
            fresh, start_id=card_builder.next_free_content_id(
                card_builder.collect_content_ids(issues)
            )
        )
    except (ValueError, TypeError) as exc:
        print(f"❌ {exc}", file=err)
        return 1

    failures = 0
    for card in built:
        content_id = card_builder.content_id_of_card(card)
        try:
            latest = planner_github.list_issues(
                transport,
                repo=repo,
                token=token,
                state="all",
                label=CONTENT_LABEL,
                timeout=args.timeout,
            )
        except (planner_github.PlannerGitHubError, ValueError, TypeError) as exc:
            failures += 1
            print(f"❌ Không đọc lại được thẻ trước khi tạo {content_id}: {exc}", file=err)
            continue
        if content_id in card_builder.collect_content_ids(latest):
            failures += 1
            print(
                f"❌ content_id {content_id} đã xuất hiện trong lúc tạo;"
                f" từ chối thẻ {card.title}.",
                file=err,
            )
            continue
        try:
            issue = planner_github.create_issue(
                transport, repo=repo, token=token, card=card, timeout=args.timeout
            )
        except (planner_github.PlannerGitHubError, ValueError, TypeError) as exc:
            failures += 1
            print(f"❌ {card.title}: {exc}", file=err)
            continue
        print(f"Đã tạo Issue #{issue.number}: {issue.title}", file=out)
    for index, number in skipped:
        print(f"Bỏ qua chuyện {index} (đã có Issue #{number}).", file=out)
    print(
        f"Đã tạo: {len(built) - failures} · Bỏ qua: {len(skipped)}"
        f" · Lỗi: {failures}",
        file=out,
    )
    return 0 if failures == 0 else 1


def _print_content_cards(cards, out) -> None:
    print(f"=== Thẻ nội dung sẽ tạo ({len(cards)}) ===", file=out)
    for card in cards:
        print(f"\n--- {card.title}", file=out)
        print(f"Labels: {', '.join(card.labels)}", file=out)
        print(card.body, file=out)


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
    real_transport = gdelt_throttled(wikimedia_throttled(default_transport())) if transport is None else transport

    if args.command == "stories":
        return _run_stories(
            args, transport=real_transport, environ=environment, out=output, err=errors
        )
    if args.command == "cards":
        return _run_cards(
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
