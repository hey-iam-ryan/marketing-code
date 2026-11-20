"""Nghiệp vụ tạo, viết lại và gửi kịch bản nháp, độc lập MCP."""
import json
import re
import sqlite3
import threading
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import approval_resend
import ops_status
import package
from content.brief import BriefError, load_brief, load_package_brief
from content.http import default_transport
from content.llm import LLMError, ModelConfigError, QuotaExhausted, build_text_clients
from content.story_angle import angle_client_from_env
from content.run_text import run_text
from content.text_pipeline import (
    DEFAULT_BIBLE,
    ApprovedMeanwhileError,
    BrandGuardGateError,
    ScriptParseError,
    ScriptValidationError,
    TextPipelineError,
    ToolingError,
    bible_info,
    load_repo_tools,
    run_text_pipeline,
)
from content.textutil import clean_text
from ops_queue import PermanentError, TransientError
from script_review import ScriptReviewFormatError, send_script_review
from telegram_channel import TelegramSender

MAX_REVISION_NOTE_CHARS = 500
# Trạng thái trong bản JSON của Dispatcher (xem ``dispatcher.SCRIPT_REVIEW``).
SCRIPT_REVIEW_STATE = "script_review"

_FINDING = re.compile(r"^\[([A-Za-z0-9_-]+)\]\s+(\$[A-Za-z0-9_.\[\]-]*):")
# Chỉ tên trường ở đầu thông điệp brief được dùng lại; phần sau bị bỏ.
_FIELD_PREFIX = re.compile(
    r"^(?P<field>[A-Za-z_][A-Za-z0-9_]*(?:\[\d+\])?(?:\.[A-Za-z_][A-Za-z0-9_]*)*) "
)


def _clip(text, limit=240):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _brief_detail(error):
    """Chỉ giữ tên trường; không chép giá trị brief hay thông điệp YAML gốc."""
    match = _FIELD_PREFIX.match(str(error))
    if match:
        return f"{match.group('field')} không hợp lệ"
    return "brief thiếu trường, sai kiểu hoặc YAML/JSON không hợp lệ"


def _finding_detail(error, *, limit=5):
    """Chỉ giữ mã lỗi và trường của findings, không chép giá trị model trả về."""
    findings = [str(item) for item in getattr(error, "findings", ())]
    lines = []
    for line in findings[:limit]:
        match = _FINDING.match(line)
        lines.append(f"{match.group(1)} {match.group(2)}" if match else "lỗi không xác định")
    detail = "; ".join(item for item in lines if item)
    if len(findings) > limit:
        detail += f"; … còn {len(findings) - limit} lỗi"
    return _clip(detail, 300)


def _package_detail(error):
    if isinstance(error, package.InvalidContentIdError):
        return "content_id không đúng định dạng vn-NNNN"
    if isinstance(error, package.UnsafePathError):
        return "đường dẫn trong gói không an toàn"
    if isinstance(error, (package.ManifestError, package.MissingFileError)):
        return "manifest hoặc file gói thiếu, sai hợp đồng"
    return "gói nội dung không hợp lệ"


def _pipeline_detail(error):
    if isinstance(error, ToolingError):
        return "không nạp được script kiểm tra của repo"
    if isinstance(error, ScriptParseError):
        return "đầu ra model không phải tài liệu YAML hợp lệ"
    return "dây chuyền chữ dừng trước khi ghi gói"


def _brief_ids(names):
    """Chỉ liệt kê tên file đúng quy ước; tên lạ được gộp thành số đếm."""
    safe = sorted(name for name in names
                  if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name))
    hidden = len(names) - len(safe)
    text = ", ".join(safe) or "không rõ"
    return text + (f" và {hidden} brief khác" if hidden else "")


class DraftError(Exception):
    """Lỗi an toàn để chuyển tới người dùng, kèm giai đoạn và chi tiết đã lọc."""

    def __init__(self, message, *, stage=None, detail=None):
        super().__init__(message)
        self.stage = stage
        self.detail = detail
        self.requests = None
        self.quota_consumed = None
        self.quota_warning = None


def _invalid(message, stage, detail):
    """Lỗi có tóm tắt trong ``str`` để client cũ vẫn đọc được lý do."""
    summary = _clip(detail, 160)
    return DraftError(f"{message}: {summary}" if summary else message, stage=stage, detail=_clip(detail, 300))


