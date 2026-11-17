"""CLI caption + QA + đóng gói một gói nội dung (T034, plan `261110-2204` phase 05).

Chạy từ ``services/ops``::

    python3 -m content.run_package --package vn-0001 --root /packages

Gói phải đang ở ``state: script_approved``. CLI sinh caption YouTube/Telegram/X bằng vai
trò ``cheap``, chạy toàn bộ luật QA bằng code (không LLM), rồi chỉ khi QA đạt mới ghi
``captions/*.txt``, khai mọi file trong ``manifest.json`` và chuyển ``state: packaged``.
QA trượt thì không ghi caption, không đổi state và in lý do.

Khi ``FRAME_REVIEW_ENABLED`` bật (mặc định tắt), sau QA đạt còn một bước **review hình
từng frame** bằng vai trò ``frame-review`` (``content/frame_review.py``, T063): chỉ tư
vấn, không đổi kết quả QA, không chặn gói; kết quả gọn vào ``manifest.frame_review`` và
nhận xét đầy đủ vào SQLite ``VIDEO_REVIEW_STATE_DB``.

Model lấy theo **tên biến môi trường** ``MODEL_CHEAP`` và ``OPENROUTER_API_KEY``; chỉ model
có hậu tố ``:free``. Không in key, prompt hay toàn bộ caption; không ghi file dở dang khi
hết hạn mức (``QuotaExhausted``).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Mapping

import yaml

import package
from content.captions import (
    CaptionError,
    CaptionSet,
    generate_captions,
    YOUTUBE_FILE,
)
from content.frame_review import (
    PROMPT_VERSION,
    STATUS_SKIPPED,
    FrameReviewResult,
    frame_review_enabled,
    frame_targets,
    review_video,
)
from content.http import Transport, default_transport
from content.llm import (
    LLMError,
    ModelConfigError,
    QuotaExhausted,
    role_client_from_env,
)
from content.package_qa import QaReport, run_qa, video_relpath
from content import package_paths
from content.text_pipeline import ToolingError, load_repo_tools
from video_reviews import VideoReviewStore, db_path_from_env

EXIT_OK = 0
EXIT_QA_FAILED = 1
EXIT_CONFIG = 2
EXIT_QUOTA = 3
EXIT_STATE = 4

EXPECTED_STATE = "script_approved"
PACKAGED_STATE = "packaged"


def _default_repo_root() -> Path:
    """Repo chứa ``scripts/``: ``services/ops/content/run_package.py`` → lên ba cấp."""
    return Path(__file__).resolve().parents[3]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m content.run_package",
        description="Caption từng nền tảng, QA bằng code và đóng gói một gói nội dung (T034).",
    )
    parser.add_argument(
        "--package",
        required=True,
        help="content_id của gói, ví dụ vn-0001",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="kho gói (mặc định PACKAGES_ROOT hoặc /packages)",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="repo chứa scripts/scene_script.py (mặc định suy ra từ file này)",
    )
    parser.add_argument("--json", action="store_true", help="in kết quả JSON cho máy đọc")
    return parser


def _root_from_args(args: argparse.Namespace, environ: Mapping[str, str]) -> Path:
    if args.root is not None:
        return args.root
    configured = (environ.get(package.PACKAGES_ROOT_ENV) or "").strip()
    return Path(configured) if configured else package.DEFAULT_PACKAGES_ROOT


def _load_script(path: Path) -> Mapping[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"không đọc được script.yaml: {exc}") from None
    except yaml.YAMLError as exc:
        problem = getattr(exc, "problem", None) or "YAML không hợp lệ"
        raise ValueError(f"script.yaml không phải YAML hợp lệ: {problem}") from None
    if not isinstance(data, Mapping):
        raise ValueError("script.yaml phải là một mapping YAML")
    return data


def _load_report(path: Path) -> Mapping[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"không đọc được report.json: {exc}") from None
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"report.json không phải JSON hợp lệ: {exc}") from None
    if not isinstance(data, Mapping):
        raise ValueError("report.json phải là object JSON")
    return data


def _print_warnings(report: QaReport, out) -> None:
    for item in report.findings:
        if item.level == "warning":
            print(f"⚠️  [{item.code}] {item.message}", file=out)


def _print_findings(report: QaReport, out) -> None:
    errors = report.errors
    print(f"❌ QA trượt {len(errors)} luật; state giữ nguyên {EXPECTED_STATE!r}", file=out)
    for item in errors:
        print(f"   [{item.code}] {item.message}", file=out)
    _print_warnings(report, out)


def _write_captions(directory: Path, captions: CaptionSet) -> dict[str, str]:
    """Ghi ba file caption nguyên tử; trả ``{relpath: text}`` đã ghi."""
    package_paths.checked_subdir(directory, "captions")
    rendered = captions.rendered()
    targets = {
        relpath: package_paths.checked_target(directory, relpath)
        for relpath in rendered
    }
    package_paths.write_files_atomically(
        {targets[relpath]: text.encode("utf-8") for relpath, text in rendered.items()}
    )
    return rendered


def _review_account(manifest: Mapping[str, Any]) -> str:
    """Tài khoản để nhóm thống kê: đích đầu tiên trong manifest, không có thì kênh."""
    targets = manifest.get("targets")
    if isinstance(targets, list):
        for item in targets:
            if isinstance(item, str) and item.strip():
                return item.strip()
    channel = manifest.get("channel")
    if isinstance(channel, str) and channel.strip():
        return channel.strip()
    return "unknown"


def _store_frame_review(
    result: FrameReviewResult,
    *,
    content_id: str,
    account: str,
    environment: Mapping[str, str],
) -> None:
    """Ghi nhận xét vào SQLite; ném lỗi để nơi gọi chỉ cảnh báo, không chặn gói."""
    store = VideoReviewStore(db_path_from_env(environment))
    try:
        store.save_review(
            content_id=content_id,
            account=account,
            model=result.model or "unknown",
            prompt_version=result.prompt_version or PROMPT_VERSION,
            status=result.status,
            avg_score=result.avg_score,
            frames_reviewed=result.frames_reviewed,
            frames_skipped=result.frames_skipped,
            created_at=time.time(),
            frames=result.as_frame_rows(),
        )
    finally:
        store.close()


def _run_frame_review(
    *,
    content_id: str,
    directory: Path,
    report: Mapping[str, Any],
    manifest: Mapping[str, Any],
    environment: Mapping[str, str],
    transport: Transport | None,
    review_client: Any,
    review_runner: Any,
    output,
    errors,
    announce: bool = True,
) -> tuple[dict[str, Any] | None, FrameReviewResult | None]:
    """Review frame khi công tắc bật; lỗi bất kỳ chỉ thành ``review_skipped``.

    Trả ``(section, result)``; ``section`` là ``None`` khi công tắc tắt để manifest và
    JSON giữ nguyên hành vi cũ.
    """
    if not frame_review_enabled(environment):
        return None, None
    try:
        video_path = package_paths.checked_target(directory, video_relpath(report))
        result = review_video(
            video_path=video_path,
            report=report,
            client=review_client,
            transport=transport,
            runner=review_runner,
            environ=environment,
        )
    except Exception:
        result = None

    if result is None:
        try:
            planned = len(frame_targets(report))
        except Exception:
            planned = 0
        section: dict[str, Any] = {
            "status": STATUS_SKIPPED,
            "model": "",
            "prompt_version": PROMPT_VERSION,
            "avg_score": None,
            "frames_reviewed": 0,
            "frames_skipped": planned,
            "low_score_scenes": [],
            "reason": "internal",
        }
        print(
            "⚠️  Review frame bỏ qua (internal); gói vẫn được đóng.",
            file=errors,
        )
        return section, None

    section = result.as_manifest_section()
    try:
        _store_frame_review(
            result,
            content_id=content_id,
            account=_review_account(manifest),
            environment=environment,
        )
    except Exception:
        # Review đã chạy nhưng DB không ghi được (quyền/đĩa): chỉ cảnh báo, gói vẫn xong.
        print(
            "⚠️  Review frame: không lưu được vào SQLite; gói vẫn được đóng.",
            file=errors,
        )
    if result.status == STATUS_SKIPPED:
        if announce:
            print(
                f"⚠️  Review frame bỏ qua ({result.reason or 'internal'}); gói vẫn được đóng.",
                file=output,
            )
    elif announce:
        average = "—" if result.avg_score is None else f"{result.avg_score:g}"
        print(
            f"🖼️  Review frame: {result.frames_reviewed}/{result.planned_frames} frame,"
            f" điểm trung bình {average}, bỏ qua {result.frames_skipped} frame",
            file=output,
        )
    return section, result


def _package_manifest_update(
    manifest: Mapping[str, Any],
    script_doc: Mapping[str, Any],
    qa: QaReport,
    *,
    frame_review: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    updated = dict(manifest)
    video = script_doc.get("video")
    video = video if isinstance(video, Mapping) else {}
    disclosure = video.get("ai_disclosure")
    if isinstance(disclosure, Mapping):
        updated["ai_disclosure"] = dict(disclosure)
    updated["state"] = PACKAGED_STATE
    updated["qa"] = {
        "version": 1,
        "passed": qa.ok,
        "rules": list(qa.rules),
    }
    if frame_review is not None:
        updated["frame_review"] = dict(frame_review)
    return updated


def main(
    argv: list[str] | None = None,
    *,
    transport: Transport | None = None,
    environ: Mapping[str, str] | None = None,
    out=None,
    err=None,
    client: Any = None,
    probe: Any = None,
    review_client: Any = None,
    review_runner: Any = None,
) -> int:
    """Điểm vào test được: transport, client, probe, client/runner review đều injectable."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    environment = dict(os.environ if environ is None else environ)
    output = out or sys.stdout
    errors = err or sys.stderr
    root = _root_from_args(args, environment)
    repo_root = (args.repo_root or _default_repo_root()).resolve()

    try:
        package.validate_content_id(args.package)
        directory = package_paths.checked_package_dir(root, args.package)
        manifest = package.read_manifest(root, args.package)
    except package.PackageError as exc:
        print(f"❌ Gói nội dung: {exc}", file=errors)
        return EXIT_CONFIG

    if manifest["state"] != EXPECTED_STATE:
        print(
            f"❌ Gói {args.package} đang ở state {manifest['state']!r}; "
            f"chỉ đóng gói từ {EXPECTED_STATE!r}",
            file=errors,
        )
        return EXIT_STATE

    try:
        script_doc = _load_script(directory / "script.yaml")
        report = _load_report(directory / "report.json")
        tools = load_repo_tools(repo_root)
    except (ValueError, ToolingError, OSError) as exc:
        print(f"❌ {exc}", file=errors)
        return EXIT_CONFIG

    active = client
    try:
        if active is None:
            active = role_client_from_env(
                "cheap",
                transport or default_transport(),
                environ=environment,
            )
        captions = generate_captions(script_doc, active)
    except QuotaExhausted as exc:
        print(f"⛔ {exc}", file=errors)
        print("   Gói giữ nguyên state; thử lại sau khi hạn mức reset.", file=errors)
        return EXIT_QUOTA
    except ModelConfigError as exc:
        print(f"❌ Cấu hình model: {exc}", file=errors)
        return EXIT_CONFIG
    except CaptionError as exc:
        print(f"❌ Caption: {exc}", file=errors)
        return EXIT_QA_FAILED
    except LLMError as exc:
        print(f"❌ Lỗi model: {exc}", file=errors)
        return EXIT_QA_FAILED

    qa = run_qa(
        content_id=args.package,
        package_dir=directory,
        script_doc=script_doc,
        report=report,
        manifest=manifest,
        scene_script=tools.scene_script,
        probe=probe,
        captions=captions.rendered(),
    )
    if not qa.ok:
        if args.json:
            print(json.dumps(qa.as_dict(), ensure_ascii=False, indent=2), file=output)
        else:
            _print_findings(qa, output)
        return EXIT_QA_FAILED

    _print_warnings(qa, output)
    frame_section, review_result = _run_frame_review(
        content_id=args.package,
        directory=directory,
        report=report,
        manifest=manifest,
        environment=environment,
        transport=transport,
        review_client=review_client,
        review_runner=review_runner,
        output=output,
        errors=errors,
        announce=not args.json,
    )
    try:
        written = _write_captions(directory, captions)
        relpaths = package_paths.scan_package_relpaths(directory)
        missing = [relpath for relpath in written if relpath not in relpaths]
        if missing:
            raise package.MissingFileError(
                "caption chưa được khai trong gói: " + ", ".join(sorted(missing))
            )
        files = package.collect_file_hashes(root, args.package, relpaths)
        updated = _package_manifest_update(
            manifest, script_doc, qa, frame_review=frame_section
        )
        updated["files"] = files
        package.write_manifest(root, args.package, updated)
        final = package.read_manifest(root, args.package)
    except package.PackageError as exc:
        print(f"❌ Gói nội dung: {exc}", file=errors)
        return EXIT_CONFIG
    except OSError as exc:
        print(f"❌ Lỗi đọc/ghi: {exc}", file=errors)
        return EXIT_QA_FAILED

    requests = {"cheap": int(getattr(active, "requests_used", 0))}
    if frame_section is not None:
        requests["frame-review"] = (
            int(review_result.requests_used) if review_result is not None else 0
        )
    payload = {
        "content_id": args.package,
        "state": final["state"],
        "package_dir": str(directory),
        "package_hash": final["package_hash"],
        "captions": sorted(written),
        "requests": requests,
        "qa": qa.as_dict(),
    }
    if frame_section is not None:
        payload["frame_review"] = frame_section
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=output)
    else:
        print(
            f"✅ Gói {args.package}: state={final['state']}, QA đạt "
            f"{len(qa.rules)} luật, caption tại {YOUTUBE_FILE} và 2 file khác",
            file=output,
        )
        print(f"   package_hash: {final['package_hash']}", file=output)
        print(
            f"   Request: cheap={int(getattr(active, 'requests_used', 0))}",
            file=output,
        )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
