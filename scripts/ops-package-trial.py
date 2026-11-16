#!/usr/bin/env python3
"""Dựng MỘT gói thử chỉ có chữ để diễn tập chuỗi duyệt/đăng Telegram (T019 giai đoạn A).

Chạy ở chế độ kiểm tra (mặc định — **không ghi gì**):

    python3 scripts/ops-package-trial.py --root /packages --content-id vn-9001 \
        --text "Bài thử trên kênh Telegram thử nghiệm"

Ghi thật chỉ khi người chạy xác nhận (thêm ``--yes``). Công cụ tạo
``<root>/<content_id>/captions/telegram.txt`` (UTF-8, không rỗng, ≤ 4096 đơn vị UTF-16 như
``telegram_channel`` kiểm) và ``manifest.json`` qua ``package.write_manifest``, khai đúng
file kèm digest để ``package.current_hash_of`` khớp ``package_hash``.

Không gọi LLM, không gọi mạng/Telegram, không đăng, không đọc biến môi trường hay tệp bí
mật. Không chèn nội dung: caption là đúng chuỗi người chạy truyền vào (hoặc đọc từ
``--text-file``).

Vì sao ``state: packaged``: ``approvals.ApprovalService.post_request`` (loại ``package``)
chỉ đọc manifest, tính lại hash từ đĩa và đòi ``targets`` không rỗng — nó **không** kiểm
``state``. Nhưng gói "chờ duyệt" trong dây chuyền thật là gói vừa qua
``content.run_package`` (``packaged``), và Dispatcher chỉ gửi yêu cầu duyệt từ bước đó.
Vì vậy gói thử dùng ``packaged``; không dùng ``approved`` (chưa ai duyệt).

Giới hạn có chủ đích: không chạy caption/QA của ``run_package``, không tạo ``script.yaml``,
``report.json``, ``brief.json`` hay media, và không ghi khóa ``qa`` (chưa có QA nào chạy).
Đây là công cụ diễn tập, không phải đường đóng gói.
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import sys
from dataclasses import dataclass

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
OPS_DIR = REPO_ROOT / "services" / "ops"
if str(OPS_DIR) not in sys.path:
    sys.path.insert(0, str(OPS_DIR))

import package  # noqa: E402
from content import package_paths  # noqa: E402
from telegram_channel import MAX_TEXT_LENGTH, utf16_length  # noqa: E402

# Cùng giá trị với ``content.captions.TELEGRAM_FILE`` (nơi ghi) và
# ``runner.TELEGRAM_CAPTION_RELPATH`` (nơi đọc); test đối chiếu để không trôi.
TELEGRAM_CAPTION_RELPATH = "captions/telegram.txt"
# Gói đang chờ duyệt trong dây chuyền thật (xem docstring).
APPROVAL_STATE = "packaged"
# Gói chỉ có chữ, không phải video; validate_manifest chỉ đòi chuỗi không rỗng.
FORMAT_TEXT = "text"
DEFAULT_TARGET = "telegram-channel"
EXIT_OK = 0
EXIT_IO = 1
EXIT_INPUT = 2
_PREVIEW_CHARS = 80


class TrialError(Exception):
    """Đầu vào không hợp lệ hoặc gói đã tồn tại: in thông điệp rồi thoát mã 2, không ghi."""


@dataclass(frozen=True)
class Plan:
    """Kế hoạch gói thử đã kiểm tra xong; dựng từ tham số CLI, chưa đụng đĩa."""

    root: pathlib.Path
    content_id: str
    caption_text: str
    caption_bytes: bytes
    targets: tuple[str, ...]
    package_hash: str

    @property
    def package_dir(self) -> pathlib.Path:
        return self.root / self.content_id

    @property
    def caption_digest(self) -> str:
        return "sha256:" + hashlib.sha256(self.caption_bytes).hexdigest()


# ------------------------------------------------------------------ kiểm tra đầu vào


def _checked_root(raw: pathlib.Path) -> pathlib.Path:
    """Kho gói phải là thư mục đã tồn tại; trả đường dẫn tuyệt đối đã resolve."""
    root = raw.expanduser()
    try:
        resolved = root.resolve()
    except OSError as exc:
        raise TrialError(f"không resolve được --root ({type(exc).__name__}): {root}") from None
    if not resolved.is_dir():
        raise TrialError(
            f"--root phải là thư mục đã tồn tại (tạo bằng tay nếu là kho thử): {resolved}"
        )
    return resolved


def _checked_caption(text: object) -> str:
    """Caption phải là chuỗi có nội dung và trong giới hạn Telegram."""
    if not isinstance(text, str):
        raise TrialError("caption phải là chuỗi")
    if not text.strip():
        raise TrialError("caption rỗng: runner từ chối đăng tin rỗng")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise TrialError("caption không mã hóa được UTF-8 (ký tự lỗi)") from None
    units = utf16_length(text)
    if units > MAX_TEXT_LENGTH:
        raise TrialError(
            f"caption dài {units} đơn vị UTF-16 ({len(text)} ký tự),"
            f" vượt giới hạn Telegram {MAX_TEXT_LENGTH}"
        )
    return text


def _checked_targets(raw: list[str] | None) -> tuple[str, ...]:
    """Tài khoản đích phải không rỗng, không trùng và không chứa ký tự tách cấu hình."""
    values = tuple(raw) if raw else (DEFAULT_TARGET,)
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise TrialError("--target phải là chuỗi không rỗng")
        if any(char in value for char in " \t\r\n,="):
            raise TrialError(
                f"--target không được chứa khoảng trắng, ',' hoặc '=': {value!r}"
            )
        if value in seen:
            raise TrialError(f"--target bị trùng: {value!r}")
        seen.add(value)
    return values


def _refuse_existing_package(root: pathlib.Path, content_id: str) -> pathlib.Path:
    """Từ chối nếu thư mục gói đã có (kể cả rỗng) hoặc là symlink; trả thư mục gói."""
    try:
        directory = package_paths.checked_package_dir(root, content_id)
    except package.PackageError as exc:
        raise TrialError(str(exc)) from None
    if directory.is_symlink():
        raise TrialError(f"thư mục gói là symlink, từ chối ghi: {directory}")
    if directory.exists():
        raise TrialError(
            f"gói đã tồn tại, không ghi đè: {directory};"
            " xóa thư mục gói thử bằng tay nếu muốn dựng lại"
        )
    return directory


def build_plan(
    root: pathlib.Path,
    content_id: str,
    text: str,
    targets: list[str] | None = None,
) -> Plan:
    """Kiểm tra toàn bộ đầu vào và trả kế hoạch; không ghi file, không gọi mạng."""
    checked_root = _checked_root(root)
    try:
        package.validate_content_id(content_id)
    except package.PackageError as exc:
        raise TrialError(str(exc)) from None
    caption = _checked_caption(text)
    checked_targets = _checked_targets(targets)
    _refuse_existing_package(checked_root, content_id)

    data = caption.encode("utf-8")
    try:
        package_hash = package.compute_package_hash(
            {TELEGRAM_CAPTION_RELPATH: "sha256:" + hashlib.sha256(data).hexdigest()}
        )
    except package.PackageError as exc:  # pragma: no cover - hằng số ở trên luôn hợp lệ
        raise TrialError(str(exc)) from None
    return Plan(
        root=checked_root,
        content_id=content_id,
        caption_text=caption,
        caption_bytes=data,
        targets=checked_targets,
        package_hash=package_hash,
    )


# ------------------------------------------------------------------ manifest


def build_manifest(plan: Plan) -> dict[str, object]:
    """Manifest version 1 tối thiểu mà ``package.validate_manifest`` và duyệt chấp nhận.

    ``targets`` phải không rỗng: ``ApprovalService.post_request`` từ chối gói không có
    đích. ``ai_disclosure`` khai không có giọng/ảnh tổng hợp (đúng với gói chữ do người
    chạy nhập); ``brand_guard`` để rỗng vì không chạy QA. ``trial`` đánh dấu gói không đi
    qua ``run_package``; khóa lạ được ``validate_manifest`` giữ nguyên.
    """
    return {
        "version": package.MANIFEST_VERSION,
        "content_id": plan.content_id,
        "channel": plan.content_id.partition("-")[0],
        "format": FORMAT_TEXT,
        "state": APPROVAL_STATE,
        "files": {TELEGRAM_CAPTION_RELPATH: plan.caption_digest},
        "ai_disclosure": {"synthetic_voice": False, "synthetic_images": False},
        "brand_guard": {},
        "targets": list(plan.targets),
        "trial": {
            "tool": "scripts/ops-package-trial.py",
            "qa": "skipped",
            "note": "gói thử chỉ có chữ; không chạy run_package caption/QA",
        },
    }


# ------------------------------------------------------------------ ghi gói


def write_package(plan: Plan) -> pathlib.Path:
    """Tạo thư mục gói, caption và manifest; trả đường dẫn manifest đã ghi.

    Ghi caption trước, manifest sau: manifest chỉ được tạo khi caption đã nằm trên đĩa,
    nên không có manifest trỏ tới file thiếu. Lỗi giữa chừng để lại thư mục gói dở dang
    (không tự xóa: lần chạy sau từ chối ghi đè, người chạy dọn bằng tay).
    """
    directory = _refuse_existing_package(plan.root, plan.content_id)
    try:
        directory.mkdir()
        captions_dir = package_paths.checked_subdir(directory, "captions")
        captions_dir.mkdir(exist_ok=True)
        caption_path = package_paths.checked_target(directory, TELEGRAM_CAPTION_RELPATH)
        package_paths.write_files_atomically({caption_path: plan.caption_bytes})
        manifest_path = package.write_manifest(plan.root, plan.content_id, build_manifest(plan))
    except FileExistsError:
        raise TrialError(
            f"gói vừa xuất hiện trong lúc chạy, không ghi đè: {directory}"
        ) from None
    except package.PackageError as exc:
        raise TrialError(str(exc)) from None

    current = package.current_hash_of(plan.content_id, plan.root)
    if current != plan.package_hash:
        raise TrialError(
            "hash đọc lại từ đĩa không khớp hash đã in; gói dở dang ở"
            f" {directory} — kiểm tra rồi xóa bằng tay"
        )
    return manifest_path


# ------------------------------------------------------------------ in kế hoạch


def _preview(text: str, limit: int = _PREVIEW_CHARS) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[:limit]}…"


def print_plan(plan: Plan, *, real: bool, out) -> None:
    """In kế hoạch; không in bí mật, chữ chỉ ở mức xem trước ngắn."""
    if real:
        print("✅ ĐANG GHI GÓI THỬ (chỉ file trên đĩa; không gọi mạng, không đăng)", file=out)
    else:
        print(
            "📋 Kế hoạch gói thử (DRY-RUN — không ghi file, không gọi mạng, không đăng)",
            file=out,
        )
    print(f"  Kho gói: {plan.root}", file=out)
    print(f"  content_id: {plan.content_id}", file=out)
    print(f"  Thư mục gói: {plan.package_dir}", file=out)
    print(
        f"  Caption: {TELEGRAM_CAPTION_RELPATH} ({len(plan.caption_text)} ký tự,"
        f" {utf16_length(plan.caption_text)} đơn vị UTF-16)"
        f' — “{_preview(plan.caption_text)}”',
        file=out,
    )
    print(f"  state: {APPROVAL_STATE} (chờ Giám đốc duyệt)", file=out)
    print(f"  targets: {', '.join(plan.targets)}", file=out)
    print(f"  package_hash: {plan.package_hash}", file=out)
    print(
        "  Lưu ý: bỏ qua run_package caption/QA và không có media — gói chỉ để diễn tập"
        " chuỗi duyệt/đăng",
        file=out,
    )


def print_next_steps(plan: Plan, out) -> None:
    print("Bước tiếp theo (không chạy trong script này):", file=out)
    print(
        f'  - Gửi duyệt: ApprovalService.post_request("{plan.content_id}")'
        " rồi Giám đốc bấm ✅ trong #duyệt",
        file=out,
    )
    print(
        "  - Hoặc dùng Dispatcher nếu đã bật; script không gọi Telegram.",
        file=out,
    )


# ------------------------------------------------------------------ CLI


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 scripts/ops-package-trial.py",
        description=(
            "Dựng một gói thử CHỈ CÓ CHỮ (caption Telegram + manifest) để diễn tập"
            " chuỗi duyệt/đăng T019 mà không cần LLM."
        ),
        epilog=(
            "Mặc định là dry-run: chỉ in kế hoạch và package_hash sẽ có, không ghi gì."
            " Ghi thật cần --yes. Script không ghi đè gói đã tồn tại."
        ),
    )
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        required=True,
        help="kho gói đã tồn tại (ví dụ PACKAGES_ROOT); script không đọc biến môi trường",
    )
    parser.add_argument(
        "--content-id",
        required=True,
        help="<channel>-<số>, ví dụ vn-9001 (dùng làm khóa hàng đợi)",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", help="caption Telegram, giữ nguyên đúng chuỗi truyền vào")
    source.add_argument(
        "--text-file",
        type=pathlib.Path,
        help="tệp UTF-8 chứa caption (dùng khi caption nhiều dòng)",
    )
    parser.add_argument(
        "--target",
        action="append",
        default=None,
        help=f"tài khoản đích trong manifest (mặc định {DEFAULT_TARGET}); lặp lại để thêm",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="thực sự ghi caption + manifest (mặc định chỉ kiểm tra)",
    )
    return parser


def _read_text_file(path: pathlib.Path) -> str:
    try:
        raw = path.expanduser().read_bytes()
    except OSError as exc:
        raise TrialError(
            f"không đọc được --text-file ({type(exc).__name__}): {path}"
        ) from None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TrialError(f"--text-file không phải UTF-8: {path}") from None


def main(argv: list[str] | None = None, *, out=None, err=None) -> int:
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    args = _build_parser().parse_args(argv)

    try:
        text = args.text if args.text is not None else _read_text_file(args.text_file)
        plan = build_plan(args.root, args.content_id, text, args.target)
    except TrialError as exc:
        print(f"❌ {exc}", file=err)
        return EXIT_INPUT

    print_plan(plan, real=args.yes, out=out)
    if not args.yes:
        print(
            "Ghi thật: chạy lại đúng lệnh trên với --yes"
            f" (package_hash dự kiến {plan.package_hash})",
            file=out,
        )
        return EXIT_OK

    try:
        manifest_path = write_package(plan)
    except TrialError as exc:
        print(f"❌ {exc}", file=err)
        return EXIT_INPUT
    except OSError as exc:
        print(f"❌ lỗi đọc/ghi ({type(exc).__name__}): {exc}", file=err)
        return EXIT_IO

    print(f"✅ Đã ghi gói thử {plan.content_id}", file=out)
    print(f"  Manifest: {manifest_path}", file=out)
    print(f"  state: {APPROVAL_STATE}", file=out)
    print(f"  package_hash: {plan.package_hash}", file=out)
    print_next_steps(plan, out)
    return EXIT_OK


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
