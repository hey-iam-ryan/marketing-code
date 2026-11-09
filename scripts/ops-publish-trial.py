#!/usr/bin/env python3
"""Đăng thử MỘT video riêng tư lên YouTube (T014) hoặc MỘT bài chữ lên Facebook Page (T015).

Chạy ở chế độ kiểm tra (mặc định, **không gọi mạng**):

    python3 scripts/ops-publish-trial.py --platform youtube \
        --token-file ~/ops/youtube-token --video /duong/dan/video.mp4 \
        --title "Video thử riêng tư"

    python3 scripts/ops-publish-trial.py --platform facebook \
        --token-file ~/ops/fb-page-token --page-id 1234567890 \
        --text "Bài thử trên Page thử nghiệm"

Script in kế hoạch và **hash nội dung**. Chỉ đăng thật khi người chạy dán lại đúng hash
đó kèm cờ `--yes` — đây là bước duyệt của Giám đốc, và script không tự đăng:

    ... --yes --approved-hash <hash in ra ở lần dry-run>

Ràng buộc: token đọc từ tệp **ngoài repo**, quyền không rộng hơn `600`; script **không**
đọc biến môi trường, không ghi token ra đâu và che token trong mọi thông điệp lỗi. Video
YouTube **luôn riêng tư** (không có cờ công khai). Đăng đi qua `OpsQueue.approve` rồi
`publish_due`, nên vẫn có khóa chống trùng, kiểm tra hash hai lần và trạng thái job.

`publish_due` xử lý **mọi** job đến hạn và loader nền tảng ở đây bỏ qua `content_id`, nên
`--db` phải là tệp **dành riêng cho đăng thử**: script từ chối đăng thật khi DB còn job
của nội dung khác chưa xong (tránh đánh `failed` job lạ hoặc đăng nhầm nội dung).

Script chỉ import `services/ops`, không sửa lõi hàng đợi hay client nền tảng.
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import sqlite3
import stat
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
OPS_DIR = REPO_ROOT / "services" / "ops"
if str(OPS_DIR) not in sys.path:
    sys.path.insert(0, str(OPS_DIR))

from facebook_page import MAX_TEXT_LENGTH, FacebookPage  # noqa: E402
from ops_queue import OpsQueue, State  # noqa: E402
from youtube_channel import (  # noqa: E402
    DEFAULT_MAX_UPLOAD_BYTES,
    MAX_TITLE_LENGTH,
    Video,
    YoutubeChannel,
)

PLATFORMS = ("youtube", "facebook")
DEFAULT_DB_NAME = "ops-publish-trial.db"
# Quyền tối đa của tệp token: 600. Cấm mọi bit ngoài 600 (kể cả 640, 604, 700).
MAX_TOKEN_FILE_MODE = 0o600
_MODE_BITS = 0o777
_PAGE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_HASH_CHUNK = 1024 * 1024
# Job của nội dung khác mà chưa xong: `queued` sẽ bị lượt `publish_due` này xử lý,
# `sending` là job mà `recover_inflight` sẽ đụng tới. Cả hai đều chứng tỏ DB dùng chung.
_BLOCKING_STATES = (State.QUEUED, State.SENDING)
# Số content_id in ra khi từ chối; phần còn lại rút gọn bằng "…".
_BLOCKING_IDS_SHOWN = 3

# transport của hai client có chữ ký khác nhau; script chỉ chuyển tiếp nguyên vẹn.
Transport = Callable[..., object]


class TrialError(Exception):
    """Đầu vào không hợp lệ: in thông điệp rồi thoát mã 2, không đụng mạng hay DB."""


@dataclass(frozen=True)
class Credentials:
    """Token đọc từ tệp ngoài repo; ``repr`` không chứa giá trị token."""

    token: str = field(repr=False)
    source: pathlib.Path


@dataclass(frozen=True)
class Plan:
    """Kế hoạch đăng thử đã kiểm tra xong; dựng từ tham số CLI."""

    platform: str
    account: str
    content_id: str
    content_hash: str
    db_path: pathlib.Path
    token_source: pathlib.Path
    page_id: str | None = None
    video_path: pathlib.Path | None = None
    video_size: int | None = None
    title: str | None = None
    text: str | None = None


# ------------------------------------------------------------------ hash nội dung


def youtube_content_hash(video_path: pathlib.Path, title: str) -> str:
    """Hash nội dung sẽ đăng: tiêu đề + toàn bộ byte của tệp video."""
    digest = hashlib.sha256(b"youtube\0")
    digest.update(title.strip().encode("utf-8"))
    digest.update(b"\0")
    with video_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def facebook_content_hash(text: str) -> str:
    """Hash nội dung sẽ đăng: đúng chuỗi chữ gửi lên Page."""
    return hashlib.sha256(b"facebook\0" + text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ tệp token


def _is_inside(candidate: pathlib.Path, root: pathlib.Path) -> bool:
    return candidate == root or root in candidate.parents


def read_token_file(path: pathlib.Path, *, repo_root: pathlib.Path = REPO_ROOT) -> Credentials:
    """Đọc token từ tệp ngoài repo; từ chối tệp trong repo hoặc quyền rộng hơn 600."""
    resolved = path.expanduser().resolve()
    if _is_inside(resolved, repo_root):
        raise TrialError(
            f"tệp token phải ở ngoài repo: {resolved} nằm trong {repo_root}"
        )
    try:
        info = resolved.stat()
    except OSError as exc:
        raise TrialError(f"không đọc được tệp token ({type(exc).__name__}): {resolved}") from None
    if not stat.S_ISREG(info.st_mode):
        raise TrialError(f"tệp token không phải tệp thường: {resolved}")

    mode = stat.S_IMODE(info.st_mode)
    if mode & _MODE_BITS & ~MAX_TOKEN_FILE_MODE:
        raise TrialError(
            f"quyền tệp token rộng hơn 600 (đang {oct(mode)}): {resolved};"
            " chạy `chmod 600 <tệp>` rồi thử lại"
        )

    try:
        raw = resolved.read_bytes()
    except OSError as exc:
        raise TrialError(f"không đọc được tệp token ({type(exc).__name__}): {resolved}") from None
    try:
        token = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise TrialError(f"tệp token không phải UTF-8: {resolved}") from None
    if not token:
        raise TrialError(f"tệp token rỗng: {resolved}")
    if any(char.isspace() for char in token):
        raise TrialError(f"token chứa khoảng trắng hoặc nhiều dòng: {resolved}")
    return Credentials(token=token, source=resolved)


# ------------------------------------------------------------------ dựng kế hoạch


def _default_db_path() -> pathlib.Path:
    return pathlib.Path(tempfile.gettempdir()) / DEFAULT_DB_NAME


def _check_video(path: pathlib.Path) -> tuple[pathlib.Path, int]:
    resolved = path.expanduser().resolve()
    try:
        info = resolved.stat()
    except OSError as exc:
        raise TrialError(f"không đọc được tệp video ({type(exc).__name__}): {resolved}") from None
    if not stat.S_ISREG(info.st_mode):
        raise TrialError(f"đường dẫn video không phải tệp thường: {resolved}")
    if info.st_size <= 0:
        raise TrialError(f"tệp video rỗng: {resolved}")
    if info.st_size > DEFAULT_MAX_UPLOAD_BYTES:
        raise TrialError(
            f"tệp video lớn hơn giới hạn {DEFAULT_MAX_UPLOAD_BYTES} byte của client:"
            f" {info.st_size} byte"
        )
    return resolved, int(info.st_size)


def _plan_identity(platform: str, content_hash: str, page_id: str | None) -> tuple[str, str]:
    """Trả (tài khoản, content_id) ổn định để khóa chống trùng không đổi giữa các lần."""
    if platform == "youtube":
        return "youtube-main", f"trial-youtube-{content_hash[:16]}"
    assert page_id is not None
    return f"facebook-{page_id}", f"trial-facebook-{content_hash[:16]}"


def build_plan(
    args: argparse.Namespace,
    creds: Credentials,
    *,
    repo_root: pathlib.Path = REPO_ROOT,
) -> Plan:
    """Kiểm tra toàn bộ đầu vào và trả kế hoạch; không gọi mạng, không tạo DB."""
    if args.platform == "youtube":
        if args.page_id or args.text:
            raise TrialError("--platform youtube chỉ nhận --video và --title")
        if args.video is None:
            raise TrialError("--platform youtube cần --video")
        if not args.title or not args.title.strip():
            raise TrialError("--platform youtube cần --title không rỗng")
        title = args.title.strip()
        if len(title) > MAX_TITLE_LENGTH:
            raise TrialError(
                f"--title dài {len(title)} ký tự, vượt giới hạn YouTube {MAX_TITLE_LENGTH}"
            )
        video_path, video_size = _check_video(args.video)
        content_hash = youtube_content_hash(video_path, title)
        account, content_id = _plan_identity("youtube", content_hash, None)
        page_id = None
        text = None
    else:
        if args.video is not None or args.title:
            raise TrialError("--platform facebook chỉ nhận --page-id và --text")
        if not args.page_id or not args.page_id.strip():
            raise TrialError("--platform facebook cần --page-id")
        page_id = args.page_id.strip()
        if not _PAGE_ID_RE.match(page_id):
            raise TrialError(
                "--page-id chỉ được chứa chữ, số, '_', '-' và '.' (dùng làm khóa chống trùng)"
            )
        if not args.text or not args.text.strip():
            raise TrialError("--platform facebook cần --text không rỗng")
        text = args.text
        if len(text) > MAX_TEXT_LENGTH:
            raise TrialError(
                f"--text dài {len(text)} ký tự, vượt giới hạn Facebook {MAX_TEXT_LENGTH}"
            )
        content_hash = facebook_content_hash(text)
        account, content_id = _plan_identity("facebook", content_hash, page_id)
        video_path = None
        video_size = None
        title = None

    db_path = (_default_db_path() if args.db is None else args.db).expanduser().resolve()
    if _is_inside(db_path, repo_root):
        raise TrialError(
            f"tệp DB hàng đợi phải ở ngoài repo (dữ liệu vận hành, không commit): {db_path}"
        )
    if not db_path.parent.is_dir():
        raise TrialError(f"thư mục của --db không tồn tại: {db_path.parent}")

    return Plan(
        platform=args.platform,
        account=account,
        content_id=content_id,
        content_hash=content_hash,
        db_path=db_path,
        token_source=creds.source,
        page_id=page_id,
        video_path=video_path,
        video_size=video_size,
        title=title,
        text=text,
    )


# ------------------------------------------------------------------ in kế hoạch


def _preview(text: str, limit: int = 80) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[:limit]}…"


def print_plan(plan: Plan, *, real: bool, out) -> None:
    """In kế hoạch. Không in token và giữ phần chữ ở mức xem trước ngắn."""
    header = "🚀 ĐANG ĐĂNG THẬT" if real else "📋 Kế hoạch đăng thử (DRY-RUN — không gọi mạng, không đăng)"
    print(header, file=out)
    if plan.platform == "youtube":
        print("  Nền tảng: YouTube — video riêng tư (script không có tùy chọn công khai)", file=out)
        print(f"  Video: {plan.video_path} ({plan.video_size} byte)", file=out)
        print(f"  Tiêu đề: {plan.title}", file=out)
    else:
        print("  Nền tảng: Facebook Page — bài chữ", file=out)
        print(f"  Page id: {plan.page_id}", file=out)
        print(f"  Chữ: {len(plan.text or '')} ký tự — “{_preview(plan.text or '')}”", file=out)
    print(f"  Tài khoản trong hàng đợi: {plan.account}", file=out)
    print(f"  content_id: {plan.content_id}", file=out)
    print(f"  DB hàng đợi: {plan.db_path}", file=out)
    print(f"  Token: đọc từ {plan.token_source} (không in giá trị)", file=out)
    print(f"  Hash nội dung: {plan.content_hash}", file=out)


# ------------------------------------------------------------------ đăng thật


def _rebuild_platform(plan: Plan, creds: Credentials, transport: Transport | None):
    """Dựng client nền tảng. YouTube luôn private: không truyền privacy_status/allow_public."""
    extra: dict[str, object] = {} if transport is None else {"transport": transport}
    if plan.platform == "youtube":
        video = Video(file_path=str(plan.video_path), title=plan.title or "")
        return YoutubeChannel(
            access_token=creds.token,
            load_video=lambda _content_id: video,
            **extra,
        )
    text = plan.text or ""
    return FacebookPage(
        page_token=creds.token,
        page_id=plan.page_id or "",
        load_text=lambda _content_id: text,
        **extra,
    )


def _current_hash_of(plan: Plan) -> Callable[[str], str | None]:
    """Hàm kiểm tra hash lần hai của hàng đợi: đọc lại nội dung ngay trước khi gửi."""

    def current(_content_id: str) -> str | None:
        try:
            if plan.platform == "youtube":
                assert plan.video_path is not None
                return youtube_content_hash(plan.video_path, plan.title or "")
            return facebook_content_hash(plan.text or "")
        except OSError:
            # Không đọc lại được nội dung: trả None để hash lệch -> job failed, không gửi.
            return None

    return current


def redact(message: str, token: str) -> str:
    """Che token trong mọi thông điệp trước khi in (lưới an toàn ngoài lớp của client)."""
    if token:
        message = message.replace(f"Bearer {token}", "<token>")
        message = message.replace(token, "<token>")
    return message


def _unfinished_foreign_ids(plan: Plan) -> list[str]:
    """Trả content_id của job khác chưa xong trong DB; DB chưa có tệp thì coi như sạch.

    Chỉ đọc qua API công khai của hàng đợi (``OpsQueue`` + ``list_jobs``), không ghi.
    """
    if not plan.db_path.exists():
        return []
    try:
        queue = OpsQueue(str(plan.db_path))
        try:
            jobs = queue.list_jobs()
        finally:
            queue.close()
    except (OSError, sqlite3.Error) as exc:
        raise TrialError(
            f"không đọc được DB hàng đợi ({type(exc).__name__}): {plan.db_path};"
            " chỉ dùng tệp DB đăng thử riêng"
        ) from None

    return sorted(
        {
            job.content_id
            for job in jobs
            if job.content_id != plan.content_id and job.state in _BLOCKING_STATES
        }
    )


def check_dedicated_db(plan: Plan) -> None:
    """Từ chối khi DB còn job của nội dung khác chưa xong.

    ``publish_due`` xử lý **mọi** job đến hạn, còn loader nền tảng ở đây bỏ qua
    ``content_id``; trên DB dùng chung, job lạ sẽ bị đánh ``failed`` (hash lệch) và job
    nào có ``approved_hash`` trùng nội dung này sẽ bị đăng dưới khóa của nó. Chỉ gọi ở
    đường đăng thật, sau khi hash đã khớp và trước khi in kế hoạch + ghi DB.
    """
    other_ids = _unfinished_foreign_ids(plan)
    if not other_ids:
        return
    listed = ", ".join(other_ids[:_BLOCKING_IDS_SHOWN])
    if len(other_ids) > _BLOCKING_IDS_SHOWN:
        listed = f"{listed}, …"
    raise TrialError(
        f"DB hàng đợi đang có job khác chưa xong ({listed}): script chỉ đăng trên DB"
        " đăng thử riêng — dùng --db trỏ tới tệp riêng hoặc xử lý các job đó trước"
    )


def publish(plan: Plan, creds: Credentials, *, transport: Transport | None, out) -> int:
    """Duyệt rồi để OpsQueue đăng; trả 0 chỉ khi job ở trạng thái ``sent``."""
    queue = OpsQueue(str(plan.db_path))
    try:
        queue.approve(plan.content_id, plan.account, plan.content_hash, run_at=time.time())
        platform = _rebuild_platform(plan, creds, transport)
        queue.publish_due(time.time(), platform, _current_hash_of(plan))
        job = queue.get(plan.content_id, plan.account)
    finally:
        queue.close()

    if job is None:
        print("❌ Không tìm thấy job sau khi chạy (DB hàng đợi bất thường)", file=out)
        return 1
    print(f"Kết quả job: state={job.state.value} attempts={job.attempts}", file=out)
    if job.remote_id:
        print(f"  remote_id: {job.remote_id}", file=out)
    if job.last_error:
        print(f"  lỗi: {redact(job.last_error, creds.token)}", file=out)
    if job.state is State.SENT:
        return 0
    print(
        "❌ Chưa đăng được (job không ở trạng thái 'sent'; có thể đang /pause hoặc"
        " lỗi tạm thời chờ thử lại); xem trạng thái job trong DB trước khi chạy lại",
        file=out,
    )
    return 1


# ------------------------------------------------------------------ CLI


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Đăng thử một video riêng tư (YouTube) hoặc một bài chữ (Facebook Page) qua Ops.",
        epilog=(
            "Mặc định là dry-run: chỉ kiểm tra đầu vào và in kế hoạch + hash nội dung."
            " Đăng thật cần cả --yes và --approved-hash trùng hash đó (bước duyệt của Giám đốc)."
        ),
    )
    parser.add_argument("--platform", choices=PLATFORMS, required=True)
    parser.add_argument(
        "--token-file",
        type=pathlib.Path,
        required=True,
        help="tệp token ngoài repo, quyền 600 (YouTube: access token OAuth; Facebook: Page token)",
    )
    parser.add_argument("--page-id", help="Page id của Facebook (bắt buộc với --platform facebook)")
    parser.add_argument("--video", type=pathlib.Path, help="tệp video (bắt buộc với YouTube)")
    parser.add_argument("--title", help="tiêu đề video (bắt buộc với YouTube)")
    parser.add_argument("--text", help="chữ của bài Facebook (bắt buộc với facebook)")
    parser.add_argument(
        "--db",
        type=pathlib.Path,
        default=None,
        help=(
            "tệp SQLite của hàng đợi ngoài repo, phải là tệp dành riêng cho đăng thử"
            " (không trỏ vào hàng đợi dịch vụ đang chạy)"
            f"; mặc định {_default_db_path()}"
        ),
    )
    parser.add_argument("--yes", action="store_true", help="thực sự đăng (cần --approved-hash)")
    parser.add_argument(
        "--approved-hash",
        help="hash in ra ở lần dry-run, dán lại để xác nhận Giám đốc đã duyệt",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    transport: Transport | None = None,
    out=None,
    err=None,
) -> int:
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    args = _build_parser().parse_args(argv)

    try:
        creds = read_token_file(args.token_file)
        plan = build_plan(args, creds)
    except TrialError as exc:
        print(f"❌ {exc}", file=err)
        return 2
    except OSError as exc:
        print(f"❌ không đọc được đầu vào ({type(exc).__name__}): {exc}", file=err)
        return 2

    if not args.yes:
        print_plan(plan, real=False, out=out)
        if args.approved_hash:
            print("⚠️  Có --approved-hash nhưng thiếu --yes: vẫn chỉ dry-run.", file=out)
        print(
            "Đăng thật: chạy lại đúng lệnh trên với"
            f" --yes --approved-hash {plan.content_hash}",
            file=out,
        )
        return 0

    if not args.approved_hash or not args.approved_hash.strip():
        print(
            "❌ --yes cần --approved-hash: chạy dry-run trước, đối chiếu kế hoạch rồi dán hash vào",
            file=err,
        )
        return 2
    if args.approved_hash.strip().lower() != plan.content_hash:
        print(
            "❌ Hash không khớp hash nội dung hiện tại: không đăng."
            " Chạy lại dry-run để lấy hash mới (nội dung có thể đã đổi).",
            file=err,
        )
        return 2

    try:
        check_dedicated_db(plan)
    except TrialError as exc:
        print(f"❌ {exc}", file=err)
        return 2

    print_plan(plan, real=True, out=out)
    try:
        return publish(plan, creds, transport=transport, out=out)
    except Exception as exc:  # noqa: BLE001 - mọi lỗi ở biên CLI phải in rồi thoát gọn
        print(f"❌ {type(exc).__name__}: {redact(str(exc), creds.token)}", file=err)
        return 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
