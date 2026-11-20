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
import urllib.parse
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

from content.domains import distinct_hosts, source_host
from content.http import default_transport, gdelt_throttled, wikimedia_throttled
from content.llm import LLMError, ModelConfigError, QuotaExhausted
from content.pipeline import DEFAULT_CANDIDATES, source_stories
from content.scoring import client_from_env
from content.sources import DEFAULT_RSS_CATALOG
from content.trends import TrendConfig, TrendConfigError

DEFAULT_TOP = 5
MAX_TOP = 10
DEFAULT_CACHE_MINUTES = 120
MAX_CACHE_MINUTES = 1440
DEFAULT_DAILY_LIMIT = 6
MAX_DAILY_LIMIT = 50
DEFAULT_RUN_TIMEOUT_SECONDS = 600
MAX_RUN_TIMEOUT_SECONDS = 899

DEFAULT_FOCUS = "mixed"
FOCUSES = ("hot", "mixed")
HOT_FEED_GROUPS = ("world", "vietnam")
DEFAULT_HOT_TREND_WEIGHT = 0.6
# Dấu hiệu khoa học/công nghệ trong đường dẫn feed và bài viết; focus hot bỏ các mục này.
SCIENCE_TECH_MARKERS = ("science", "khoa-hoc", "cong-nghe", "technology")
# Feed không có dấu hiệu trong URL nhưng là mục Khoa học của NPR (1007).
_SCIENCE_FEED_URL_MARKERS = ("feeds.npr.org/1007/",)

CACHE_FILE_ENV = "TREND_STORIES_CACHE_FILE"
STATE_DB_ENV = "TREND_STORIES_STATE_DB"
CACHE_MINUTES_ENV = "TREND_STORIES_CACHE_MINUTES"
DAILY_LIMIT_ENV = "TREND_STORIES_DAILY_LIMIT"
RUN_TIMEOUT_ENV = "TREND_STORIES_RUN_TIMEOUT_SECONDS"
HOT_TREND_WEIGHT_ENV = "TREND_STORIES_HOT_TREND_WEIGHT"

# Feed BBC nằm ở bbci.co.uk còn bài viết ở bbc.co.uk/bbc.com; các host còn lại của
# danh mục trùng tên miền đăng ký với bài viết nên chỉ cần bảng dẫn xuất từ catalog.
_HOST_GROUP_ALIASES = {"bbc.co.uk": {"world"}, "bbc.com": {"world"}}


def _catalog_host_groups():
    groups = {}
    for group, feed in DEFAULT_RSS_CATALOG:
        host = source_host(feed)
        if host:
            groups.setdefault(host, set()).add(group)
    for host, host_groups in _HOST_GROUP_ALIASES.items():
        groups.setdefault(host, set()).update(host_groups)
    return groups


_HOST_GROUPS = _catalog_host_groups()


def _source_group(url):
    """Nhóm nguồn của một URL bài viết theo catalog mặc định.

    Host nằm trong nhiều nhóm (ví dụ theguardian.com ở world và science) không cho biết
    feed nào đã sinh ứng viên, nên trả ``mixed-host`` thay vì đoán.
    """
    host = source_host("" if url is None else str(url))
    if not host:
        return "other"
    if host == "wikipedia.org":
        return "wikipedia"
    groups = _HOST_GROUPS.get(host)
    if not groups:
        return "other"
    if len(groups) == 1:
        return next(iter(groups))
    return "mixed-host"


def _group_counts(stories):
    counts = {}
    for item in stories:
        group = _source_group(item.get("url"))
        counts[group] = counts.get(group, 0) + 1
    return dict(sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])))


def _is_science_or_tech(url):
    text = str(url or "").casefold()
    path = urllib.parse.urlsplit(text).path
    if any(marker in path for marker in SCIENCE_TECH_MARKERS):
        return True
    return any(marker in text for marker in _SCIENCE_FEED_URL_MARKERS)


def _is_wikipedia_url(url):
    return source_host("" if url is None else str(url)) == "wikipedia.org"


def _hot_excluded(url):
    return _is_wikipedia_url(url) or _is_science_or_tech(url)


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
        "story_score": story.story_score,
        "hook_detail": story.hook_detail,
        "why": story.reason,
        "url": story.candidate.url,
        "publisher": story.candidate.publisher,
        "trend_score": round(float(story.trend_score), 3),
        "trend_sources": list(story.trend_sources),
        "facts": [
            {"text": fact.text, "sources": list(fact.sources)} for fact in story.facts
        ],
    }


