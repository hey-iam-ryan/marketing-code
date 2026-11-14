"""Nghiệp vụ tạo và gửi kịch bản nháp, độc lập MCP."""
import json
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import package
from content.brief import BriefError, load_brief
from content.http import default_transport
from content.llm import LLMError, ModelConfigError, QuotaExhausted, build_text_clients
from content.run_text import run_text
from content.text_pipeline import ScriptValidationError, TextPipelineError
from ops_queue import PermanentError, TransientError
from script_review import ScriptReviewFormatError, send_script_review
from telegram_channel import TelegramSender


class DraftError(Exception):
    """Lỗi an toàn để chuyển tới người dùng."""


class ScriptDrafts:
    def __init__(self, environ, *, llm_transport=None, telegram_transport=None, clients=None, clock=None):
        self.settings = dict(environ)
        self.llm_transport = llm_transport
        self.telegram_transport = telegram_transport
        self.clients = clients
        self.clock = clock or (lambda tz: datetime.now(tz))
        self.lock = threading.Lock()

    def _root(self):
        return Path(self.settings.get("PACKAGES_ROOT") or "/packages")

    def _brief(self, brief_id):
        if not isinstance(brief_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", brief_id) or ".." in brief_id:
            raise DraftError("Mã brief không hợp lệ")
        root = Path(self.settings.get("BRIEFS_DIR") or "/briefs").resolve()
        for ext in (".yaml", ".yml"):
            path = root / (brief_id + ext)
            if path.exists():
                resolved = path.resolve()
                if root not in resolved.parents or not resolved.is_file():
                    raise DraftError("Đường dẫn brief không hợp lệ")
                return resolved
        raise DraftError("Không tìm thấy brief")

    def _directory(self, content_id):
        try:
            package.validate_content_id(content_id)
            root = self._root().resolve()
            directory = root / content_id
            if content_id not in package.list_packages(root) or root not in directory.resolve().parents:
                raise DraftError("Không tìm thấy gói kịch bản")
            for name in ("script.yaml", "report.json"):
                path = directory / name
                if not path.is_file() or directory.resolve() not in path.resolve().parents:
                    raise DraftError("Gói kịch bản không hợp lệ")
            return directory
        except (package.PackageError, TypeError):
            raise DraftError("Mã gói không hợp lệ") from None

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
            raise DraftError("Thiếu cấu hình đích gửi hoặc token Telegram")
        try:
            return TelegramSender(token, chat, message_thread_id=int(thread) if thread else None,
                                  transport=self.telegram_transport)
        except ValueError:
            raise DraftError("Cấu hình đích gửi Telegram không hợp lệ") from None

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
                    raise DraftError("Đã hết lượt gửi lại kịch bản hôm nay" if sending else "Đã hết lượt tạo kịch bản hôm nay")
                count = max(0, count + delta)
                con.execute(f"INSERT INTO {table} VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET count=excluded.count", (day, count))
            return limit - count, day
        except DraftError:
            raise
        except Exception:
            raise DraftError("Cấu hình hoặc lưu trữ hạn mức không hợp lệ") from None

    def list_briefs(self):
        root = Path(self.settings.get("BRIEFS_DIR") or "/briefs")
        items, skipped = [], 0
        for path in sorted((*root.glob("*.yaml"), *root.glob("*.yml"))):
            try:
                safe = self._brief(path.stem)
                if safe != path.resolve():
                    raise DraftError("Brief trùng mã")
                brief = load_brief(safe)
                items.append({"brief_id": path.stem, "content_id": brief.content_id,
                              "title": brief.title, "frame": brief.frame})
            except (BriefError, package.PackageError, DraftError, ValueError):
                skipped += 1
        return {"briefs": items, "skipped": skipped}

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
            raise DraftError(str(exc)) from None
        except Exception:
            raise DraftError("Kịch bản hoặc báo cáo không hợp lệ") from None

    def create_script_draft(self, brief_id):
        sender = self._sender()
        if not self.lock.acquire(blocking=False):
            raise DraftError("Đang có một job tạo kịch bản")
        active = None
        reserved = False
        day = None
        before = 0
        try:
            path = self._brief(brief_id)
            brief = load_brief(path)
            active = self.clients or build_text_clients(self.llm_transport or default_transport(), environ=self.settings)
            before = sum(getattr(c, "requests_used", 0) for c in active.values())
            remaining, day = self._quota(1)
            reserved = True
            result = run_text(card_path=path, out_root=self._root(),
                              repo_root=Path(self.settings.get("OPS_REPO_ROOT") or "/app"),
                              environ=self.settings, transport=self.llm_transport, clients=active)
            sent = self._send(self._directory(brief.content_id), sender)
            return {"content_id": result.content_id, "status": result.status,
                    "score": result.brand_guard.get("score"), "passed": result.passed,
                    "requests": result.requests, "messages_sent": sent, "remaining_today": remaining}
        except QuotaExhausted:
            raise DraftError("Đã hết hạn mức model") from None
        except ModelConfigError:
            raise DraftError("Cấu hình model không hợp lệ") from None
        except (BriefError, package.PackageError, ScriptValidationError, TextPipelineError, ValueError):
            raise DraftError("Brief hoặc kịch bản không hợp lệ") from None
        except LLMError:
            raise DraftError("Lỗi model khi tạo kịch bản") from None
        except OSError:
            raise DraftError("Lỗi đọc hoặc ghi dữ liệu") from None
        finally:
            try:
                if reserved and active and sum(getattr(c, "requests_used", 0) for c in active.values()) == before:
                    self._quota(-1, day)
            finally:
                self.lock.release()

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
