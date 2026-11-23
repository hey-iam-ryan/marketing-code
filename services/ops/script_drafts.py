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
import telegram_topics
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
        return f"{match.group('field')} is invalid"
    return "brief is missing a field, has the wrong type, or is not valid YAML/JSON"


def _finding_detail(error, *, limit=5):
    """Chỉ giữ mã lỗi và trường của findings, không chép giá trị model trả về."""
    findings = [str(item) for item in getattr(error, "findings", ())]
    lines = []
    for line in findings[:limit]:
        match = _FINDING.match(line)
        lines.append(f"{match.group(1)} {match.group(2)}" if match else "unknown error")
    detail = "; ".join(item for item in lines if item)
    if len(findings) > limit:
        detail += f"; … {len(findings) - limit} more errors"
    return _clip(detail, 300)


def _package_detail(error):
    if isinstance(error, package.InvalidContentIdError):
        return "content_id does not match the vn-NNNN format"
    if isinstance(error, package.UnsafePathError):
        return "unsafe path in the package"
    if isinstance(error, (package.ManifestError, package.MissingFileError)):
        return "package manifest or files are missing or violate the contract"
    return "invalid content package"


def _pipeline_detail(error):
    if isinstance(error, ToolingError):
        return "could not load the repo check scripts"
    if isinstance(error, ScriptParseError):
        return "model output is not a valid YAML document"
    return "text pipeline stopped before writing the package"


