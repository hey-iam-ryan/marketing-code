"""CLI dây chuyền chữ T032: thẻ brief → ``script.yaml`` đã qua Brand Guard → gói draft.

Chạy từ ``services/ops`` như các CLI nội dung khác::

    python3 -m content.run_text --card ../../templates/brief.example.yaml --out /packages

Model lấy theo **tên biến môi trường** ``MODEL_WRITER_VN``, ``MODEL_REVIEWER`` (và
``OPENROUTER_API_KEY``); chỉ model có hậu tố ``:free``. ``writer-vn`` và ``reviewer`` phải
khác hãng (phần trước dấu ``/`` của model id). Hết hạn mức free hoặc chạm trần request thì
dừng với mã thoát riêng, không gọi tầng trả phí và không ghi gói dở dang.

Đầu ra chỉ có số đếm request theo vai trò, điểm Brand Guard và trạng thái; không in key,
prompt hay toàn bộ nội dung model trả về.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

import yaml

import package
from content.brief import BriefError, load_brief
from content.http import Transport, default_transport
from content.llm import (
    ENV_TEXT_MAX_REQUESTS,
    LLMError,
    ModelConfigError,
    QuotaExhausted,
    build_text_clients,
)
from content.story_angle import angle_client_from_env
from content.text_pipeline import (
    DEFAULT_BIBLE,
    PASS_THRESHOLD,
    STATUS_NEEDS_DIRECTOR,
    ScriptValidationError,
    TextPipelineError,
    TextRunResult,
    bible_info,
    load_repo_tools,
    run_text_pipeline,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2
EXIT_QUOTA = 3
EXIT_SCRIPT = 4
EXIT_NEEDS_DIRECTOR = 5


def _default_repo_root() -> Path:
    """Repo chứa ``scripts/``: ``services/ops/content/run_text.py`` → lên ba cấp."""
    return Path(__file__).resolve().parents[3]


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"phải là số nguyên, nhận {value!r}") from None
    if not 1 <= number <= 10:
        raise argparse.ArgumentTypeError("phải trong khoảng 1–10")
    return number


def _threshold(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"phải là số nguyên, nhận {value!r}") from None
    if not 1 <= number <= 5:
        raise argparse.ArgumentTypeError("phải trong khoảng 1–5")
    return number


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m content.run_text",
        description="Brief → kịch bản YAML → Brand Guard → gói nội dung draft (T032).",
    )
    parser.add_argument("--card", type=Path, required=True,
                        help="thẻ brief JSON/YAML hoặc đầu ra content stories --json")
    parser.add_argument("--out", type=Path, default=None,
                        help="kho gói (mặc định PACKAGES_ROOT hoặc /packages)")
    parser.add_argument("--content-id", help="ghi đè content_id trong thẻ")
    parser.add_argument("--frame", help="ghi đè khung kịch bản gợi ý")
    parser.add_argument("--bible", type=Path, default=None,
                        help=f"Channel Bible (mặc định {DEFAULT_BIBLE})")
    parser.add_argument("--history", type=Path, default=None,
                        help="YAML danh sách {frame, hook} để kiểm lặp, cũ nhất ở đầu")
    parser.add_argument("--repo-root", type=Path, default=None,
                        help="repo chứa scripts/scene_script.py và scripts/brand_guard.py")
    parser.add_argument("--threshold", type=_threshold, default=PASS_THRESHOLD,
                        help=f"ngưỡng điểm Brand Guard (mặc định {PASS_THRESHOLD})")
    parser.add_argument("--max-requests", type=_positive_int, default=None,
                        help=f"trần request mỗi vai trò (mặc định đọc {ENV_TEXT_MAX_REQUESTS})")
    parser.add_argument("--json", action="store_true", help="in kết quả JSON cho máy đọc")
    return parser


def _load_history(path: Path | None) -> list | None:
    if path is None:
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise TextPipelineError(f"không đọc được lịch sử {path}: {exc}") from None
    except yaml.YAMLError as exc:
        problem = getattr(exc, "problem", None) or "YAML không hợp lệ"
        raise TextPipelineError(f"lịch sử không phải YAML hợp lệ: {problem}") from None
    if not isinstance(data, list):
        raise TextPipelineError("--history phải là danh sách YAML {frame, hook}")
    return data


def _request_counts(clients: Mapping[str, Any] | None) -> str:
    if not clients:
        return "(chưa gọi model)"
    return ", ".join(
        f"{role}={int(getattr(client, 'requests_used', 0))}"
        for role, client in clients.items()
    )


def _format_counts(counts: Mapping[str, int]) -> str:
    return ", ".join(f"{role}={int(value)}" for role, value in counts.items())


def _print_result(result: TextRunResult, out) -> None:
    bible_version = result.bible.get("version") or "không rõ"
    bible_kind = "bản nháp" if result.bible.get("draft") else "chính thức"
    score = result.brand_guard.get("score")
    threshold = result.brand_guard.get("threshold")
    if score is None:
        guard_line = f"Brand Guard: chưa có điểm (ngưỡng {threshold})"
    else:
        verdict = "đạt" if result.passed else "CHƯA đạt, cần Giám đốc duyệt"
        guard_line = f"Brand Guard: {score}/5 (ngưỡng {threshold}) — {verdict}"
    prefix = "✅" if result.passed else "⚠️"
    print(f"{prefix} Gói nháp {result.content_id}: {result.package_dir}", file=out)
    print(
        f"   Bible: {result.bible.get('path')} — phiên bản {bible_version} ({bible_kind})",
        file=out,
    )
    print(f"   {guard_line}", file=out)
    print(
        f"   Request: {_format_counts(result.requests)}; "
        f"writer attempts={result.writer_attempts}, revision={result.revision}",
        file=out,
    )


def _resolve_input(path: Path | None, repo_root: Path) -> Path | None:
    """Đường dẫn tương đối không có trong cwd thì thử theo repo root."""
    if path is None or path.is_absolute() or path.exists():
        return path
    candidate = repo_root / path
    return candidate if candidate.exists() else path


def _out_root(out: Path | None, environ: Mapping[str, str]) -> Path:
    """Kho gói: --out, rồi PACKAGES_ROOT của mapping được truyền, cuối cùng mặc định.

    Khi test truyền ``environ``, không đọc ``os.environ`` thật để kết quả tất định.
    """
    if out is not None:
        return out
    configured = (environ.get(package.PACKAGES_ROOT_ENV) or "").strip()
    return Path(configured) if configured else package.DEFAULT_PACKAGES_ROOT


def run_text(*, card_path: Path, out_root: Path, repo_root: Path,
             environ: Mapping[str, str], transport: Transport | None = None,
             clients: Mapping[str, Any] | None = None, max_requests: int | None = None,
             threshold: int = PASS_THRESHOLD, content_id: str | None = None,
             frame: str | None = None, bible_path: Path | None = None,
             history_path: Path | None = None, _state: dict | None = None) -> TextRunResult:
    """Chạy dây chuyền với repo root tường minh; ngoại lệ được chuyển tới caller."""
    state = _state if _state is not None else {}
    tools = load_repo_tools(repo_root)
    state["tools"] = tools
    brief = load_brief(card_path, content_id=content_id, frame=frame)
    bible_path = bible_path or (repo_root / DEFAULT_BIBLE)
    try:
        bible_text = bible_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TextPipelineError(f"không đọc được Channel Bible {bible_path}: {exc}") from None
    if not bible_text.strip():
        raise TextPipelineError(f"Channel Bible rỗng: {bible_path}")
    bible = bible_info(bible_text, bible_path, repo_root)
    history = _load_history(history_path)
    active = clients
    if active is None:
        active = build_text_clients(transport or default_transport(), environ=environ,
                                    max_requests=max_requests)
    active = dict(active)
    angle = active.get("angle")
    if angle is None:
        angle = angle_client_from_env(
            transport or default_transport(), environ=environ
        )
        if angle is not None:
            active["angle"] = angle
    state["clients"] = active
    return run_text_pipeline(brief=brief, bible_text=bible_text, bible=bible,
                             history=history, tools=tools, writer=active["writer-vn"],
                             reviewer=active["reviewer"], out_root=out_root,
                             threshold=threshold, angle=angle)


def main(
    argv: list[str] | None = None,
    *,
    transport: Transport | None = None,
    environ: Mapping[str, str] | None = None,
    out=None,
    err=None,
    clients: Mapping[str, Any] | None = None,
) -> int:
    """Điểm vào test được: transport, môi trường và client đều injectable, không mạng."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    environment = dict(os.environ if environ is None else environ)
    output = out or sys.stdout
    errors = err or sys.stderr
    repo_root = (args.repo_root or _default_repo_root()).resolve()
    card_path = _resolve_input(args.card, repo_root)
    bible_path = _resolve_input(args.bible, repo_root) or (repo_root / DEFAULT_BIBLE)
    history_path = _resolve_input(args.history, repo_root)
    out_root = _out_root(args.out, environment)

    state = {"clients": clients}
    try:
        result = run_text(card_path=card_path, out_root=out_root, repo_root=repo_root,
                          environ=environment, transport=transport, clients=clients,
                          max_requests=args.max_requests, threshold=args.threshold,
                          content_id=args.content_id, frame=args.frame,
                          bible_path=bible_path, history_path=history_path, _state=state)
    except QuotaExhausted as exc:
        print(f"⛔ {exc}", file=errors)
        print(f"   Request đã dùng: {_request_counts(state.get("clients"))}", file=errors)
        print("   Gói giữ nguyên trạng thái trước lượt chạy; thử lại sau khi hạn mức reset.", file=errors)
        return EXIT_QUOTA
    except ModelConfigError as exc:
        print(f"❌ Cấu hình model: {exc}", file=errors)
        return EXIT_CONFIG
    except ScriptValidationError as exc:
        print(f"❌ {exc}", file=errors)
        for line in exc.findings[:10]:
            print(f"   - {line}", file=errors)
        if len(exc.findings) > 10:
            print(f"   … còn {len(exc.findings) - 10} lỗi khác", file=errors)
        return EXIT_SCRIPT
    except BriefError as exc:
        print(f"❌ Brief: {exc}", file=errors)
        return EXIT_CONFIG
    except package.PackageError as exc:
        print(f"❌ Gói nội dung: {exc}", file=errors)
        return EXIT_CONFIG
    except TextPipelineError as exc:
        print(f"❌ {exc}", file=errors)
        return EXIT_CONFIG
    except LLMError as exc:
        print(f"❌ Lỗi model: {exc}", file=errors)
        print(f"   Request đã dùng: {_request_counts(state.get("clients"))}", file=errors)
        return EXIT_ERROR
    except ValueError as exc:
        if state.get("tools") is not None and isinstance(exc, state["tools"].brand_guard.BrandGuardError):
            print(f"❌ Brand Guard trả phản hồi sai hợp đồng: {exc}", file=errors)
            return EXIT_ERROR
        print(f"❌ {exc}", file=errors)
        return EXIT_CONFIG
    except OSError as exc:
        print(f"❌ Lỗi đọc/ghi: {exc}", file=errors)
        return EXIT_ERROR

    if args.json:
        print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2), file=output)
    else:
        _print_result(result, output)
    return EXIT_OK if result.status != STATUS_NEEDS_DIRECTOR else EXIT_NEEDS_DIRECTOR


if __name__ == "__main__":
    raise SystemExit(main())