def _cached_story(item):
    """Chuẩn hóa story trong cache cũ: luôn có ``story_score`` và ``hook_detail`` có nguồn."""
    story = dict(item)
    story.setdefault("story_score", 0)
    hook = story.get("hook_detail")
    if isinstance(hook, str) and hook.strip():
        return story
    chosen = ""
    best = -1
    for fact in story.get("facts") or ():
        if not isinstance(fact, dict):
            continue
        text = fact.get("text")
        sources = fact.get("sources")
        if not isinstance(text, str) or not text.strip():
            continue
        if not isinstance(sources, (list, tuple)):
            continue
        urls = tuple(source for source in sources if isinstance(source, str))
        # Cache có thể hỏng: chỉ dựng lại hook từ fact đủ 2 tên miền độc lập như fact check.
        if len(distinct_hosts(urls)) < 2:
            continue
        if len(urls) > best:
            chosen, best = text, len(urls)
    story["hook_detail"] = chosen
    return story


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

    @staticmethod
    def _focus(value):
        text = value.strip().casefold() if isinstance(value, str) else ""
        if text not in FOCUSES:
            raise TrendStoriesError(
                "focus không hợp lệ", stage="request",
                detail=(
                    "focus phải là 'mixed' (mặc định, chuyện lạ có thật) hoặc 'hot' "
                    "(tin thời sự, chỉ khi Giám đốc hỏi)"
                ),
            )
        return text

    def _hot_trend_weight(self):
        raw = str(
            self.settings.get(HOT_TREND_WEIGHT_ENV) or DEFAULT_HOT_TREND_WEIGHT
        ).strip()
        try:
            weight = float(raw)
        except ValueError:
            raise TrendStoriesError(
                "Cấu hình trọng số tin nóng không hợp lệ", stage="config",
                detail=f"{HOT_TREND_WEIGHT_ENV} phải là số từ 0 đến 1",
            ) from None
        if not math.isfinite(weight):
            raise TrendStoriesError(
                "Cấu hình trọng số tin nóng không hợp lệ", stage="config",
                detail=f"{HOT_TREND_WEIGHT_ENV} phải là số từ 0 đến 1",
            )
        return max(0.0, min(1.0, weight))

    def _drop_off_topic_stories(self, stories):
        """Bỏ chuyện Wikipedia và khoa học/công nghệ khỏi kết quả focus hot."""
        kept = []
        wikipedia = off_topic = 0
        for story in stories:
            url = story.candidate.url
            if _is_wikipedia_url(url):
                wikipedia += 1
                continue
            if _is_science_or_tech(url):
                off_topic += 1
                continue
            kept.append(story)
        return tuple(kept), wikipedia, off_topic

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
        return payload if isinstance(payload, dict) else None

    def _cache_entry(self, cache, focus):
        """Lượt cache của đúng ``focus``; file cũ (một khối) chỉ dùng cho ``mixed``."""
        if cache is None:
            return None
        focuses = cache.get("focuses")
        if isinstance(focuses, dict):
            entry = focuses.get(focus)
        elif focus == "mixed":
            entry = cache
        else:
            return None
        if not isinstance(entry, dict):
            return None
        if (
            isinstance(entry.get("saved_at"), bool)
            or not isinstance(entry.get("saved_at"), (int, float))
            or not isinstance(entry.get("stories"), list)
        ):
            return None
        return entry

    def _write_cache(self, focus, entry):
        path = self._cache_path()
        existing = self._read_cache() or {}
        focuses = existing.get("focuses")
        focuses = dict(focuses) if isinstance(focuses, dict) else {}
        if "saved_at" in existing and "stories" in existing:
            focuses.setdefault("mixed", existing)
        focuses[focus] = entry
        payload = {"focuses": focuses}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, path)

    def _from_cache(self, entry, top, age, focus):
        stories = [
            _cached_story(item)
            for item in entry.get("stories", [])
            if isinstance(item, dict)
        ]
        if focus == "hot":
            # Cache hot cũ có thể chứa chuyện Wikipedia/khoa học; lọc lại khi trả.
            stories = [item for item in stories if not _hot_excluded(item.get("url"))]
        stories = stories[:top]
        return {
            "generated_at": entry.get("generated_at"),
            "cached": True,
            "cache_age_seconds": int(age),
            "top": top,
            "focus": focus,
            "source_groups": _group_counts(stories),
            "candidates_seen": entry.get("candidates_seen"),
            "stories": stories,
            "warnings": list(entry.get("warnings") or ()),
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

    def _default_pipeline(
        self, top, client, transport, *, focus=DEFAULT_FOCUS, hot_weight=None
    ):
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
        operator_feeds = (
            [item.strip() for item in configured.split(",") if item.strip()]
            if configured else None
        )
        if focus == "hot":
            weight = (
                self._hot_trend_weight() if hot_weight is None else hot_weight
            )
            # Tắt Wikipedia của nguồn trend và bỏ feed trend khoa học/công nghệ để
            # focus hot không lấy lại nội dung khoa học mà RSS đã loại.
            trend_config = replace(
                trend_config,
                weight=weight,
                wikipedia=False,
                news_feeds=tuple(
                    feed
                    for feed in trend_config.news_feeds
                    if not _is_science_or_tech(feed)
                ),
            )
            catalog_feeds = [
                url
                for group, url in DEFAULT_RSS_CATALOG
                if group in HOT_FEED_GROUPS and not _is_science_or_tech(url)
            ]
            feeds = [
                url
                for url in (operator_feeds or catalog_feeds)
                if not _is_science_or_tech(url)
            ]
        else:
            feeds = operator_feeds
        return source_stories(
            transport,
            client,
            limit=DEFAULT_CANDIDATES,
            top=top,
            rss_feeds=feeds,
            include_wikipedia=focus != "hot",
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

    def find_trending_stories(self, top=DEFAULT_TOP, focus=DEFAULT_FOCUS):
        """Trả top chuyện đã kiểm chứng; cache trong TTL, giới hạn lượt thật mỗi ngày.

        ``focus="mixed"`` là mặc định: mọi nhóm nguồn + Wikipedia, thiên chuyện lạ có
        thật theo điểm chất kể. ``focus="hot"`` chỉ dùng khi Giám đốc hỏi thời sự: chỉ đọc
        feed nhóm ``world``/``vietnam`` (bỏ mục khoa học/công nghệ), tắt nguồn Wikipedia
        của trend, bỏ chuyện Wikipedia/khoa học khỏi kết quả và nâng trọng số xu hướng.
        Cache tách theo focus, còn hạn mức ngày dùng chung một bộ đếm.
        """
        top = self._top(top)
        focus = self._focus(focus)
        minutes = self._cache_minutes()
        now = float(self.clock())
        entry = self._cache_entry(self._read_cache(), focus)
        if entry is not None and minutes > 0:
            age = max(0.0, now - float(entry["saved_at"]))
            if age < minutes * 60:
                return self._from_cache(entry, top, age, focus)
        if not self.lock.acquire(blocking=False):
            raise TrendStoriesError(
                "Đang có một lượt tìm chuyện (busy)", stage="busy",
                detail="lượt khác đang chạy; thử lại sau khi lượt đó xong",
            )
        try:
            now = float(self.clock())
            entry = self._cache_entry(self._read_cache(), focus)
            if entry is not None and minutes > 0:
                age = max(0.0, now - float(entry["saved_at"]))
                if age < minutes * 60:
                    return self._from_cache(entry, top, age, focus)

            run_timeout = self._run_timeout()
            hot_weight = None
            if focus == "hot":
                hot_weight = self._hot_trend_weight()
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
            pipeline = self.pipeline or partial(
                self._default_pipeline, focus=focus, hot_weight=hot_weight
            )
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

            stories = run.stories
            warnings = list(run.warnings)
            if focus == "hot":
                stories, wikipedia, off_topic = self._drop_off_topic_stories(stories)
                if wikipedia:
                    warnings.append(
                        f"bỏ {wikipedia} chuyện Wikipedia khỏi focus hot"
                    )
                if off_topic:
                    warnings.append(
                        f"bỏ {off_topic} chuyện khoa học/công nghệ khỏi focus hot"
                    )
            payloads = [
                _story_payload(story, rank)
                for rank, story in enumerate(stories, start=1)
            ]
            generated_at = datetime.fromtimestamp(
                float(self.clock()), timezone.utc
            ).isoformat(timespec="seconds")
            result = {
                "generated_at": generated_at,
                "cached": False,
                "cache_age_seconds": 0,
                "top": top,
                "focus": focus,
                "source_groups": _group_counts(payloads[:top]),
                "candidates_seen": run.candidates_seen,
                "stories": payloads[:top],
                "warnings": warnings,
                "remaining_today": remaining,
            }
            try:
                if payloads:
                    self._write_cache(focus, {
                        "saved_at": float(self.clock()),
                        "generated_at": generated_at,
                        "candidates_seen": run.candidates_seen,
                        "stories": payloads,
                        "warnings": warnings,
                    })
            except OSError:
                result["warnings"].append(
                    "không ghi được cache chuyện; lượt sau sẽ chạy lại"
                )
            return result
        finally:
            self.lock.release()