def _brief_ids(names):
    """Chỉ liệt kê tên file đúng quy ước; tên lạ được gộp thành số đếm."""
    safe = sorted(name for name in names
                  if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name))
    hidden = len(names) - len(safe)
    text = ", ".join(safe) or "unknown"
    return text + (f" and {hidden} more briefs" if hidden else "")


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
        return "content_id does not match the vn-NNNN format"
    if isinstance(error, package.PackageError):
        return "brief could not be read or is invalid"
    if isinstance(error, BriefError):
        return _brief_detail(error)
    if isinstance(error, OSError):
        return "could not read the brief file"
    return "invalid brief"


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
                "Invalid brief code", stage="brief",
                detail="use lowercase ASCII letters, digits, dots, dashes or underscores; at most 64 characters",
            )
        root = Path(self.settings.get("BRIEFS_DIR") or "/briefs").resolve()
        for ext in (".yaml", ".yml"):
            path = root / (brief_id + ext)
            if path.exists():
                resolved = path.resolve()
                if root not in resolved.parents or not resolved.is_file():
                    raise DraftError(
                        "Invalid brief path", stage="brief",
                        detail="the brief file must be inside the briefs directory and must not be a symlink outside it",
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
                f"Duplicate brief content_id: {names}", stage="brief",
                detail=f"this content_id belongs to several briefs: {names}; use brief_id",
            )
        raise DraftError(
            "Brief not found", stage="brief",
            detail=f"no '{brief_id}.yaml' or '{brief_id}.yml' file, and no valid brief has this content_id",
        )

    def _directory(self, content_id):
        try:
            package.validate_content_id(content_id)
            root = self._root().resolve()
            directory = root / content_id
            if content_id not in package.list_packages(root) or root not in directory.resolve().parents:
                raise DraftError("Script package not found", stage="package")
            for name in ("script.yaml", "report.json"):
                path = directory / name
                if not path.is_file() or directory.resolve() not in path.resolve().parents:
                    raise DraftError("Invalid script package", stage="package")
            return directory
        except (package.PackageError, TypeError):
            raise DraftError("Invalid package code", stage="package") from None

    def _target(self):
        """Đích gửi: SCRIPT_REVIEW_* nếu đặt, nếu không dùng topic duyệt APPROVAL_*.

        Chat và thread luôn lấy cùng một nhóm biến để không ghép thread của chat khác.
        T055: đặt ``TELEGRAM_SINGLE_TOPIC_THREAD_ID`` thì nháp kịch bản cũng đi vào
        topic chung, chat lấy chat của topic chung nếu có.
        """
        try:
            single = telegram_topics.single_topic_from_env(self.settings)
        except (TypeError, ValueError):
            raise DraftError(
                "Invalid Telegram send target configuration", stage="config"
            ) from None
        if single is not None:
            if single.chat_id:
                return single.chat_id, str(single.thread_id)
            for prefix in ("SCRIPT_REVIEW", "APPROVAL"):
                chat = self.settings.get(f"{prefix}_TELEGRAM_CHAT_ID", "").strip()
                if chat:
                    return chat, str(single.thread_id)
            return "", str(single.thread_id)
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
            raise DraftError("Missing Telegram send target or token", stage="config")
        try:
            return TelegramSender(token, chat, message_thread_id=int(thread) if thread else None,
                                  transport=self.telegram_transport)
        except ValueError:
            raise DraftError("Invalid Telegram send target configuration", stage="config") from None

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
                    raise DraftError("Daily script resend limit reached" if sending else "Daily script draft limit reached", stage="quota")
                count = max(0, count + delta)
                con.execute(f"INSERT INTO {table} VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET count=excluded.count", (day, count))
            return limit - count, day
        except DraftError:
            raise
        except Exception:
            raise DraftError("Invalid quota configuration or storage", stage="quota") from None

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
                        "Daily script revision limit reached for this video",
                        stage="quota",
                        detail=f"at most {limit} revisions per video per day; try again after 00:00",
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
            raise DraftError("Invalid quota configuration or storage", stage="quota") from None

    @staticmethod
    def _revision_content_id(value):
        try:
            return package.validate_content_id(value)
        except (package.PackageError, TypeError):
            raise DraftError(
                "Invalid content ID", stage="content_id",
                detail="content_id must match <channel>-<number>, for example vn-0201",
            ) from None

    @staticmethod
    def _revision_note(note):
        if not isinstance(note, str):
            raise DraftError(
                "Invalid revision note", stage="request",
                detail="note must be a string",
            )
        text = clean_text(note)
        if not text:
            raise DraftError(
                "Revision note must not be empty", stage="request",
                detail="enter a short note with the Director's request",
            )
        if len(text) > MAX_REVISION_NOTE_CHARS:
            raise DraftError(
                "Revision note is too long", stage="request",
                detail=f"at most {MAX_REVISION_NOTE_CHARS} characters after collapsing whitespace",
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
                "Could not read Ops status", stage="state",
                detail="the Dispatcher status snapshot is missing or invalid; check that Ops is running and try again",
            ) from None
        except Exception:
            raise DraftError(
                "Could not read Ops status", stage="state",
                detail="could not read the Dispatcher status snapshot; check that Ops is running and try again",
            ) from None
        if not isinstance(payload, Mapping) or payload.get("ok") is not True:
            raise DraftError(
                "Could not read Ops status", stage="state",
                detail="the Dispatcher status snapshot is missing or stale; check that Ops is running and try again",
            )
        jobs = payload.get("jobs")
        if not isinstance(jobs, list):
            raise DraftError(
                "Could not read Ops status", stage="state",
                detail="the Dispatcher status snapshot has no valid job list",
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
                    raise DraftError("Duplicate brief code", stage="brief")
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
            raise DraftError("Invalid script or report", stage="send") from None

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
                raise DraftError("A script job is already running", stage="request",
                                 detail="another job is running; wait for it to finish and call again")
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
                raise DraftError("Model quota exhausted", stage="model_quota",
                                 detail="the free model reported an exhausted quota; wait for the quota to reset and try again") from None
            except ModelConfigError:
                raise DraftError("Invalid model configuration", stage="model_config",
                                 detail="check the model variables, keys and the writer/reviewer request limit") from None
            except BriefError as exc:
                raise _invalid("Invalid brief", "brief", _brief_detail(exc)) from None
            except package.InvalidContentIdError:
                raise _invalid("Invalid brief", "brief",
                               "content_id does not match the vn-NNNN format") from None
            except BrandGuardGateError as exc:
                raise _invalid("Brand Guard blocked the script", "brand_guard", _finding_detail(exc)) from None
            except ScriptValidationError as exc:
                raise _invalid("Script failed validation", "script", _finding_detail(exc)) from None
            except TextPipelineError as exc:
                raise _invalid("Text pipeline error", "pipeline", _pipeline_detail(exc)) from None
            except package.PackageError as exc:
                raise _invalid("Invalid script package", "package", _package_detail(exc)) from None
            except ValueError as exc:
                text = str(exc)
                # Chỉ chọn nhãn cố định; không chép thông điệp có giá trị từ brief.
                if text.startswith("frame "):
                    detail = "frame is not in the allowed frame list"
                elif text.startswith("threshold "):
                    detail = "the Brand Guard threshold must be between 1 and 5"
                else:
                    detail = "invalid value in the text pipeline"
                raise _invalid("Invalid script data", "pipeline", detail) from None
            except LLMError:
                raise DraftError("Model error while creating the script", stage="model",
                                 detail="the model returned an error, ran out of budget or did not respond; see Ops logs") from None
            except OSError:
                raise DraftError("Data read/write error", stage="io",
                                 detail="check package store permissions and disk space") from None
            finally:
                try:
                    if reserved and active and self._requests_used(active, before) == 0:
                        try:
                            self._quota(-1, day)
                        except DraftError:
                            # Giữ lỗi gốc; lượt vẫn bị tính và báo cảnh báo riêng.
                            quota_warning = "could not refund the daily quota; check the quota DB"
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
                    "A script job is already running", stage="request",
                    detail="another job is running; wait for it to finish and call again",
                )
            try:
                if job_state != SCRIPT_REVIEW_STATE:
                    if job_state is None:
                        detail = (
                            "no Dispatcher job for this content in the status"
                            " snapshot; only a script awaiting approval in the"
                            " pipeline (script_review) can be revised; to change"
                            " an old draft, create a new card"
                        )
                    else:
                        detail = (
                            f"the job is in state '{job_state}'; only a script"
                            " awaiting approval in the pipeline (script_review)"
                            " can be revised; to change an old draft, create a"
                            " new card"
                        )
                    raise DraftError(
                        "Only a script awaiting approval can be revised",
                        stage="state", detail=detail,
                    )
                directory = self._directory(content_id)
                manifest = package.read_manifest(self._root(), content_id)
                if manifest.get("state") != "draft":
                    # Bản trạng thái có thể chậm vài giây so với lúc Giám đốc bấm ✅.
                    raise DraftError(
                        "The script is no longer awaiting approval", stage="state",
                        detail=(
                            f"the package is in state '{manifest.get('state')}';"
                            " will not revise an approved version"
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
                        "Script rewritten; Ops will send new approval buttons for"
                        " this version on the next Dispatcher tick (about one"
                        " minute)."
                    ),
                }
            except DraftError:
                raise
            except QuotaExhausted:
                raise DraftError("Model quota exhausted", stage="model_quota",
                                 detail="the free model reported an exhausted quota; wait for the quota to reset and try again") from None
            except ModelConfigError:
                raise DraftError("Invalid model configuration", stage="model_config",
                                 detail="check the model variables, keys and the writer/reviewer request limit") from None
            except BriefError as exc:
                raise _invalid("Invalid brief in the package", "brief", _brief_detail(exc)) from None
            except package.InvalidContentIdError:
                raise _invalid("Invalid brief in the package", "brief",
                               "content_id does not match the vn-NNNN format") from None
            except BrandGuardGateError as exc:
                raise _invalid("Brand Guard blocked the script", "brand_guard", _finding_detail(exc)) from None
            except ScriptValidationError as exc:
                raise _invalid("Script failed validation", "script", _finding_detail(exc)) from None
            except TextPipelineError as exc:
                raise _invalid("Text pipeline error", "pipeline", _pipeline_detail(exc)) from None
            except ApprovedMeanwhileError:
                raise DraftError(
                    "The script was approved while it was being rewritten",
                    stage="state",
                    detail=(
                        "the Director approved the existing version while the"
                        " model was writing; keeping the approved version and not"
                        " writing a new one"
                    ),
                ) from None
            except package.PackageError as exc:
                raise _invalid("Invalid script package", "package", _package_detail(exc)) from None
            except ValueError as exc:
                text = str(exc)
                if text.startswith("frame "):
                    detail = "frame is not in the allowed frame list"
                elif text.startswith("threshold "):
                    detail = "the Brand Guard threshold must be between 1 and 5"
                else:
                    detail = "invalid value in the text pipeline"
                raise _invalid("Invalid script data", "pipeline", detail) from None
            except LLMError:
                raise DraftError("Model error while rewriting the script", stage="model",
                                 detail="the model returned an error, ran out of budget or did not respond; see Ops logs") from None
            except OSError:
                raise DraftError("Data read/write error", stage="io",
                                 detail="check package store permissions and disk space") from None
            finally:
                try:
                    if active and self._requests_used(active, before) == 0:
                        if reserved:
                            try:
                                self._quota(-1, day)
                            except DraftError:
                                quota_warning = (
                                    "could not refund the daily quota; check the quota DB"
                                )
                            else:
                                released = True
                        if revision_reserved:
                            try:
                                self._revision_quota(-1, content_id, day)
                            except DraftError:
                                quota_warning = quota_warning or (
                                    "could not refund the revision quota; check the quota DB"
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
                "Resend approval channel is not enabled", stage="config",
                detail="APPROVAL_RESEND_DIR is missing on ops-mcp",
            )
        try:
            content_id = package.validate_content_id(content_id)
        except package.PackageError:
            raise DraftError(
                "Invalid content ID", stage="content_id",
                detail="content_id must match <channel>-<number>, for example vn-0201",
            ) from None
        try:
            reply = approval_resend.submit(root, content_id)
        except package.InvalidContentIdError:
            raise DraftError(
                "Invalid content ID", stage="content_id",
                detail="content_id must match <channel>-<number>, for example vn-0201",
            ) from None
        except approval_resend.ResendChannelError as exc:
            raise DraftError(str(exc), stage="resend") from None
        except OSError:
            raise DraftError(
                "Could not write the resend request", stage="resend",
                detail="check the approval-requests volume of ops-mcp",
            ) from None
        if reply.pending:
            return {
                "content_id": content_id,
                "status": "resend_processing",
                "message": "Ops is processing the resend request; new ✅/❌ buttons"
                " should appear in about a minute if Ops received it, so check"
                " again in a few seconds.",
            }
        if not reply.ok:
            raise DraftError(
                reply.error or "Could not resend the approval request",
                stage="resend",
            )
        return {
            "content_id": content_id,
            "status": "resend_requested",
            "message": "Resend request sent; the new ✅/❌ buttons should appear"
            " in about a minute at the end of the #duyệt topic and be pinned"
            " when Ops posts them.",
        }

    def get_bot_info(self):
        """Kiểm tra bot và quyền của bot trong chat duyệt; không gửi tin, không gọi model."""
        sender = self._sender()
        try:
            me = sender.get_me()
        except (TransientError, PermanentError):
            raise DraftError("Telegram error while reading bot info") from None
        bot_id = me.get("id")
        if isinstance(bot_id, bool) or not isinstance(bot_id, int):
            raise DraftError("Telegram returned invalid bot info")
        try:
            status = sender.member_status(bot_id)
        except (TransientError, PermanentError):
            # Mô tả lỗi của Telegram có thể nhắc tới chat; chỉ báo trạng thái chung.
            status = "unreachable"
        return {"username": me.get("username"),
                "can_join_groups": me.get("can_join_groups"),
                "can_read_all_group_messages": me.get("can_read_all_group_messages"),
                "review_chat_status": status,
                "review_thread_configured": bool(self._target()[1])}
