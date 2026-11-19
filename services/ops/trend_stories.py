"""Tìm chuyện đang lên cho Hermes, độc lập MCP.

Chạy đúng dây chuyền của lệnh ``python3 -m content stories``: ``source_stories`` với
client và ``TrendConfig`` dựng từ **tên** biến môi trường, không thêm nguồn hay cấu hình
model mới. Kết quả thành công được cache trên đĩa và mỗi lượt chạy thật bị giới hạn theo
ngày. Mọi lỗi đi qua ``TrendStoriesError`` với ``stage``/``detail`` an toàn; không ném
thông điệp gốc của model/mạng và không bao giờ trả giá trị key.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from content.http import default_transport, gdelt_throttled, wikimedia_throttled
from content.llm import LLMError, ModelConfigError, QuotaExhausted
from content.pipeline import DEFAULT_CANDIDATES, source_stories
from content.scoring import client_from_env
from content.trends import TrendConfig, TrendConfigError

DEFAULT_TOP = 5
MAX_TOP = 10
DEFAULT_CACHE_MINUTES = 120
MAX_CACHE_MINUTES = 1440
DEFAULT_DAILY_LIMIT = 6
MAX_DAILY_LIMIT = 50
DEFAULT_RUN_TIMEOUT_SECONDS = 600
MAX_RUN_TIMEOUT_SECONDS = 899

CACHE_FILE_ENV = "TREND_STORIES_CACHE_FILE"
STATE_DB_ENV = "TREND_STORIES_STATE_DB"
CACHE_MINUTES_ENV = "TREND_STORIES_CACHE_MINUTES"
DAILY_LIMIT_ENV = "TREND_STORIES_DAILY_LIMIT"
RUN_TIMEOUT_ENV = "TREND_STORIES_RUN_TIMEOUT_SECONDS"


class TrendStoriesError(Exception):
    """Lỗi an toàn để chuyển tới người dùng, kèm giai đoạn và chi tiết đã lọc."""

    def __init__(self, message, *, stage=None, detail=None):
        super().__init__(message)
        self.stage = stage
        self.detail = detail


def _story_payload(story, rank):
    return {
        "rank": rank,
        "title": story.candidate.title,
        "score": story.score,
        "why": story.reason,
        "url": story.candidate.url,
        "publisher": story.candidate.publisher,
        "trend_score": round(float(story.trend_score), 3),
        "trend_sources": list(story.trend_sources),
        "facts": [
            {"text": fact.text, "sources": list(fact.sources)} for fact in story.facts
        ],
    }


class TrendStories:
    def __init__(self, environ, *, transport=None, client=None, clock=None, pipeline=None):
        self.settings = dict(environ)
        self.transport = transport
        self.client = client
        self.clock = clock or time.time
        self.pipeline = pipeline
        self.lock = threading.Lock()

    # ---------------------------------------------------------------- cấu hình

    def _cache_minutes(self):
        raw = str(self.settings.get(CACHE_MINUTES_ENV) or DEFAULT_CACHE_MINUTES).strip()
        try:
            minutes = int(raw)
        except ValueError:
            raise TrendStoriesError(
                "Cấu hình cache không hợp lệ", stage="config",
                detail=f"{CACHE_MINUTES_ENV} phải là số nguyên 0–{MAX_CACHE_MINUTES}",
            ) from None
        if not 0 <= minutes <= MAX_CACHE_MINUTES:
            raise TrendStoriesError(
                "Cấu hình cache không hợp lệ", stage="config",
                detail=f"{CACHE_MINUTES_ENV} phải trong khoảng 0–{MAX_CACHE_MINUTES}",
            )
        return minutes

    @staticmethod
    def _top(value):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TrendStoriesError(
                "top không hợp lệ", stage="request",
                detail=f"top phải là số nguyên từ 1 đến {MAX_TOP}",
            )
        return max(1, min(MAX_TOP, value))

    def _run_timeout(self):
        raw = str(
            self.settings.get(RUN_TIMEOUT_ENV) or DEFAULT_RUN_TIMEOUT_SECONDS
        ).strip()
        try:
            seconds = float(raw)
        except ValueError:
            raise TrendStoriesError(
                "Cấu hình thời gian chạy không hợp lệ", stage="config",
                detail=(
                    f"{RUN_TIMEOUT_ENV} phải là số giây trong khoảng"
                    f" 1–{MAX_RUN_TIMEOUT_SECONDS}"
                ),
            ) from None
        if not math.isfinite(seconds) or not 1 <= seconds <= MAX_RUN_TIMEOUT_SECONDS:
            raise TrendStoriesError(
                "Cấu hình thời gian chạy không hợp lệ", stage="config",
                detail=(
                    f"{RUN_TIMEOUT_ENV} phải trong khoảng"
                    f" 1–{MAX_RUN_TIMEOUT_SECONDS} giây (dưới hạn MCP 900 giây)"
                ),
            )
        return seconds

    @staticmethod
    def _timeout_error(seconds):
        return TrendStoriesError(
            "Lượt tìm chuyện quá thời gian cho phép", stage="timeout",
            detail=f"quá {seconds:g} giây; chưa ghi cache, thử lại sau",
        )

    def _cache_path(self):
        return Path(
            self.settings.get(CACHE_FILE_ENV) or "/data/trend-stories-cache.json"
        )

    def _state_db(self):
        return Path(self.settings.get(STATE_DB_ENV) or "/data/trend-stories.db")

    # ------------------------------------------------------------ cache trên đĩa

    def _read_cache(self):
        try:
            payload = json.loads(self._cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        if (
            not isinstance(payload, dict)
            or isinstance(payload.get("saved_at"), bool)
            or not isinstance(payload.get("saved_at"), (int, float))
            or not isinstance(payload.get("stories"), list)
        ):
            return None
        return payload

    def _write_cache(self, payload):
        path = self._cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, path)

    def _from_cache(self, cache, top, age):
        stories = [item for item in cache.get("stories", []) if isinstance(item, dict)]
        return {
            "generated_at": cache.get("generated_at"),
            "cached": True,
            "cache_age_seconds": int(age),
            "top": top,
            "candidates_seen": cache.get("candidates_seen"),
            "stories": stories[:top],
            "warnings": list(cache.get("warnings") or ()),
        }

    # ---------------------------------------------------------- hạn mức theo ngày

    def _quota(self, delta, day=None):
        """Đếm lượt chạy thật trong ngày.

        Chỉ trả ``stage=quota`` khi đã chạm trần; lỗi cấu hình là ``config`` và lỗi
        đọc/ghi SQLite là ``storage`` để Hermes không báo nhầm "hết lượt hôm nay".
        """
        raw = str(self.settings.get(DAILY_LIMIT_ENV) or DEFAULT_DAILY_LIMIT).strip()
        try:
            limit = int(raw)
        except ValueError:
            raise TrendStoriesError(
                "Cấu hình hạn mức không hợp lệ", stage="config",
                detail=f"{DAILY_LIMIT_ENV} phải là số nguyên 1–{MAX_DAILY_LIMIT}",
            ) from None
        if not 1 <= limit <= MAX_DAILY_LIMIT:
            raise TrendStoriesError(
                "Cấu hình hạn mức không hợp lệ", stage="config",
                detail=f"{DAILY_LIMIT_ENV} phải trong khoảng 1–{MAX_DAILY_LIMIT}",
            )
        try:
            zone = ZoneInfo(self.settings.get("REPORT_TIMEZONE") or "Asia/Saigon")
            day = day or datetime.fromtimestamp(
                float(self.clock()), zone
            ).date().isoformat()
        except Exception:
            raise TrendStoriesError(
                "Cấu hình múi giờ hạn mức không hợp lệ", stage="config",
                detail="kiểm tra REPORT_TIMEZONE",
            ) from None
        try:
            db = self._state_db()
            db.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(db, timeout=10) as con:
                con.execute(
                    "CREATE TABLE IF NOT EXISTS daily_trend_stories ("
                    "day TEXT PRIMARY KEY, count INTEGER NOT NULL)"
                )
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(
                    "SELECT count FROM daily_trend_stories WHERE day = ?", (day,)
                ).fetchone()
                count = row[0] if row else 0
                if delta > 0 and count >= limit:
                    raise TrendStoriesError(
                        "Đã hết lượt tìm chuyện hôm nay", stage="quota",
                        detail=f"tối đa {limit} lượt mỗi ngày; thử lại sau 00:00",
                    )
                count = max(0, count + delta)
                con.execute(
                    "INSERT INTO daily_trend_stories (day, count) VALUES (?, ?)"
                    " ON CONFLICT(day) DO UPDATE SET count=excluded.count",
                    (day, count),
                )
            return limit - count, day
        except TrendStoriesError:
            raise
        except Exception:
            raise TrendStoriesError(
                "Không đọc hoặc ghi được hạn mức", stage="storage",
                detail="kiểm tra quyền ghi và dung lượng đĩa của DB hạn mức",
            ) from None

    def _refund(self, day):
        try:
            self._quota(-1, day)
        except TrendStoriesError:
            pass

    # --------------------------------------------------------------- dây chuyền

    def _default_pipeline(self, top, client, transport):
        env = self.settings
        try:
            feed_budget = float(env.get("STORY_FEED_BUDGET_SECONDS", "90"))
            if not math.isfinite(feed_budget) or feed_budget <= 0:
                raise ValueError()
        except (TypeError, ValueError):
            raise TrendStoriesError(
                "Cấu hình nguồn chuyện không hợp lệ", stage="config",
                detail="STORY_FEED_BUDGET_SECONDS phải là số hữu hạn > 0",
            ) from None
        try:
            trend_config = TrendConfig.from_env(env)
        except TrendConfigError:
            raise TrendStoriesError(
                "Cấu hình nguồn xu hướng không hợp lệ", stage="config",
                detail="kiểm tra các biến STORY_TREND_*",
            ) from None
        configured = str(env.get("STORY_RSS_FEEDS") or "").strip()
        feeds = (
            [item.strip() for item in configured.split(",") if item.strip()]
            if configured else None
        )
        return source_stories(
            transport,
            client,
            limit=DEFAULT_CANDIDATES,
            top=top,
            rss_feeds=feeds,
            include_wikipedia=True,
            language="en",
            trend_config=trend_config,
            environ=env,
            gdelt_enabled=str(env.get("STORY_GDELT_ENABLED") or "1").strip() != "0",
            feed_budget_seconds=feed_budget,
        )

    def _pipeline_with_deadline(self, pipeline, top, client, transport, started, timeout):
        """Chạy pipeline trong luồng nền và trả lỗi ``timeout`` đúng hạn.

        Luồng nền là daemon, không ghi cache hay hạn mức; quá hạn thì bị bỏ lại (mỗi
        request mạng vẫn có timeout riêng) để lượt gọi MCP không treo quá ``timeout``.
        """
        outcome = {}

        def target():
            try:
                outcome["run"] = pipeline(top, client, transport)
            except Exception as exc:
                outcome["error"] = exc

        worker = threading.Thread(target=target, name="trend-stories-run", daemon=True)
        worker.start()
        while worker.is_alive():
            worker.join(0.05)
            if float(self.clock()) - started >= timeout:
                raise self._timeout_error(timeout)
        if float(self.clock()) - started >= timeout:
            raise self._timeout_error(timeout)
        if "error" in outcome:
            raise outcome["error"]
        return outcome["run"]

    @staticmethod
    def _translate(error):
        if isinstance(error, TrendStoriesError):
            return error
        if isinstance(error, QuotaExhausted):
            return TrendStoriesError(
                "Đã hết hạn mức model", stage="model_quota",
                detail="model miễn phí báo hết hạn mức; chờ hạn mức reset rồi thử lại",
            )
        if isinstance(error, ModelConfigError):
            return TrendStoriesError(
                "Cấu hình model không hợp lệ", stage="model_config",
                detail="kiểm tra biến provider, key và model chấm ứng viên",
            )
        if isinstance(error, TrendConfigError):
            return TrendStoriesError(
                "Cấu hình nguồn xu hướng không hợp lệ", stage="config",
                detail="kiểm tra các biến STORY_TREND_*",
            )
        if isinstance(error, LLMError):
            return TrendStoriesError(
                "Lỗi model khi tìm chuyện", stage="model",
                detail="model trả lỗi, hết ngân sách hoặc không phản hồi; xem log Ops",
            )
        if isinstance(error, OSError):
            return TrendStoriesError(
                "Lỗi đọc hoặc ghi dữ liệu", stage="io",
                detail="kiểm tra mạng, quyền ghi cache và dung lượng đĩa",
            )
        if isinstance(error, ValueError):
            return TrendStoriesError(
                "Dữ liệu nguồn chuyện không hợp lệ", stage="pipeline",
                detail="kiểm tra cấu hình nguồn và tham số lượt chạy",
            )
        return TrendStoriesError(
            "Dây chuyền tìm chuyện lỗi", stage="pipeline",
            detail="xem log Ops để biết bước hỏng",
        )

    # ------------------------------------------------------------------ công khai

    def find_trending_stories(self, top=DEFAULT_TOP):
        """Trả top chuyện đã kiểm chứng; cache trong TTL, giới hạn lượt thật mỗi ngày."""
        top = self._top(top)
        minutes = self._cache_minutes()
        now = float(self.clock())
        cache = self._read_cache()
        if cache is not None and minutes > 0:
            age = max(0.0, now - float(cache["saved_at"]))
            if age < minutes * 60:
                return self._from_cache(cache, top, age)
        if not self.lock.acquire(blocking=False):
            raise TrendStoriesError(
                "Đang có một lượt tìm chuyện (busy)", stage="busy",
                detail="lượt khác đang chạy; thử lại sau khi lượt đó xong",
            )
        try:
            now = float(self.clock())
            cache = self._read_cache()
            if cache is not None and minutes > 0:
                age = max(0.0, now - float(cache["saved_at"]))
                if age < minutes * 60:
                    return self._from_cache(cache, top, age)

            run_timeout = self._run_timeout()
            remaining, day = self._quota(1)
            transport = self.transport or gdelt_throttled(
                wikimedia_throttled(default_transport())
            )
            started = float(self.clock())
            try:
                client = self.client or client_from_env(transport, environ=self.settings)
            except Exception as exc:
                self._refund(day)
                raise self._translate(exc) from None
            before = int(getattr(client, "requests_used", 0))
            pipeline = self.pipeline or self._default_pipeline
            try:
                run = self._pipeline_with_deadline(
                    pipeline, top, client, transport, started, run_timeout
                )
            except TrendStoriesError as exc:
                # Timeout giữ lượt hạn mức (đã thực sự chạy) nhưng không ghi cache;
                # lỗi cấu hình trước lời gọi model vẫn được hoàn lượt.
                if exc.stage != "timeout" and int(
                    getattr(client, "requests_used", before)
                ) <= before:
                    self._refund(day)
                raise
            except Exception as exc:
                if int(getattr(client, "requests_used", before)) <= before:
                    self._refund(day)
                raise self._translate(exc) from None

            generated_at = datetime.fromtimestamp(
                float(self.clock()), timezone.utc
            ).isoformat(timespec="seconds")
            result = {
                "generated_at": generated_at,
                "cached": False,
                "cache_age_seconds": 0,
                "top": top,
                "candidates_seen": run.candidates_seen,
                "stories": [
                    _story_payload(story, rank)
                    for rank, story in enumerate(run.stories[:top], start=1)
                ],
                "warnings": list(run.warnings),
                "remaining_today": remaining,
            }
            try:
                if run.stories:
                    self._write_cache({
                        "saved_at": float(self.clock()),
                        "generated_at": generated_at,
                        "candidates_seen": run.candidates_seen,
                        "stories": [
                            _story_payload(story, rank)
                            for rank, story in enumerate(run.stories, start=1)
                        ],
                        "warnings": list(run.warnings),
                    })
            except OSError:
                result["warnings"].append(
                    "không ghi được cache chuyện; lượt sau sẽ chạy lại"
                )
            return result
        finally:
            self.lock.release()