def _brief_reason(error):
    """Lý do ngắn, an toàn cho ``list_briefs.skipped_files``."""
    if isinstance(error, DraftError):
        return str(error)
    if isinstance(error, package.InvalidContentIdError):
        return "content_id không đúng định dạng vn-NNNN"
    if isinstance(error, package.PackageError):
        return "brief không đọc được hoặc không hợp lệ"
    if isinstance(error, BriefError):
        return _brief_detail(error)
    if isinstance(error, OSError):
        return "không đọc được file brief"
    return "brief không hợp lệ"


class ScriptDrafts:
    def __init__(self, environ, *, llm_transport=None, telegram_transport=None, clients=None,
                 clock=None, dispatcher_jobs=None):
        self.settings = dict(environ)
        self.llm_transport = llm_transport
        self.telegram_transport = telegram_transport
        self.clients = clients
        self.clock = clock or (lambda tz: datetime.now(tz))
        self.dispatcher_jobs = dispatcher_jobs or (
            lambda: ops_status.collect_dispatcher_jobs(self.settings, time.time())
        )
        self.lock = threading.Lock()

    def _root(self):
        return Path(self.settings.get("PACKAGES_ROOT") or "/packages")

    def _brief(self, brief_id):
        if not isinstance(brief_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", brief_id) or ".." in brief_id:
            raise DraftError(
                "Mã brief không hợp lệ", stage="brief",
                detail="chỉ dùng chữ thường ASCII, số, dấu chấm, gạch ngang hoặc gạch dưới; tối đa 64 ký tự",
            )
        root = Path(self.settings.get("BRIEFS_DIR") or "/briefs").resolve()
        for ext in (".yaml", ".yml"):
            path = root / (brief_id + ext)
            if path.exists():
                resolved = path.resolve()
                if root not in resolved.parents or not resolved.is_file():
                    raise DraftError(
                        "Đường dẫn brief không hợp lệ", stage="brief",
                        detail="file brief phải nằm trong thư mục briefs và không phải symlink ra ngoài",
                    )
                return resolved
        # brief_id là tên file; content_id do brief trả về. Nhận content_id khi chỉ có một brief khớp.
        matches = []
        for path in sorted((*root.glob("*.yaml"), *root.glob("*.yml"))):
            resolved = path.resolve()
            if root not in resolved.parents or not resolved.is_file():
                continue
            try:
                if load_brief(resolved).content_id == brief_id:
                    matches.append(path.stem)
            except (BriefError, package.PackageError, OSError, ValueError):
                continue
        if len(matches) == 1:
            return self._brief(matches[0])
        if len(matches) > 1:
            names = _brief_ids(matches)
            raise DraftError(
                f"Brief trùng content_id: {names}", stage="brief",
                detail=f"content_id này thuộc nhiều brief: {names}; dùng brief_id",
            )
        raise DraftError(
            "Không tìm thấy brief", stage="brief",
            detail=f"không có file '{brief_id}.yaml' hoặc '{brief_id}.yml', và không brief hợp lệ nào có content_id này",
        )

    def _directory(self, content_id):
        try:
            package.validate_content_id(content_id)
            root = self._root().resolve()
            directory = root / content_id
            if content_id not in package.list_packages(root) or root not in directory.resolve().parents:
                raise DraftError("Không tìm thấy gói kịch bản", stage="package")
            for name in ("script.yaml", "report.json"):
                path = directory / name
                if not path.is_file() or directory.resolve() not in path.resolve().parents:
                    raise DraftError("Gói kịch bản không hợp lệ", stage="package")
            return directory
        except (package.PackageError, TypeError):
            raise DraftError("Mã gói không hợp lệ", stage="package") from None

    def _target(self):
        """Đích gửi: SCRIPT_REVIEW_* nếu đặt, nếu không dùng topic duyệt APPROVAL_*.

        Chat và thread luôn lấy cùng một nhóm biến để không ghép thread của chat khác.
        """
        for prefix in ("SCRIPT_REVIEW", "APPROVAL"):
            chat = self.settings.get(f"{prefix}_TELEGRAM_CHAT_ID", "").strip()
            if chat:
                return chat, self.settings.get(f"{prefix}_TELEGRAM_THREAD_ID", "").strip()
        return "", ""

    def _sender(self):
        # Bot riêng của Ops, cùng bot gửi thẻ duyệt; không dùng bot của Hermes.
        token = self.settings.get("TELEGRAM_CHANNEL_BOT_TOKEN", "").strip()
        chat, thread = self._target()
        if not token or not chat:
            raise DraftError("Thiếu cấu hình đích gửi hoặc token Telegram", stage="config")
        try:
            return TelegramSender(token, chat, message_thread_id=int(thread) if thread else None,
                                  transport=self.telegram_transport)
        except ValueError:
            raise DraftError("Cấu hình đích gửi Telegram không hợp lệ", stage="config") from None

    def _quota(self, delta, day=None, *, sending=False):
        try:
            key = "SCRIPT_DRAFT_DAILY_SEND_LIMIT" if sending else "SCRIPT_DRAFT_DAILY_LIMIT"
            limit = int(self.settings.get(key) or ("10" if sending else "5"))
            table = "daily_sends" if sending else "daily"
            if not 1 <= limit <= 50:
                raise ValueError()
            zone = ZoneInfo(self.settings.get("REPORT_TIMEZONE") or "Asia/Saigon")
            day = day or self.clock(zone).astimezone(zone).date().isoformat()
            db = Path(self.settings.get("SCRIPT_DRAFT_STATE_DB") or "/data/script-drafts.db")
            db.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(db, timeout=10) as con:
                con.execute(f"CREATE TABLE IF NOT EXISTS {table} (day TEXT PRIMARY KEY, count INTEGER NOT NULL)")
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(f"SELECT count FROM {table} WHERE day = ?", (day,)).fetchone()
                count = row[0] if row else 0
                if delta > 0 and count >= limit:
                    raise DraftError("Đã hết lượt gửi lại kịch bản hôm nay" if sending else "Đã hết lượt tạo kịch bản hôm nay", stage="quota")
                count = max(0, count + delta)
                con.execute(f"INSERT INTO {table} VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET count=excluded.count", (day, count))
            return limit - count, day
        except DraftError:
            raise
        except Exception:
            raise DraftError("Cấu hình hoặc lưu trữ hạn mức không hợp lệ", stage="quota") from None

    def _revision_quota(self, delta, content_id, day=None):
        """Đếm lượt viết lại theo từng ``content_id`` trong ngày, cùng DB hạn mức."""
        try:
            limit = int(self.settings.get("SCRIPT_REVISE_DAILY_LIMIT") or "3")
            if not 1 <= limit <= 50:
                raise ValueError()
            zone = ZoneInfo(self.settings.get("REPORT_TIMEZONE") or "Asia/Saigon")
            day = day or self.clock(zone).astimezone(zone).date().isoformat()
            db = Path(self.settings.get("SCRIPT_DRAFT_STATE_DB") or "/data/script-drafts.db")
            db.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(db, timeout=10) as con:
                con.execute(
                    "CREATE TABLE IF NOT EXISTS daily_revisions ("
                    "day TEXT NOT NULL, content_id TEXT NOT NULL, count INTEGER NOT NULL,"
                    " PRIMARY KEY (day, content_id))"
                )
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(
                    "SELECT count FROM daily_revisions WHERE day = ? AND content_id = ?",
                    (day, content_id),
                ).fetchone()
                count = row[0] if row else 0
                if delta > 0 and count >= limit:
                    raise DraftError(
                        "Đã hết lượt viết lại kịch bản cho video này hôm nay",
                        stage="quota",
                        detail=f"tối đa {limit} lượt mỗi video mỗi ngày; thử lại sau 00:00",
                    )
                count = max(0, count + delta)
                con.execute(
                    "INSERT INTO daily_revisions (day, content_id, count) VALUES (?, ?, ?)"
                    " ON CONFLICT(day, content_id) DO UPDATE SET count=excluded.count",
                    (day, content_id, count),
                )
            return limit - count, day
        except DraftError:
            raise
        except Exception:
            raise DraftError("Cấu hình hoặc lưu trữ hạn mức không hợp lệ", stage="quota") from None

    @staticmethod
    def _revision_content_id(value):
        try:
            return package.validate_content_id(value)
        except (package.PackageError, TypeError):
            raise DraftError(
                "Mã nội dung không hợp lệ", stage="content_id",
                detail="content_id phải đúng dạng <channel>-<số>, ví dụ vn-0201",
            ) from None

    @staticmethod
    def _revision_note(note):
        if not isinstance(note, str):
            raise DraftError(
                "Ghi chú viết lại không hợp lệ", stage="request",
                detail="note phải là chuỗi",
            )
        text = clean_text(note)
        if not text:
            raise DraftError(
                "Ghi chú viết lại không được rỗng", stage="request",
                detail="nhập ghi chú ngắn theo yêu cầu của Giám đốc",
            )
        if len(text) > MAX_REVISION_NOTE_CHARS:
            raise DraftError(
                "Ghi chú viết lại quá dài", stage="request",
                detail=f"tối đa {MAX_REVISION_NOTE_CHARS} ký tự sau khi gộp khoảng trắng",
            )
        return text

    def _dispatcher_job_state(self, content_id):
        """Trạng thái job Dispatcher cho ``content_id``; ``None`` khi không có job.

        Bản trạng thái thiếu, cũ hoặc không đọc được thì từ chối thay vì đoán, vì
        gửi thêm nút cho job đang chạy sẽ tạo hai yêu cầu duyệt. Job không có trong
        bản trạng thái cũng bị ``revise_script`` từ chối: job mới chưa kịp vào bản
        trạng thái hoặc job đã dừng không được phép viết lại.
        """
        try:
            payload = self.dispatcher_jobs()
        except ops_status.DispatcherStatusError:
            raise DraftError(
                "Không đọc được trạng thái Ops", stage="state",
                detail="bản trạng thái Dispatcher thiếu hoặc không hợp lệ; kiểm tra Ops đang chạy rồi thử lại",
            ) from None
        except Exception:
            raise DraftError(
                "Không đọc được trạng thái Ops", stage="state",
                detail="chưa đọc được bản trạng thái Dispatcher; kiểm tra Ops đang chạy rồi thử lại",
            ) from None
        if not isinstance(payload, Mapping) or payload.get("ok") is not True:
            raise DraftError(
                "Không đọc được trạng thái Ops", stage="state",
                detail="bản trạng thái Dispatcher thiếu hoặc cũ; kiểm tra Ops đang chạy rồi thử lại",
            )
        jobs = payload.get("jobs")
        if not isinstance(jobs, list):
            raise DraftError(
                "Không đọc được trạng thái Ops", stage="state",
                detail="bản trạng thái Dispatcher không có danh sách job hợp lệ",
            )
        for job in jobs:
            if isinstance(job, Mapping) and job.get("content_id") == content_id:
                state = job.get("state")
                return state if isinstance(state, str) else None
        return None

    def list_briefs(self):
        root = Path(self.settings.get("BRIEFS_DIR") or "/briefs")
        items, skipped = [], []
        for path in sorted((*root.glob("*.yaml"), *root.glob("*.yml"))):
            try:
                safe = self._brief(path.stem)
                if safe != path.resolve():
                    raise DraftError("Brief trùng mã", stage="brief")
                brief = load_brief(safe)
                items.append({"brief_id": path.stem, "content_id": brief.content_id,
                              "title": brief.title, "frame": brief.frame})
            except (BriefError, package.PackageError, DraftError, ValueError, OSError) as exc:
                skipped.append({"file": path.name, "reason": _brief_reason(exc)})
        return {"briefs": items, "skipped": len(skipped), "skipped_files": skipped}

    def list_script_drafts(self):
        items = []
        for content_id in package.list_packages(self._root()):
            try:
                directory = self._directory(content_id)
                manifest = package.read_manifest(self._root(), content_id)
                report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
                guard = report.get("brand_guard", {})
                items.append({"content_id": content_id, "state": manifest["state"],
                              "score": guard.get("score"), "passed": guard.get("passed")})
            except (DraftError, package.PackageError, OSError, ValueError, AttributeError):
                continue
        return {"drafts": items}

    def _send(self, directory, sender):
        try:
            return send_script_review(directory, sender.send)
        except (RuntimeError, ScriptReviewFormatError) as exc:
            # Cả hai thông điệp do mã viết sẵn, không chứa token, chat id hay nội dung.
            raise DraftError(str(exc), stage="send") from None
        except Exception:
            raise DraftError("Kịch bản hoặc báo cáo không hợp lệ", stage="send") from None

    @staticmethod
    def _requests_used(active, before):
        if not active:
            return 0
        return sum(
            max(0, int(getattr(client, "requests_used", 0)) - before.get(role, 0))
            for role, client in active.items()
        )

    def _clients_with_angle(self):
        """Writer/reviewer kèm client góc để hạn mức đếm cả request của bước góc.

        ``run_text`` tự dựng client góc khi chạy CLI, nhưng ``ScriptDrafts`` cần thấy
        client đó trong mapping của mình trước và sau lượt chạy để tính request đã dùng
        và hoàn hạn mức đúng.
        """
        active = self.clients or build_text_clients(
            self.llm_transport or default_transport(), environ=self.settings
        )
        if not isinstance(active, Mapping) or active.get("angle") is not None:
            return active
        angle = angle_client_from_env(
            self.llm_transport or default_transport(), environ=self.settings
        )
        if angle is None:
            return active
        return {**active, "angle": angle}

    def create_script_draft(self, brief_id):
        active = None
        before = {}
        reserved = False
        released = False
        quota_warning = None
        day = None
        try:
            sender = self._sender()
            if not self.lock.acquire(blocking=False):
                raise DraftError("Đang có một job tạo kịch bản", stage="request",
                                 detail="job khác đang chạy; chờ xong rồi gọi lại")
            try:
                path = self._brief(brief_id)
                brief = load_brief(path)
                active = self._clients_with_angle()
                before = {role: int(getattr(client, "requests_used", 0))
                          for role, client in active.items()}
                remaining, day = self._quota(1)
                reserved = True
                result = run_text(card_path=path, out_root=self._root(),
                                  repo_root=Path(self.settings.get("OPS_REPO_ROOT") or "/app"),
                                  environ=self.settings, transport=self.llm_transport, clients=active)
                sent = self._send(self._directory(brief.content_id), sender)
                return {"content_id": result.content_id, "status": result.status,
                        "score": result.brand_guard.get("score"), "passed": result.passed,
                        "requests": result.requests, "messages_sent": sent, "remaining_today": remaining}
            except DraftError:
                raise
            except QuotaExhausted:
                raise DraftError("Đã hết hạn mức model", stage="model_quota",
                                 detail="model miễn phí báo hết hạn mức; chờ hạn mức reset rồi thử lại") from None
            except ModelConfigError:
                raise DraftError("Cấu hình model không hợp lệ", stage="model_config",
                                 detail="kiểm tra biến model, key và trần request của writer/reviewer") from None
            except BriefError as exc:
                raise _invalid("Brief không hợp lệ", "brief", _brief_detail(exc)) from None
            except package.InvalidContentIdError:
                raise _invalid("Brief không hợp lệ", "brief",
                               "content_id không đúng định dạng vn-NNNN") from None
            except BrandGuardGateError as exc:
                raise _invalid("Brand Guard chặn kịch bản", "brand_guard", _finding_detail(exc)) from None
            except ScriptValidationError as exc:
                raise _invalid("Kịch bản không đạt kiểm tra", "script", _finding_detail(exc)) from None
            except TextPipelineError as exc:
                raise _invalid("Dây chuyền chữ lỗi", "pipeline", _pipeline_detail(exc)) from None
            except package.PackageError as exc:
                raise _invalid("Gói kịch bản không hợp lệ", "package", _package_detail(exc)) from None
            except ValueError as exc:
                text = str(exc)
                # Chỉ chọn nhãn cố định; không chép thông điệp có giá trị từ brief.
                if text.startswith("frame "):
                    detail = "frame không thuộc danh sách khung cho phép"
                elif text.startswith("threshold "):
                    detail = "ngưỡng Brand Guard phải trong khoảng 1–5"
                else:
                    detail = "giá trị không hợp lệ trong dây chuyền chữ"
                raise _invalid("Dữ liệu kịch bản không hợp lệ", "pipeline", detail) from None
            except LLMError:
                raise DraftError("Lỗi model khi tạo kịch bản", stage="model",
                                 detail="model trả lỗi, hết ngân sách hoặc không phản hồi; xem log Ops") from None
            except OSError:
                raise DraftError("Lỗi đọc hoặc ghi dữ liệu", stage="io",
                                 detail="kiểm tra quyền ghi kho gói và dung lượng đĩa") from None
            finally:
                try:
                    if reserved and active and self._requests_used(active, before) == 0:
                        try:
                            self._quota(-1, day)
                        except DraftError:
                            # Giữ lỗi gốc; lượt vẫn bị tính và báo cảnh báo riêng.
                            quota_warning = "không hoàn được lượt hạn mức ngày; kiểm tra DB hạn mức"
                        else:
                            released = True
                finally:
                    self.lock.release()
        except DraftError as exc:
            if exc.requests is None:
                exc.requests = self._requests_used(active, before)
                exc.quota_consumed = bool(reserved and not released)
            if quota_warning and exc.quota_warning is None:
                exc.quota_warning = quota_warning
            raise

    def _run_revision(self, brief, note, clients, revision_count):
        """Chạy lại dây chuyền chữ với góp ý là dữ liệu; chỉ trả kết quả khi đã ghi gói."""
        repo_root = Path(self.settings.get("OPS_REPO_ROOT") or "/app")
        bible_path = repo_root / DEFAULT_BIBLE
        try:
            bible_text = bible_path.read_text(encoding="utf-8")
        except OSError:
            raise TextPipelineError("không đọc được Channel Bible") from None
        if not bible_text.strip():
            raise TextPipelineError("Channel Bible rỗng")
        tools = load_repo_tools(repo_root)
        angle = clients.get("angle") if hasattr(clients, "get") else None
        if angle is None:
            angle = angle_client_from_env(
                self.llm_transport or default_transport(), environ=self.settings
            )
        return run_text_pipeline(
            brief=brief,
            bible_text=bible_text,
            bible=bible_info(bible_text, bible_path, repo_root),
            history=None,
            tools=tools,
            writer=clients["writer-vn"],
            reviewer=clients["reviewer"],
            out_root=self._root(),
            revision_hint=note,
            allow_approved_revision=False,
            revision_count=revision_count,
            revised_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            angle=angle,
        )

    def revise_script(self, content_id, note):
        """Viết lại kịch bản đang chờ duyệt theo góp ý; không duyệt, không đăng.

        Chỉ nhận job Dispatcher đang ở ``script_review`` trong bản trạng thái; job thiếu
        khỏi bản trạng thái, job đã dừng hoặc gói không còn ``draft`` đều bị từ chối
        trước khi gọi model. Tool không gửi tin: Dispatcher tự phát hiện digest đổi và
        gửi nút mới. Lỗi trước lời gọi model hoàn cả hạn mức ngày và hạn mức viết lại
        của video.
        """
        active = None
        before = {}
        reserved = False
        revision_reserved = False
        released = False
        revision_released = False
        quota_warning = None
        day = None
        try:
            content_id = self._revision_content_id(content_id)
            note = self._revision_note(note)
            job_state = self._dispatcher_job_state(content_id)
            if not self.lock.acquire(blocking=False):
                raise DraftError(
                    "Đang có một job tạo kịch bản", stage="request",
                    detail="job khác đang chạy; chờ xong rồi gọi lại",
                )
            try:
                if job_state != SCRIPT_REVIEW_STATE:
                    if job_state is None:
                        detail = (
                            "không thấy job Dispatcher cho nội dung này trong bản"
                            " trạng thái; chỉ kịch bản đang chờ duyệt trong dây chuyền"
                            " (script_review) mới viết lại được; bản nháp cũ muốn sửa"
                            " thì tạo thẻ mới"
                        )
                    else:
                        detail = (
                            f"job đang ở trạng thái '{job_state}'; chỉ kịch bản đang"
                            " chờ duyệt trong dây chuyền (script_review) mới viết lại"
                            " được; bản nháp cũ muốn sửa thì tạo thẻ mới"
                        )
                    raise DraftError(
                        "Chỉ viết lại được kịch bản đang chờ duyệt",
                        stage="state", detail=detail,
                    )
                directory = self._directory(content_id)
                manifest = package.read_manifest(self._root(), content_id)
                if manifest.get("state") != "draft":
                    # Bản trạng thái có thể chậm vài giây so với lúc Giám đốc bấm ✅.
                    raise DraftError(
                        "Kịch bản không còn chờ duyệt", stage="state",
                        detail=(
                            f"gói đang ở trạng thái '{manifest.get('state')}';"
                            " không viết lại bản đã được duyệt"
                        ),
                    )
                try:
                    revision_count = int(manifest.get("revision_count") or 0) + 1
                except (TypeError, ValueError):
                    revision_count = 1
                brief = load_package_brief(directory, content_id=content_id)
                active = self._clients_with_angle()
                before = {role: int(getattr(client, "requests_used", 0))
                          for role, client in active.items()}
                remaining_revisions, day = self._revision_quota(1, content_id)
                revision_reserved = True
                remaining, day = self._quota(1, day)
                reserved = True
                result = self._run_revision(brief, note, active, revision_count)
                return {
                    "content_id": result.content_id,
                    "status": result.status,
                    "score": result.brand_guard.get("score"),
                    "passed": result.passed,
                    "requests": result.requests,
                    "revision_count": revision_count,
                    "remaining_revisions_today": remaining_revisions,
                    "remaining_today": remaining,
                    "buttons": "dispatcher",
                    "messages_sent": 0,
                    "message": (
                        "Đã viết lại kịch bản; Ops sẽ gửi nút duyệt mới cho bản này"
                        " trong nhịp Dispatcher kế tiếp (khoảng một phút)."
                    ),
                }
            except DraftError:
                raise
            except QuotaExhausted:
                raise DraftError("Đã hết hạn mức model", stage="model_quota",
                                 detail="model miễn phí báo hết hạn mức; chờ hạn mức reset rồi thử lại") from None
            except ModelConfigError:
                raise DraftError("Cấu hình model không hợp lệ", stage="model_config",
                                 detail="kiểm tra biến model, key và trần request của writer/reviewer") from None
            except BriefError as exc:
                raise _invalid("Brief trong gói không hợp lệ", "brief", _brief_detail(exc)) from None
            except package.InvalidContentIdError:
                raise _invalid("Brief trong gói không hợp lệ", "brief",
                               "content_id không đúng định dạng vn-NNNN") from None
            except BrandGuardGateError as exc:
                raise _invalid("Brand Guard chặn kịch bản", "brand_guard", _finding_detail(exc)) from None
            except ScriptValidationError as exc:
                raise _invalid("Kịch bản không đạt kiểm tra", "script", _finding_detail(exc)) from None
            except TextPipelineError as exc:
                raise _invalid("Dây chuyền chữ lỗi", "pipeline", _pipeline_detail(exc)) from None
            except ApprovedMeanwhileError:
                raise DraftError(
                    "Kịch bản đã được duyệt trong lúc viết lại", stage="state",
                    detail=(
                        "Giám đốc đã duyệt bản đang có trong lúc model viết;"
                        " giữ nguyên bản đã duyệt, không ghi bản mới"
                    ),
                ) from None
            except package.PackageError as exc:
                raise _invalid("Gói kịch bản không hợp lệ", "package", _package_detail(exc)) from None
            except ValueError as exc:
                text = str(exc)
                if text.startswith("frame "):
                    detail = "frame không thuộc danh sách khung cho phép"
                elif text.startswith("threshold "):
                    detail = "ngưỡng Brand Guard phải trong khoảng 1–5"
                else:
                    detail = "giá trị không hợp lệ trong dây chuyền chữ"
                raise _invalid("Dữ liệu kịch bản không hợp lệ", "pipeline", detail) from None
            except LLMError:
                raise DraftError("Lỗi model khi viết lại kịch bản", stage="model",
                                 detail="model trả lỗi, hết ngân sách hoặc không phản hồi; xem log Ops") from None
            except OSError:
                raise DraftError("Lỗi đọc hoặc ghi dữ liệu", stage="io",
                                 detail="kiểm tra quyền ghi kho gói và dung lượng đĩa") from None
            finally:
                try:
                    if active and self._requests_used(active, before) == 0:
                        if reserved:
                            try:
                                self._quota(-1, day)
                            except DraftError:
                                quota_warning = (
                                    "không hoàn được lượt hạn mức ngày; kiểm tra DB hạn mức"
                                )
                            else:
                                released = True
                        if revision_reserved:
                            try:
                                self._revision_quota(-1, content_id, day)
                            except DraftError:
                                quota_warning = quota_warning or (
                                    "không hoàn được lượt viết lại; kiểm tra DB hạn mức"
                                )
                            else:
                                revision_released = True
                finally:
                    self.lock.release()
        except DraftError as exc:
            if exc.requests is None:
                exc.requests = self._requests_used(active, before)
                exc.quota_consumed = bool(
                    (reserved and not released)
                    or (revision_reserved and not revision_released)
                )
            if quota_warning and exc.quota_warning is None:
                exc.quota_warning = quota_warning
            raise

    def send_script_draft(self, content_id):
        sender = self._sender()
        directory = self._directory(content_id)
        _, day = self._quota(1, sending=True)
        try:
            sent = self._send(directory, sender)
        except Exception:
            self._quota(-1, day, sending=True)
            raise
        return {"content_id": content_id, "messages_sent": sent}

    def resend_approval(self, content_id):
        """Xin Ops đăng lại nút duyệt đang chờ; không bao giờ tự duyệt.

        Chỉ ghi một tệp yêu cầu nhỏ vào volume riêng cho ``ops-mcp``; Ops kiểm tra
        yêu cầu còn ``pending``, job Dispatcher còn đúng bước duyệt và giới hạn 2
        phút mỗi nội dung. Trả lời của Ops quyết định thành công, đang xử lý hay
        lỗi, nên Hermes không báo nhầm khi Ops không chạy.
        """
        root = str(
            self.settings.get(approval_resend.RESEND_DIR_ENV) or ""
        ).strip()
        if not root:
            raise DraftError(
                "Chưa bật kênh gửi lại yêu cầu duyệt", stage="config",
                detail="thiếu APPROVAL_RESEND_DIR trên ops-mcp",
            )
        try:
            content_id = package.validate_content_id(content_id)
        except package.PackageError:
            raise DraftError(
                "Mã nội dung không hợp lệ", stage="content_id",
                detail="content_id phải đúng dạng <channel>-<số>, ví dụ vn-0201",
            ) from None
        try:
            reply = approval_resend.submit(root, content_id)
        except package.InvalidContentIdError:
            raise DraftError(
                "Mã nội dung không hợp lệ", stage="content_id",
                detail="content_id phải đúng dạng <channel>-<số>, ví dụ vn-0201",
            ) from None
        except approval_resend.ResendChannelError as exc:
            raise DraftError(str(exc), stage="resend") from None
        except OSError:
            raise DraftError(
                "Không ghi được yêu cầu gửi lại duyệt", stage="resend",
                detail="kiểm tra volume approval-requests của ops-mcp",
            ) from None
        if reply.pending:
            return {
                "content_id": content_id,
                "status": "resend_processing",
                "message": "Ops đang xử lý yêu cầu gửi lại; nút ✅/❌ mới sẽ xuất"
                " hiện trong khoảng một phút nếu Ops nhận được, kiểm tra lại sau"
                " ít giây.",
            }
        if not reply.ok:
            raise DraftError(
                reply.error or "Không gửi lại được yêu cầu duyệt",
                stage="resend",
            )
        return {
            "content_id": content_id,
            "status": "resend_requested",
            "message": "Đã gửi yêu cầu gửi lại duyệt; nút ✅/❌ mới sẽ xuất hiện"
            " trong khoảng một phút ở cuối topic #duyệt và được ghim khi Ops"
            " đăng.",
        }

    def get_bot_info(self):
        """Kiểm tra bot và quyền của bot trong chat duyệt; không gửi tin, không gọi model."""
        sender = self._sender()
        try:
            me = sender.get_me()
        except (TransientError, PermanentError):
            raise DraftError("Lỗi Telegram khi đọc thông tin bot") from None
        bot_id = me.get("id")
        if isinstance(bot_id, bool) or not isinstance(bot_id, int):
            raise DraftError("Telegram trả thông tin bot không hợp lệ")
        try:
            status = sender.member_status(bot_id)
        except (TransientError, PermanentError):
            # Mô tả lỗi của Telegram có thể nhắc tới chat; chỉ báo trạng thái chung.
            status = "không truy cập được"
        return {"username": me.get("username"),
                "can_join_groups": me.get("can_join_groups"),
                "can_read_all_group_messages": me.get("can_read_all_group_messages"),
                "review_chat_status": status,
                "review_thread_configured": bool(self._target()[1])}
