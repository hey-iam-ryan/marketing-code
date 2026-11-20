"""Kiểm thử Dispatcher T033 với bản giả: không mạng, không model, không key.

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
"""
import contextlib
import hashlib
import json
import logging
import os
import pathlib
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import approval_resend  # noqa: E402
import package  # noqa: E402
from approvals import (  # noqa: E402
    ACTION_APPROVE,
    ACTION_REJECT,
    KIND_SCRIPT,
    ApprovalService,
    ApprovalSettings,
    ApprovalStore,
    DispatcherJobView,
    callback_data,
    dispatcher_job_reader,
)
from dispatcher import (  # noqa: E402
    ACTIVITY_FEED_VERSION,
    DIRECTOR_FILE_MAX_BYTES,
    DIRECTOR_ISSUE_LABELS,
    NEW,
    PACKAGE_REVIEW,
    PACKAGED,
    QUEUED,
    REJECTED,
    RENDERED,
    RENDERING,
    SCRIPT_REVIEW,
    STATES,
    TEXT_DONE,
    ContentCard,
    Dispatcher,
    DispatcherSettings,
    DispatcherStore,
    GitHubCardSource,
    GitHubCardUpdater,
    PackagePipelineStep,
    PackageResult,
    RenderStatus,
    StepError,
    TelegramApprovalChannel,
    TextResult,
    ThreadExecutor,
    VideoFactoryRenderStep,
    _script_digest,
    _voice_sentence_durations,
    build_activity_feed,
    build_status_snapshot,
    dispatcher_settings_from_env,
    parse_card_brief,
    write_activity_feed,
)
from ops_queue import OpsQueue, State  # noqa: E402
from planner.labels import CONTENT_LABEL, DEFAULT_CONTENT_REPO  # noqa: E402
from content.llm import ModelConfigError  # noqa: E402
from content.package_paths import composition_digest  # noqa: E402

CONTENT_ID = "vn-0001"
SCRIPT_DIGEST = "sha256:" + "a" * 64
OTHER_CONTENT_ID = "vn-0002"
CHAT_ID = "-1001234567890"
THREAD_ID = 42
OWNER = 111
STRANGER = 424242
TOKEN = "123456:fake-token-for-test"
NOW = 1_800_000_000.0
INTERVAL = 60


def brief_yaml(content_id=CONTENT_ID):
    return f"""content_id: {content_id}
title: "Vì sao giải Nobel của Einstein không phải cho thuyết tương đối"
description: >-
  Một chuyện ai cũng biết nhưng giải thưởng lớn nhất lại dành cho công trình ít được
  nhắc tới.
suggested_frame: su-that-dang-sau
targets: [telegram-main]
claims:
  - text: "Albert Einstein sinh năm 1879."
    sources:
      - "https://en.wikipedia.org/wiki/Albert_Einstein"
      - "https://www.britannica.com/biography/Albert-Einstein"
"""


def card(number=7, content_id=CONTENT_ID):
    body = "## Đầu vào\n\n```yaml\n" + brief_yaml(content_id) + "\n```\n"
    return ContentCard(
        number=number,
        title="Viết kịch bản VN",
        body=body,
        labels=("tt:ready", "nv:copywriter-vn", "kenh:vn", CONTENT_LABEL),
    )


class FakeCardSource:
    def __init__(self, cards=None):
        self.cards = list(cards or [card()])
        self.ready_calls = 0
        self.get_calls = []

    def ready_cards(self):
        self.ready_calls += 1
        return list(self.cards)

    def get_card(self, number):
        self.get_calls.append(number)
        for item in self.cards:
            if item.number == number:
                return item
        return None


class FakeCardUpdater:
    def __init__(self):
        self.updates = []

    def update(self, card, *, status, comment=None):
        self.updates.append(
            {"number": card.number, "status": status, "comment": comment}
        )

    def statuses(self):
        return [item["status"] for item in self.updates]

    def comments(self):
        return [item["comment"] for item in self.updates if item["comment"]]


class FakeTextStep:
    def __init__(self, *, fail_times=0, script_hash=None, error=None):
        self.calls = 0
        self.fail_times = fail_times
        self.script_hash = script_hash or "sha256:" + "a" * 64
        self.error = error
        self.briefs = []
        self.revision_hints = []

    def run(self, card, brief, now, *, revision_hint=None):
        self.calls += 1
        self.briefs.append(brief)
        self.revision_hints.append(revision_hint)
        if self.fail_times:
            self.fail_times -= 1
            raise self.error or RuntimeError("model tạm lỗi")
        return TextResult(
            script_hash=self.script_hash,
            summary="Duyệt kịch bản vn-0001\n\nBrand Guard: 4/5 (ngưỡng 4) — đạt",
        )


class FakeRenderStep:
    def __init__(self):
        self.approve_calls = 0
        self.start_calls = 0
        self.status_calls = 0
        self.resets = 0
        self.start_hashes = []
        self.state = "pending"
        self.start_error = None

    def approve_script(self, content_id):
        self.approve_calls += 1

    def start(self, content_id, script_hash, now):
        self.start_calls += 1
        self.start_hashes.append(script_hash)
        if self.start_error is not None:
            raise self.start_error
        return f"token-{self.start_calls}"

    def reset(self, content_id):
        self.resets += 1

    def status(self, content_id, token):
        self.status_calls += 1
        return RenderStatus(self.state)


class ScriptChangedRenderStep(FakeRenderStep):
    """Kịch bản đổi trong lúc chờ giọng; bước dựng báo đường reset."""

    def status(self, content_id, token):
        self.status_calls += 1
        return RenderStatus(
            "failed",
            "kịch bản đã đổi trong lúc chờ giọng",
            reason="script_changed",
        )


class TooLongRenderStep(FakeRenderStep):
    """Worker báo giọng thật vượt giới hạn định dạng; không được dựng lại tự động."""

    def __init__(self, *, total_s=72.5, limit_s=60.0):
        super().__init__()
        self.total_s = total_s
        self.limit_s = limit_s

    def status(self, content_id, token):
        self.status_calls += 1
        return RenderStatus(
            "failed",
            f"giọng: too_long: giọng dài {self.total_s:g} giây,"
            f" định dạng short tối đa {self.limit_s:g} giây",
            reason="too_long",
            total_s=self.total_s,
            limit_s=self.limit_s,
        )


class FakePackageStep:
    def __init__(self, package_hash=None):
        self.calls = 0
        self.package_hash = package_hash or "sha256:" + "b" * 64
        self.fail_times = 0

    def run(self, content_id, now):
        self.calls += 1
        if self.fail_times:
            self.fail_times -= 1
            raise StepError("QA trượt")
        return PackageResult(package_hash=self.package_hash)


class RewritingPackageStep(FakePackageStep):
    """Mô phỏng ``PackagePipelineStep`` thật: thêm file kết quả và viết lại manifest."""

    def __init__(self, root, *, content_id=CONTENT_ID):
        super().__init__()
        self.root = pathlib.Path(root)
        self.content_id = content_id

    def run(self, content_id, now):
        self.calls += 1
        if self.fail_times:
            self.fail_times -= 1
            raise StepError("QA trượt")
        manifest = package.read_manifest(self.root, self.content_id)
        files = dict(manifest["files"])
        video = b"video-gia-" * 64
        (self.root / self.content_id / "video.mp4").write_bytes(video)
        files["video.mp4"] = "sha256:" + hashlib.sha256(video).hexdigest()
        manifest["files"] = files
        manifest["state"] = "packaged"
        package.write_manifest(self.root, self.content_id, manifest)
        # Như bước thật: đọc ``package_hash`` từ manifest vừa ghi, không tính lại file.
        self.package_hash = package.read_manifest(
            self.root, self.content_id
        )["package_hash"]
        return PackageResult(package_hash=self.package_hash)


class FakeApprovals:
    """Bản giả tối thiểu; quyết định đọc theo mã ngắn + hash như bản thật."""

    def __init__(self):
        self.requests = {}
        self._counts = {"script": 0, "package": 0}
        self.script_posts = 0
        self.package_posts = 0
        self.publish_jobs = 0

    @staticmethod
    def _default_hash(kind):
        return "sha256:" + ("a" if kind == "script" else "b") * 64

    def _new_short_id(self, kind):
        self._counts[kind] += 1
        return f"{kind}-{self._counts[kind]}"

    def _post(self, kind, content_id, pinned_hash):
        for short_id, request in self.requests.items():
            if (
                request["kind"] == kind
                and request["content_id"] == content_id
                and request["state"] == "pending"
                and request["hash"] == pinned_hash
            ):
                return short_id
        short_id = self._new_short_id(kind)
        self.requests[short_id] = {
            "kind": kind,
            "content_id": content_id,
            "state": "pending",
            "hash": pinned_hash,
        }
        if kind == "script":
            self.script_posts += 1
        else:
            self.package_posts += 1
        return short_id

    def post_script(self, content_id, summary, script_hash, now):
        del summary, now
        return self._post("script", content_id, script_hash)

    def post_package(self, content_id, package_hash, now):
        del now
        return self._post("package", content_id, package_hash)

    def _status(self, kind, short_id, expected_hash):
        request = self.requests.get(short_id)
        if request is None or request["kind"] != kind:
            return None
        if request["hash"] != expected_hash:
            return None
        return request["state"]

    def script_status(self, short_id, expected_hash):
        return self._status("script", short_id, expected_hash)

    def package_status(self, short_id, expected_hash):
        return self._status("package", short_id, expected_hash)

    def expire(self, short_id):
        request = self.requests.get(short_id)
        if request is not None and request["state"] == "pending":
            request["state"] = "expired"

    def latest(self, kind, content_id):
        matches = [
            request
            for request in self.requests.values()
            if request["kind"] == kind and request["content_id"] == content_id
        ]
        return matches[-1] if matches else None

    def decide(self, kind, content_id, state, *, short_id=None, pinned_hash=None):
        if short_id is None:
            matches = [
                sid
                for sid, request in self.requests.items()
                if request["kind"] == kind and request["content_id"] == content_id
            ]
            short_id = matches[-1] if matches else None
        if short_id is None:
            short_id = self._new_short_id(kind)
            self.requests[short_id] = {
                "kind": kind,
                "content_id": content_id,
                "state": "pending",
                "hash": pinned_hash or self._default_hash(kind),
            }
        self.requests[short_id]["state"] = state
        if kind == "package" and state == "approved":
            self.publish_jobs += 1


def callback_update(update_id, data, *, from_id=OWNER, chat_id=CHAT_ID, message_id=1,
                    thread_id=THREAD_ID):
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"callback-{update_id}",
            "from": {"id": from_id},
            "data": data,
            "message": {
                "message_id": int(message_id),
                "chat": {"id": int(chat_id)},
                "message_thread_id": thread_id,
            },
        },
    }


class FakeTelegram:
    def __init__(self, updates=None):
        self.updates = list(updates or [])
        self.calls = []
        self.answers = []
        self._message_id = 100

    def __call__(self, url, data, timeout):
        method = url.rsplit("/", 1)[-1]
        body = None if data.startswith(b"--") else json.loads(data.decode("utf-8"))
        self.calls.append({"method": method, "body": body})
        if method == "getUpdates":
            offset = body.get("offset", 0)
            result = [u for u in self.updates if u["update_id"] >= offset]
            limit = body.get("limit")
            if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
                result = result[:limit]
            return 200, json.dumps({"ok": True, "result": result}).encode("utf-8")
        if method in ("sendMessage", "sendVideo"):
            self._message_id += 1
            return 200, json.dumps(
                {"ok": True, "result": {"message_id": self._message_id}}
            ).encode("utf-8")
        if method == "answerCallbackQuery":
            self.answers.append(body)
            return 200, json.dumps({"ok": True, "result": True}).encode("utf-8")
        return 200, json.dumps({"ok": True, "result": {}}).encode("utf-8")


def write_package(
    root,
    *,
    content_id=CONTENT_ID,
    text="xin chào",
    targets=None,
    state="packaged",
    video=b"fake-video-bytes",
    include_video=True,
):
    directory = pathlib.Path(root) / content_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "caption.txt").write_text(text, encoding="utf-8")
    files = {
        "caption.txt": "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    }
    if include_video:
        (directory / "video.mp4").write_bytes(video)
        files["video.mp4"] = "sha256:" + hashlib.sha256(video).hexdigest()
    package.write_manifest(
        root,
        content_id,
        {
            "version": 1,
            "content_id": content_id,
            "channel": content_id.partition("-")[0],
            "format": "short",
            "state": state,
            "files": files,
            "ai_disclosure": {"synthetic_voice": False, "synthetic_images": False},
            "brand_guard": {"score": 4, "passed": True},
            "targets": list(targets or ("telegram-main",)),
            "package_hash": "",
        },
    )
    return directory


def director_record(**overrides):
    """Bản ghi ``director.json`` mẫu của T070, đủ trường cho feed T084."""
    record = {
        "version": 1,
        "status": "changed",
        "model": "deepseek-v4.1-flash",
        "prompt_version": "render-director-v2",
        "requests": 5,
        "scenes_reviewed": 5,
        "scenes_changed": 2,
        "issues": [
            {
                "scene_id": "scene-1",
                "labels": ["hien_som", "khac"],
                "sequence_ok": False,
            },
            {
                "scene_id": "scene-2",
                "labels": ["hien_som"],
                "sequence_ok": False,
            },
        ],
        "scenes": [{"scene_id": "scene-1", "status": "ok"}],
        "render_request_sha256": "d" * 64,
        "script_hash": SCRIPT_DIGEST,
        "voice_digest": "sha256:" + "e" * 64,
        "checked_at": "2026-11-20T08:15:30+00:00",
    }
    record.update(overrides)
    return record


class BaseDispatcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.packages = self.root / "packages"
        self.packages.mkdir()
        self.db = str(self.root / "dispatcher.db")
        self.clock = NOW
        self.store = DispatcherStore(self.db, clock=lambda: self.clock)
        self.addCleanup(self.store.close)
        self.settings = DispatcherSettings(
            repo="acme/marketing-code",
            interval_seconds=INTERVAL,
            state_db=self.db,
            status_file=str(self.root / "status" / "dispatcher-status.json"),
            activity_file=str(self.root / "status" / "dispatcher-activity.json"),
            packages_root=str(self.packages),
        )
        self.cards = FakeCardSource()
        self.updater = FakeCardUpdater()
        self.text = FakeTextStep()
        self.render = FakeRenderStep()
        self.package_step = FakePackageStep()
        self.approvals = FakeApprovals()

    def dispatcher(self, **overrides):
        options = {
            "cards": self.cards,
            "updater": self.updater,
            "text": self.text,
            "render": self.render,
            "package_step": self.package_step,
            "approvals": self.approvals,
        }
        options.update(overrides)
        return Dispatcher(self.settings, self.store, **options)

    def tick(self, dispatcher, offset=0):
        self.clock = NOW + offset
        return dispatcher.tick(self.clock)

    def write_script(self, text="version: 1\n"):
        path = self.packages / CONTENT_ID / "script.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return package.collect_file_hashes(
            str(self.packages), CONTENT_ID, ["script.yaml"]
        )["script.yaml"]

    def seed(self, state, *, content_id=CONTENT_ID, card_number=7, store=None):
        """Đưa một job từ ``new`` tới đúng trạng thái bằng chuyển hợp lệ.

        Mọi lần chuyển phải trả ``True``; nếu không, test phải hỏng ngay thay vì lặng lẽ
        kiểm tra một trạng thái khác.
        """
        target_store = self.store if store is None else store
        target_store.create(content_id=content_id, card_number=card_number, now=NOW)
        if state == NEW:
            return
        if state == REJECTED:
            self.assertTrue(
                target_store.update(
                    content_id,
                    expected_state=NEW,
                    new_state=REJECTED,
                    now=NOW,
                    reason="Giám đốc đã từ chối kịch bản trên Telegram.",
                )
            )
            return
        path = [NEW, TEXT_DONE, SCRIPT_REVIEW, RENDERING, RENDERED, PACKAGED,
                PACKAGE_REVIEW, QUEUED]
        current = NEW
        for target in path[1:]:
            if current == state:
                break
            fields = {}
            if target == TEXT_DONE:
                fields["script_hash"] = "sha256:" + "a" * 64
            elif target == SCRIPT_REVIEW:
                fields["script_request"] = "script-1"
            elif target == RENDERING:
                fields["render_token"] = "token-1"
                fields["render_requested_at"] = NOW
            elif target == PACKAGED:
                fields["package_hash"] = "sha256:" + "b" * 64
            elif target == PACKAGE_REVIEW:
                fields["package_request"] = "package-1"
            self.assertTrue(
                target_store.update(
                    content_id,
                    expected_state=current,
                    new_state=target,
                    now=NOW,
                    **fields,
                )
            )
            current = target
        self.assertEqual(target_store.get(content_id).state, state)


class SettingsTest(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertIsNone(dispatcher_settings_from_env({}))
        self.assertIsNone(dispatcher_settings_from_env({"DISPATCHER_ENABLED": "0"}))

    def test_enabled_reads_repo_and_clamps_interval(self):
        settings = dispatcher_settings_from_env(
            {
                "DISPATCHER_ENABLED": "1",
                "DISPATCHER_GITHUB_REPO": "acme/marketing-code",
                "DISPATCHER_INTERVAL_SECONDS": "30",
                "DISPATCHER_STATE_DB": "/tmp/dispatcher.db",
                "PACKAGES_ROOT": "/tmp/packages",
            }
        )
        self.assertEqual(settings.repo, "acme/marketing-code")
        self.assertEqual(settings.interval_seconds, 60)
        self.assertEqual(settings.state_db, "/tmp/dispatcher.db")
        self.assertEqual(settings.status_file, "/ops-status/dispatcher-status.json")
        self.assertEqual(
            settings.activity_file, "/ops-status/dispatcher-activity.json"
        )
        self.assertEqual(settings.packages_root, "/tmp/packages")

        custom = dispatcher_settings_from_env(
            {
                "DISPATCHER_ENABLED": "1",
                "DISPATCHER_GITHUB_REPO": "acme/marketing-code",
                "DISPATCHER_STATUS_FILE": "/tmp/status.json",
            }
        )
        self.assertEqual(custom.status_file, "/tmp/status.json")

        activity = dispatcher_settings_from_env(
            {
                "DISPATCHER_ENABLED": "1",
                "DISPATCHER_GITHUB_REPO": "acme/marketing-code",
                "DISPATCHER_ACTIVITY_FILE": "/tmp/activity.json",
            }
        )
        self.assertEqual(activity.activity_file, "/tmp/activity.json")

        slow = dispatcher_settings_from_env(
            {
                "DISPATCHER_ENABLED": "true",
                "DISPATCHER_GITHUB_REPO": "acme/marketing-code",
                "DISPATCHER_INTERVAL_SECONDS": "600",
            }
        )
        self.assertEqual(slow.interval_seconds, 120)

    def test_invalid_config_fails_closed(self):
        base = {
            "DISPATCHER_ENABLED": "1",
            "DISPATCHER_GITHUB_REPO": "acme/marketing-code",
        }
        with self.assertRaises(ValueError):
            dispatcher_settings_from_env(
                dict(base, DISPATCHER_INTERVAL_SECONDS="không-phải-số")
            )
        with self.assertRaises(ValueError):
            dispatcher_settings_from_env(
                dict(base, DISPATCHER_GITHUB_REPO="không-có-dấu-gạch")
            )

    def test_max_step_attempts_defaults_and_rejects_invalid_values(self):
        base = {
            "DISPATCHER_ENABLED": "1",
            "DISPATCHER_GITHUB_REPO": "acme/marketing-code",
        }
        self.assertEqual(dispatcher_settings_from_env(base).max_step_attempts, 5)
        tuned = dispatcher_settings_from_env(
            dict(base, DISPATCHER_MAX_STEP_ATTEMPTS="2")
        )
        self.assertEqual(tuned.max_step_attempts, 2)
        for value in ("không-phải-số", "0", "-1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                dispatcher_settings_from_env(
                    dict(base, DISPATCHER_MAX_STEP_ATTEMPTS=value)
                )

    def test_render_timeout_defaults_and_rejects_invalid_values(self):
        base = {
            "DISPATCHER_ENABLED": "1",
            "DISPATCHER_GITHUB_REPO": "acme/marketing-code",
        }
        self.assertEqual(
            dispatcher_settings_from_env(base).render_timeout_seconds, 3600
        )
        tuned = dispatcher_settings_from_env(
            dict(base, DISPATCHER_RENDER_TIMEOUT_SECONDS="900")
        )
        self.assertEqual(tuned.render_timeout_seconds, 900)
        with self.assertRaises(ValueError):
            dispatcher_settings_from_env(
                dict(base, DISPATCHER_RENDER_TIMEOUT_SECONDS="không-phải-số")
            )
        for value, expected in (("299", 300), ("86401", 86400), ("-5", 300)):
            with self.subTest(value=value), self.assertLogs(
                "dispatcher", level="WARNING"
            ) as logs:
                settings = dispatcher_settings_from_env(
                    dict(base, DISPATCHER_RENDER_TIMEOUT_SECONDS=value)
                )
            self.assertEqual(settings.render_timeout_seconds, expected)
            self.assertIn("DISPATCHER_RENDER_TIMEOUT_SECONDS", " ".join(logs.output))

    def test_missing_repo_falls_back_to_the_content_default(self):
        settings = dispatcher_settings_from_env({"DISPATCHER_ENABLED": "1"})
        self.assertEqual(settings.repo, DEFAULT_CONTENT_REPO)

    def test_invalid_repo_error_names_the_dispatcher_setting(self):
        with self.assertRaises(ValueError) as caught:
            dispatcher_settings_from_env(
                {
                    "DISPATCHER_ENABLED": "1",
                    "DISPATCHER_GITHUB_REPO": "không-có-dấu-gạch",
                }
            )
        message = str(caught.exception)
        self.assertIn("DISPATCHER_GITHUB_REPO", message)
        self.assertNotIn("PLANNER_REPO", message)


class StateMachineTest(BaseDispatcherTest):
    def test_event_time_is_taken_when_the_transition_is_written(self):
        clock = {"now": NOW}
        store = DispatcherStore(
            str(self.root / "events-timing.db"), clock=lambda: clock["now"]
        )
        self.addCleanup(store.close)

        class SlowTextStep(FakeTextStep):
            def run(self, card, brief, now, *, revision_hint=None):
                # Bước chữ chạy 10 phút trong cùng nhịp; sự kiện phải ghi lúc xong.
                clock["now"] += 600
                return super().run(card, brief, now, revision_hint=revision_hint)

        dispatcher = Dispatcher(
            self.settings,
            store,
            cards=self.cards,
            updater=self.updater,
            text=SlowTextStep(),
            render=self.render,
            package_step=self.package_step,
            approvals=self.approvals,
            clock=lambda: clock["now"],
        )

        dispatcher.tick(NOW)

        events = store.events(CONTENT_ID)
        self.assertEqual(
            [(event.from_state, event.to_state) for event in events],
            [(None, NEW), (NEW, TEXT_DONE)],
        )
        self.assertEqual(events[0].at, NOW)
        self.assertEqual(events[1].at, NOW + 600)
        # ``updated_at`` vẫn mang mốc nhịp cũ; chỉ sự kiện đo thời gian thực.
        self.assertEqual(store.get(CONTENT_ID).updated_at, NOW)

    def test_full_flow_requires_both_owner_approvals(self):
        write_package(self.packages)
        self.package_step.package_hash = package.current_hash_of(
            CONTENT_ID, str(self.packages)
        )
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertEqual(self.text.calls, 1)

        self.tick(dispatcher, 60)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        self.assertEqual(self.approvals.script_posts, 1)

        self.approvals.decide("script", CONTENT_ID, "approved")
        self.tick(dispatcher, 120)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)
        self.assertEqual(self.render.approve_calls, 1)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(self.approvals.package_posts, 0)
        self.assertEqual(self.approvals.publish_jobs, 0)

        self.render.state = "done"
        self.tick(dispatcher, 180)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGED)
        self.assertEqual(self.package_step.calls, 1)
        self.assertEqual(self.approvals.package_posts, 0)

        self.tick(dispatcher, 240)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)
        self.assertEqual(self.approvals.package_posts, 1)
        self.assertEqual(self.approvals.publish_jobs, 0)

        self.approvals.decide("package", CONTENT_ID, "approved")
        self.tick(dispatcher, 300)
        self.assertEqual(self.store.get(CONTENT_ID).state, QUEUED)
        self.assertEqual(self.text.calls, 1)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(self.package_step.calls, 1)
        # Chỉ ✅ gói mới "tạo job" (bản giả mô phỏng đường T021), không phải Dispatcher.
        self.assertEqual(self.approvals.publish_jobs, 1)
        self.assertIn("tt:cho-duyet", self.updater.statuses())
        self.assertIn("tt:xong", self.updater.statuses())

    def test_restart_in_every_state_does_not_repeat_finished_steps(self):
        expected = {
            NEW: (1, 0, 0, 0, 0, 0),
            TEXT_DONE: (0, 1, 0, 0, 0, 0),
            SCRIPT_REVIEW: (0, 0, 0, 0, 0, 0),
            RENDERING: (0, 0, 0, 1, 0, 0),
            RENDERED: (0, 0, 0, 0, 1, 0),
            PACKAGED: (0, 0, 0, 0, 0, 1),
            PACKAGE_REVIEW: (0, 0, 0, 0, 0, 0),
            QUEUED: (0, 0, 0, 0, 0, 0),
            REJECTED: (0, 0, 0, 0, 0, 0),
        }
        for state in STATES:
            with self.subTest(state=state):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                root = pathlib.Path(tmp.name)
                db = str(root / "dispatcher.db")
                first = DispatcherStore(db)
                self.addCleanup(first.close)
                self.seed(state, store=first)

                text = FakeTextStep()
                render = FakeRenderStep()
                package_step = FakePackageStep()
                approvals = FakeApprovals()
                updater = FakeCardUpdater()
                settings = DispatcherSettings(
                    repo="acme/marketing-code",
                    interval_seconds=INTERVAL,
                    state_db=db,
                    packages_root=str(root / "packages"),
                )
                # Mô phỏng khởi động lại: store và Dispatcher mới trên cùng DB.
                restarted = DispatcherStore(db)
                self.addCleanup(restarted.close)
                dispatcher = Dispatcher(
                    settings,
                    restarted,
                    cards=FakeCardSource(),
                    updater=updater,
                    text=text,
                    render=render,
                    package_step=package_step,
                    approvals=approvals,
                )
                dispatcher.tick(NOW)

                counts = (
                    text.calls,
                    approvals.script_posts,
                    render.start_calls,
                    render.status_calls,
                    package_step.calls,
                    approvals.package_posts,
                )
                self.assertEqual(counts, expected[state])
                self.assertEqual(len(restarted.list_jobs()), 1)
                if state == RENDERING:
                    # Dựng còn chờ là bình thường: không báo 🔴 sau khi khởi động lại.
                    self.assertIsNone(restarted.get(CONTENT_ID).last_error)

    def test_reject_script_skips_render_and_comments_reason(self):
        self.seed(SCRIPT_REVIEW)
        self.approvals.decide("script", CONTENT_ID, "rejected")
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, REJECTED)
        self.assertIn("từ chối kịch bản", job.reason)
        self.assertEqual(self.render.start_calls, 0)
        self.assertEqual(self.render.status_calls, 0)
        self.assertEqual(self.package_step.calls, 0)
        self.assertIn("tt:bi-chan", self.updater.statuses())
        self.assertTrue(
            any("từ chối kịch bản" in comment for comment in self.updater.comments())
        )

    def test_reject_package_skips_publish_and_comments_reason(self):
        self.seed(PACKAGE_REVIEW)
        self.approvals.decide("package", CONTENT_ID, "rejected")
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, REJECTED)
        self.assertIn("từ chối gói", job.reason)
        self.assertEqual(self.package_step.calls, 0)
        self.assertEqual(self.approvals.publish_jobs, 0)
        self.assertIn("tt:bi-chan", self.updater.statuses())
        self.assertTrue(
            any("từ chối gói" in comment for comment in self.updater.comments())
        )

    def test_step_error_keeps_state_and_retries_next_tick(self):
        self.text.fail_times = 1
        dispatcher = self.dispatcher()

        self.tick(dispatcher)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, NEW)
        self.assertIn("bước chữ", job.last_error)
        self.assertIn("🔴", " ".join(self.updater.comments()))

        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertIsNone(job.last_error)
        self.assertEqual(self.text.calls, 2)
        self.assertEqual(len(self.store.list_jobs()), 1)

    def test_failed_text_step_backs_off_between_retries(self):
        self.text.fail_times = 100
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.text.calls, 1)
        self.assertEqual(job.step_attempts, 1)
        self.assertEqual(job.next_attempt_at, NOW + 60)

        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.text.calls, 2)
        self.assertEqual(job.step_attempts, 2)
        self.assertEqual(job.next_attempt_at, NOW + 60 + 120)

        self.tick(dispatcher, 120)
        self.assertEqual(self.text.calls, 2)

        self.tick(dispatcher, 180)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.text.calls, 3)
        self.assertEqual(job.step_attempts, 3)
        self.assertEqual(job.next_attempt_at, NOW + 180 + 240)

    def test_failures_stop_at_the_attempt_limit(self):
        self.text.fail_times = 100
        self.settings = DispatcherSettings(
            repo="acme/marketing-code",
            interval_seconds=INTERVAL,
            state_db=self.db,
            packages_root=str(self.packages),
            max_step_attempts=2,
        )
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.text.calls, 2)
        self.assertEqual(job.step_attempts, 2)
        self.assertIsNone(job.next_attempt_at)
        self.assertIn("đã thử 2 lần; cần người xử lý", job.last_error)

        # Thẻ đã bị đánh 🔴 nên không còn trong danh sách Ready của GitHub thật;
        # bản giả không tự đổi label, nên bỏ thẻ khỏi nguồn để mô phỏng.
        self.cards.cards = []
        self.tick(dispatcher, 180)
        self.tick(dispatcher, 300)
        self.assertEqual(self.text.calls, 2)
        self.assertEqual(self.store.get(CONTENT_ID).state, NEW)

    def test_relabelling_the_card_ready_resumes_a_stopped_job(self):
        self.text.fail_times = 100
        self.settings = DispatcherSettings(
            repo="acme/marketing-code",
            interval_seconds=INTERVAL,
            state_db=self.db,
            packages_root=str(self.packages),
            max_step_attempts=2,
        )
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.assertEqual(self.text.calls, 2)

        self.text.fail_times = 0
        self.tick(dispatcher, 180)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.text.calls, 3)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertEqual(job.step_attempts, 0)
        self.assertIsNone(job.step_key)
        self.assertIsNone(job.next_attempt_at)
        self.assertIsNone(job.last_error)

    def test_successful_step_resets_the_attempt_counter(self):
        self.text.fail_times = 1
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        self.assertEqual(self.store.get(CONTENT_ID).step_attempts, 1)

        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertEqual(job.step_attempts, 0)
        self.assertIsNone(job.step_key)
        self.assertIsNone(job.next_attempt_at)

    def test_step_logs_start_finish_and_error_with_safe_detail(self):
        secret = (
            "gọi https://api.example.test/x lỗi tại /srv/ops/secret.db"
            " token=abcdefghijklmnopqrstuvwxyz0123456789"
        )
        self.text.fail_times = 1
        self.text.error = RuntimeError(secret)
        dispatcher = self.dispatcher()

        with self.assertLogs("dispatcher", level="INFO") as logs:
            self.tick(dispatcher, 0)
        first = "\n".join(logs.output)
        self.assertIn(
            "vn-0001 bắt đầu bước chữ (trạng thái new)", first
        )
        self.assertIn("vn-0001 bước chữ lỗi lần 1/5", first)
        self.assertNotIn("xong bước chữ", first)
        self.assertIn("[url]", first)
        self.assertIn("[path]", first)
        self.assertIn("[token]", first)
        self.assertNotIn("https://", first)
        self.assertNotIn("/srv/", first)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz0123456789", first)

        with self.assertLogs("dispatcher", level="INFO") as logs:
            self.tick(dispatcher, 60)
        second = "\n".join(logs.output)
        self.assertIn(
            "vn-0001 bắt đầu bước chữ (trạng thái new)", second
        )
        self.assertIn("vn-0001 xong bước chữ", second)
        self.assertIn("(new → text_done)", second)

    def test_stopped_step_logs_the_needs_human_warning(self):
        self.settings = DispatcherSettings(
            repo="acme/marketing-code",
            interval_seconds=INTERVAL,
            state_db=self.db,
            packages_root=str(self.packages),
            max_step_attempts=1,
        )
        self.text.fail_times = 1
        dispatcher = self.dispatcher()

        with self.assertLogs("dispatcher", level="WARNING") as logs:
            self.tick(dispatcher, 0)

        text = "\n".join(logs.output)
        self.assertIn("đã thử 1 lần; cần người xử lý", text)

    def test_render_finish_is_logged_once(self):
        self.seed(RENDERING)
        self.render.state = "done"
        dispatcher = self.dispatcher()

        with self.assertLogs("dispatcher", level="INFO") as logs:
            self.tick(dispatcher, 0)

        text = "\n".join(logs.output)
        self.assertEqual(text.count("dựng video xong"), 1)

    def test_long_step_comments_are_idempotent_per_generation(self):
        self.seed(RENDERED)
        dispatcher = self.dispatcher()
        job = self.store.get(CONTENT_ID)

        dispatcher._comment_step_once(
            job,
            step="package",
            message="📦 Bắt đầu đóng gói",
            now=NOW,
        )
        marker = self.store.get(CONTENT_ID).step_comment
        self.assertEqual(marker, "package:1")

        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERED,
                now=NOW + 30,
                step_attempts=3,
                step_key=RENDERED,
            )
        )
        dispatcher._comment_step_once(
            self.store.get(CONTENT_ID),
            step="package",
            message="📦 Bắt đầu đóng gói",
            now=NOW + 30,
        )

        self.assertEqual(
            self.updater.comments().count("📦 Bắt đầu đóng gói"), 1
        )

    def test_step_comment_marker_survives_a_restart(self):
        self.seed(RENDERED)
        dispatcher = self.dispatcher()
        dispatcher._comment_step_once(
            self.store.get(CONTENT_ID),
            step="package",
            message="📦 Bắt đầu đóng gói",
            now=NOW,
        )
        self.assertEqual(
            self.updater.comments().count("📦 Bắt đầu đóng gói"), 1
        )

        dispatcher.close()
        restarted_store = DispatcherStore(self.db)
        self.addCleanup(restarted_store.close)
        restarted = Dispatcher(
            self.settings,
            restarted_store,
            cards=self.cards,
            updater=self.updater,
            text=self.text,
            render=self.render,
            package_step=self.package_step,
            approvals=self.approvals,
        )
        restarted._comment_step_once(
            restarted_store.get(CONTENT_ID),
            step="package",
            message="📦 Bắt đầu đóng gói",
            now=NOW + 60,
        )

        self.assertEqual(
            self.updater.comments().count("📦 Bắt đầu đóng gói"), 1
        )

    def test_failed_step_comment_marker_write_is_retried(self):
        self.seed(RENDERED)
        dispatcher = self.dispatcher()
        with mock.patch.object(
            self.store, "update", side_effect=sqlite3.OperationalError("boom")
        ):
            with self.assertLogs("dispatcher", level="WARNING"):
                dispatcher._comment_step_once(
                    self.store.get(CONTENT_ID),
                    step="package",
                    message="📦 Bắt đầu đóng gói",
                    now=NOW,
                )
        self.assertEqual(
            self.updater.comments().count("📦 Bắt đầu đóng gói"), 1
        )
        self.assertIsNone(self.store.get(CONTENT_ID).step_comment)

        dispatcher._comment_step_once(
            self.store.get(CONTENT_ID),
            step="package",
            message="📦 Bắt đầu đóng gói",
            now=NOW + 5,
        )

        # Ghi mốc thất bại không làm mất bình luận: lượt sau đăng lại (at-least-once).
        self.assertEqual(
            self.updater.comments().count("📦 Bắt đầu đóng gói"), 2
        )
        self.assertEqual(self.store.get(CONTENT_ID).step_comment, "package:1")

    def test_package_start_comments_the_job_card_once_on_retry_tick(self):
        self.package_step.fail_times = 1
        self.seed(RENDERED)
        dispatcher = self.dispatcher()

        with self.assertLogs("dispatcher", level="INFO"):
            self.tick(dispatcher, 0)
        self.assertEqual(
            self.updater.comments().count("📦 Bắt đầu đóng gói"), 1
        )

        with self.assertLogs("dispatcher", level="INFO"):
            self.tick(dispatcher, 120)

        self.assertEqual(self.package_step.calls, 2)
        self.assertEqual(
            self.updater.comments().count("📦 Bắt đầu đóng gói"), 1
        )

    def test_render_start_comments_the_job_card(self):
        self.seed(SCRIPT_REVIEW)
        self.approvals.decide("script", CONTENT_ID, "approved")
        dispatcher = self.dispatcher()

        with self.assertLogs("dispatcher", level="INFO"):
            self.tick(dispatcher, 0)

        self.assertIn("🎬 Bắt đầu dựng video", self.updater.comments())
        self.assertEqual(self.render.start_calls, 1)

    def test_status_snapshot_lists_only_active_or_failed_jobs(self):
        self.seed(RENDERING)
        self.store.set_error(
            CONTENT_ID,
            "gọi https://api.example.test/x lỗi tại /srv/ops/secret.db"
            " token=abcdefghijklmnopqrstuvwxyz0123456789",
            NOW,
        )
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW,
                step_attempts=5,
            )
        )
        self.seed(QUEUED, content_id="vn-0002", card_number=8)

        payload = build_status_snapshot(
            self.store, NOW + 600, max_step_attempts=5
        )

        jobs = {job["content_id"]: job for job in payload["jobs"]}
        self.assertNotIn("vn-0002", jobs)
        self.assertEqual(payload["counts"][QUEUED], 1)
        running = jobs[CONTENT_ID]
        self.assertEqual(running["state"], RENDERING)
        self.assertIs(running["active"], True)
        self.assertEqual(running["minutes_in_state"], 10)
        self.assertEqual(running["step_attempts"], 5)
        self.assertIs(running["stopped"], True)
        self.assertEqual(
            running["last_error"],
            "gọi [url] lỗi tại [path] [token]",
        )
        self.assertEqual(running["updated_at"], NOW)

    def test_status_snapshot_falls_back_to_updated_at_without_events(self):
        self.seed(RENDERING)
        self.store.close()
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("DELETE FROM job_events")
            conn.commit()
        finally:
            conn.close()
        store = DispatcherStore(self.db)
        self.addCleanup(store.close)

        payload = build_status_snapshot(store, NOW + 300, max_step_attempts=5)

        job = payload["jobs"][0]
        self.assertEqual(job["content_id"], CONTENT_ID)
        self.assertEqual(job["minutes_in_state"], 5)

    def test_activity_feed_lists_steps_with_seconds_and_sanitized_notes(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=NOW)
        self.clock = NOW + 10
        self.assertTrue(
            self.store.update(
                CONTENT_ID, expected_state=NEW, new_state=TEXT_DONE, now=NOW + 10
            )
        )
        self.clock = NOW + 25
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=TEXT_DONE,
                new_state=SCRIPT_REVIEW,
                now=NOW + 25,
                script_request="script-1",
                last_error=(
                    "gọi https://api.example.test/x lỗi tại /srv/ops/secret.db"
                    " chat -1001234567890 user 1234567890"
                    " token=abcdefghijklmnopqrstuvwxyz0123456789"
                ),
            )
        )

        feed = build_activity_feed(
            self.store,
            NOW + 30,
            max_step_attempts=5,
            packages_root=str(self.packages),
        )

        self.assertEqual(feed["version"], ACTIVITY_FEED_VERSION)
        self.assertEqual(feed["version"], 2)
        self.assertEqual(feed["generated_at"], NOW + 30)
        self.assertEqual(feed["window_seconds"], 7 * 24 * 60 * 60)
        self.assertFalse(feed["truncated"])
        job = feed["jobs"][0]
        self.assertEqual(job["content_id"], CONTENT_ID)
        self.assertEqual(job["card_number"], 7)
        self.assertEqual(job["state"], SCRIPT_REVIEW)
        self.assertTrue(job["active"])
        self.assertFalse(job["stopped"])
        self.assertEqual(job["step_attempts"], 0)
        self.assertIn("[url]", job["last_error"])
        self.assertIn("[path]", job["last_error"])
        self.assertIn("[chat]", job["last_error"])
        self.assertIn("[token]", job["last_error"])
        self.assertNotIn("-1001234567890", job["last_error"])
        self.assertIn("user [chat]", job["last_error"])
        self.assertNotIn("https://", job["last_error"])
        self.assertEqual(
            [event["to"] for event in job["events"]],
            [NEW, TEXT_DONE, SCRIPT_REVIEW],
        )
        self.assertIsNone(job["events"][0]["seconds"])
        self.assertEqual(job["events"][1]["seconds"], 10)
        self.assertEqual(job["events"][2]["seconds"], 15)
        self.assertTrue(all(event["id"] > 0 for event in job["events"]))
        self.assertEqual([item["kind"] for item in job["approvals"]], ["script", "package"])
        self.assertIsNone(job["brand_guard"])

    def test_activity_feed_window_limits_and_title_filtering(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=NOW)
        self.store.set_card_title(
            CONTENT_ID,
            "  **Einstein** [nguồn](https://example.test/x) /srv/secret"
            " -1001234567890 " + "rất dài " * 30,
        )
        self.assertEqual(
            self.store.update(
                CONTENT_ID,
                expected_state=NEW,
                new_state=TEXT_DONE,
                now=NOW + 10,
            ),
            True,
        )
        self.assertEqual(
            self.store.update(
                CONTENT_ID,
                expected_state=TEXT_DONE,
                new_state=SCRIPT_REVIEW,
                now=NOW + 20,
            ),
            True,
        )
        old = NOW - 8 * 24 * 60 * 60
        self.store.create(content_id="vn-0002", card_number=8, now=old)
        self.clock = old + 60
        self.assertEqual(
            self.store.update(
                "vn-0002",
                expected_state=NEW,
                new_state=REJECTED,
                now=old + 60,
                reason="Giám đốc từ chối.",
            ),
            True,
        )

        feed = build_activity_feed(self.store, NOW, packages_root=str(self.packages))
        self.assertEqual([job["content_id"] for job in feed["jobs"]], [CONTENT_ID])

        bounded = build_activity_feed(
            self.store,
            NOW,
            window_seconds=10 * 24 * 60 * 60,
            max_jobs=1,
            max_events=1,
            packages_root=str(self.packages),
        )
        self.assertTrue(bounded["truncated"])
        self.assertEqual(
            [job["content_id"] for job in bounded["jobs"]], [CONTENT_ID]
        )
        self.assertTrue(bounded["jobs"][0]["events_truncated"])
        self.assertEqual(len(bounded["jobs"][0]["events"]), 1)
        self.assertEqual(bounded["jobs"][0]["events"][0]["to"], SCRIPT_REVIEW)

        title = bounded["jobs"][0]["title"]
        self.assertNotIn("https://", title)
        self.assertNotIn("/srv", title)
        self.assertNotIn("-1001234567890", title)
        self.assertLessEqual(len(title), 80)

    def test_activity_feed_includes_approval_waits_brand_guard_and_publish(self):
        self.seed(SCRIPT_REVIEW)
        write_package(self.packages, state="packaged")

        def approval_reader(kind, content_id):
            if kind != "script" or content_id != CONTENT_ID:
                return None
            return {
                "state": "approved",
                "sent_at": NOW - 120,
                "decided_at": NOW - 20,
            }

        feed = build_activity_feed(
            self.store,
            NOW,
            approval_reader=approval_reader,
            publish_reader=lambda content_id: "https://youtu.be/abc123",
            packages_root=str(self.packages),
        )

        job = feed["jobs"][0]
        script, package = job["approvals"]
        self.assertEqual(script["state"], "approved")
        self.assertEqual(script["wait_seconds"], 100)
        self.assertEqual(script["sent_at"], NOW - 120)
        self.assertIsNone(package["state"])
        self.assertEqual(job["brand_guard"], {"score": 4, "threshold": None, "passed": True})
        self.assertEqual(job["publish_link"], "https://youtu.be/abc123")

    def test_activity_feed_reads_only_bounded_events_per_job(self):
        self.seed(SCRIPT_REVIEW)
        calls = []
        real_events = self.store.events

        def spy(content_id, limit=None):
            calls.append((content_id, limit))
            return real_events(content_id, limit=limit)

        self.store.events = spy
        feed = build_activity_feed(self.store, NOW, max_events=2)

        self.assertEqual(len(feed["jobs"]), 1)
        self.assertEqual(len(feed["jobs"][0]["events"]), 2)
        self.assertEqual(calls, [(CONTENT_ID, 3)])

    def test_activity_feed_caches_manifest_reads(self):
        self.seed(RENDERING)
        write_package(self.packages, state="packaged")
        cache = {}
        with mock.patch.object(
            package, "read_manifest", wraps=package.read_manifest
        ) as reader:
            first = build_activity_feed(
                self.store,
                NOW,
                packages_root=str(self.packages),
                manifest_cache=cache,
            )
            second = build_activity_feed(
                self.store,
                NOW + 1,
                packages_root=str(self.packages),
                manifest_cache=cache,
            )

        self.assertEqual(reader.call_count, 1)
        self.assertEqual(first["jobs"][0]["brand_guard"], {"score": 4, "threshold": None, "passed": True})
        self.assertEqual(second["jobs"][0]["brand_guard"], first["jobs"][0]["brand_guard"])

    def test_activity_feed_writes_atomically(self):
        self.seed(RENDERING)
        feed = build_activity_feed(self.store, NOW, packages_root=str(self.packages))
        path = self.root / "status" / "activity.json"

        write_activity_feed(str(path), feed)

        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], ACTIVITY_FEED_VERSION)
        self.assertEqual(payload["jobs"][0]["content_id"], CONTENT_ID)
        self.assertEqual(list(path.parent.glob(".dispatcher-activity-*")), [])

    def test_activity_feed_skips_a_broken_approval_reader(self):
        self.seed(RENDERING)

        def explode(kind, content_id):
            raise RuntimeError("boom")

        feed = build_activity_feed(
            self.store,
            NOW,
            approval_reader=explode,
            publish_reader=lambda content_id: (_ for _ in ()).throw(RuntimeError("boom")),
            packages_root=str(self.packages),
        )

        job = feed["jobs"][0]
        self.assertIsNone(job["publish_link"])
        self.assertTrue(all(item["wait_seconds"] is None for item in job["approvals"]))

    def test_finish_log_survives_a_failed_state_reread(self):
        self.seed(NEW)
        dispatcher = self.dispatcher()
        with mock.patch.object(
            self.store, "get", side_effect=sqlite3.OperationalError("boom")
        ):
            with self.assertLogs("dispatcher", level="INFO") as logs:
                dispatcher._advance_one_work_step(NOW, [])

        text = "\n".join(logs.output)
        self.assertIn("xong bước chữ", text)
        self.assertIn("không đọc lại được trạng thái", text)
        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)

    def test_busy_tick_still_refreshes_the_status_snapshot(self):
        self.seed(RENDERING)
        dispatcher = self.dispatcher()
        dispatcher._busy = True
        self.addCleanup(setattr, dispatcher, "_busy", False)

        dispatcher.tick(NOW)

        payload = json.loads(
            pathlib.Path(self.settings.status_file).read_text(encoding="utf-8")
        )
        self.assertEqual(payload["generated_at"], NOW)
        self.assertEqual(
            [job["content_id"] for job in payload["jobs"]], [CONTENT_ID]
        )

    def test_tick_writes_the_status_snapshot_atomically(self):
        self.seed(RENDERING)
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)

        path = pathlib.Path(self.settings.status_file)
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["generated_at"], NOW)
        self.assertEqual(
            [job["content_id"] for job in payload["jobs"]], [CONTENT_ID]
        )
        self.assertEqual(list(path.parent.glob(".dispatcher-status-*")), [])

    def test_tick_writes_the_activity_feed_alongside_the_status(self):
        self.seed(RENDERING)
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)

        path = pathlib.Path(self.settings.activity_file)
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], ACTIVITY_FEED_VERSION)
        self.assertEqual(payload["generated_at"], NOW)
        self.assertEqual(
            [job["content_id"] for job in payload["jobs"]], [CONTENT_ID]
        )
        self.assertEqual(
            [event["to"] for event in payload["jobs"][0]["events"]],
            [NEW, TEXT_DONE, SCRIPT_REVIEW, RENDERING],
        )
        self.assertEqual(list(path.parent.glob(".dispatcher-activity-*")), [])

    def test_activity_feed_is_throttled_between_ticks(self):
        self.seed(RENDERING)
        dispatcher = self.dispatcher()
        path = pathlib.Path(self.settings.activity_file)

        dispatcher._write_status_snapshot(NOW)
        first = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(first["generated_at"], NOW)

        dispatcher._write_status_snapshot(NOW + 5)
        unchanged = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(unchanged["generated_at"], NOW)

        dispatcher._write_status_snapshot(NOW + 30)
        refreshed = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(refreshed["generated_at"], NOW + 30)

    def test_discovery_stores_the_card_title_without_touching_updated_at(self):
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.card_title, "Viết kịch bản VN")
        self.assertEqual(job.updated_at, NOW)

    def test_backoff_survives_a_restart(self):
        self.text.fail_times = 100
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.assertEqual(self.store.get(CONTENT_ID).step_attempts, 2)

        dispatcher.close()
        restarted_store = DispatcherStore(self.db)
        self.addCleanup(restarted_store.close)
        restarted = Dispatcher(
            self.settings,
            restarted_store,
            cards=self.cards,
            updater=self.updater,
            text=self.text,
            render=self.render,
            package_step=self.package_step,
            approvals=self.approvals,
        )
        self.tick(restarted, 120)
        self.assertEqual(self.text.calls, 2)

        self.tick(restarted, 180)
        self.assertEqual(self.text.calls, 3)

    def test_script_change_after_approval_posts_a_new_request(self):
        self.seed(SCRIPT_REVIEW)
        self.approvals.decide("script", CONTENT_ID, "approved")
        digest = {"value": "sha256:" + "c" * 64}
        dispatcher = self.dispatcher(
            script_digest_of=lambda content_id: digest["value"]
        )

        self.tick(dispatcher)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertEqual(job.script_hash, digest["value"])
        self.assertIsNotNone(job.script_request)
        self.assertEqual(self.approvals.script_posts, 1)
        self.assertEqual(self.render.start_calls, 0)
        self.assertIsNone(job.last_error)
        self.assertTrue(
            any(
                "không còn hiệu lực" in comment
                for comment in self.updater.comments()
            )
        )

        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertEqual(self.approvals.script_posts, 1)
        self.assertIsNotNone(job.script_request)

        self.tick(dispatcher, 120)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        self.assertEqual(self.render.start_calls, 0)

        self.approvals.decide("script", CONTENT_ID, "approved")
        self.tick(dispatcher, 180)
        self.assertEqual(self.render.start_calls, 1)

    def test_script_digest_mismatch_resets_before_approving_the_manifest(self):
        self.seed(SCRIPT_REVIEW)
        job = self.store.get(CONTENT_ID)
        self.approvals.requests["script-1"] = {
            "kind": "script",
            "content_id": CONTENT_ID,
            "state": "approved",
            "hash": job.script_hash,
        }
        self.approvals._counts["script"] = 1
        changed = "sha256:" + "c" * 64
        dispatcher = self.dispatcher(script_digest_of=lambda content_id: changed)

        self.tick(dispatcher)

        self.assertEqual(self.render.approve_calls, 0)
        self.assertEqual(self.render.start_calls, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.script_hash, changed)
        self.assertNotEqual(job.script_request, "script-1")
        self.assertEqual(
            self.approvals.requests[job.script_request]["hash"], changed
        )

    def test_script_digest_change_expires_the_old_request(self):
        self.seed(RENDERING)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW,
                render_token=None,
                render_requested_at=None,
            )
        )
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.script_request, "script-1")
        self.approvals.requests["script-1"] = {
            "kind": "script",
            "content_id": CONTENT_ID,
            "state": "pending",
            "hash": job.script_hash,
        }
        dispatcher = self.dispatcher(
            script_digest_of=lambda content_id: "sha256:" + "c" * 64
        )

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertEqual(self.approvals.requests["script-1"]["state"], "expired")
        self.assertIsNone(job.script_request)

    def test_render_done_with_a_changed_script_resets_to_text_done(self):
        self.seed(RENDERING)
        self.render.state = "done"
        self.approvals._counts["script"] = 1
        changed = "sha256:" + "c" * 64
        dispatcher = self.dispatcher(script_digest_of=lambda content_id: changed)

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertEqual(job.script_hash, changed)
        self.assertEqual(job.script_request, "script-2")
        self.assertEqual(self.approvals.requests["script-2"]["hash"], changed)
        self.assertEqual(self.package_step.calls, 0)
        self.assertEqual(self.approvals.package_posts, 0)

    def test_script_reset_discards_the_old_render_result(self):
        self.seed(RENDERING)
        self.render.state = "done"
        changed = "sha256:" + "c" * 64
        dispatcher = self.dispatcher(script_digest_of=lambda content_id: changed)

        self.tick(dispatcher)

        self.assertEqual(self.render.resets, 1)
        self.assertEqual(self.render.approve_calls, 0)
        self.assertEqual(self.package_step.calls, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertEqual(job.script_hash, changed)

    def test_new_script_digest_starts_a_new_render_request(self):
        self.seed(RENDERING)
        self.render.state = "done"
        changed = "sha256:" + "c" * 64
        dispatcher = self.dispatcher(script_digest_of=lambda content_id: changed)
        self.tick(dispatcher)
        self.approvals.decide("script", CONTENT_ID, "approved")
        self.render.state = "pending"

        self.tick(dispatcher, 60)

        self.assertEqual(self.render.start_hashes[-1], changed)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)
        self.assertEqual(self.package_step.calls, 0)

    def test_script_approval_checks_the_package_digest_without_a_callback(self):
        self.seed(SCRIPT_REVIEW)
        job = self.store.get(CONTENT_ID)
        self.approvals.requests["script-1"] = {
            "kind": "script",
            "content_id": CONTENT_ID,
            "state": "approved",
            "hash": job.script_hash,
        }
        actual = self.write_script()
        self.assertNotEqual(actual, job.script_hash)
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        self.assertEqual(self.render.approve_calls, 0)
        self.assertEqual(self.render.resets, 1)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.script_hash, actual)
        self.assertEqual(job.state, SCRIPT_REVIEW)

    def test_render_done_checks_the_package_digest_without_a_callback(self):
        self.seed(RENDERING)
        self.render.state = "done"
        actual = self.write_script()
        self.assertNotEqual(actual, self.store.get(CONTENT_ID).script_hash)
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        self.assertEqual(self.package_step.calls, 0)
        self.assertEqual(self.render.resets, 1)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.script_hash, actual)
        self.assertEqual(job.state, SCRIPT_REVIEW)

    def test_package_step_checks_the_package_digest_without_a_callback(self):
        self.seed(RENDERED)
        actual = self.write_script()
        self.assertNotEqual(actual, self.store.get(CONTENT_ID).script_hash)
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        self.assertEqual(self.package_step.calls, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.script_hash, actual)
        self.assertEqual(job.state, TEXT_DONE)

    def test_pending_render_clears_a_stale_failure_error(self):
        self.seed(RENDERING)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW,
                last_error="dựng: StepError: lỗi cũ",
                step_key="render",
                step_attempts=2,
                next_attempt_at=None,
            )
        )
        self.render.state = "pending"
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertIsNone(job.last_error)
        self.assertEqual(job.step_attempts, 2)
        self.assertEqual(job.step_key, "render")
        self.assertEqual(self.render.start_calls, 0)

    def test_pending_render_clears_a_legacy_counter(self):
        self.seed(RENDERING)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW,
                last_error="dựng: StepError: lỗi cũ",
                step_key="render:status",
                step_attempts=3,
                next_attempt_at=None,
            )
        )
        self.render.state = "pending"
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertIsNone(job.last_error)
        self.assertEqual(job.step_attempts, 0)
        self.assertIsNone(job.step_key)

    def test_render_failure_keeps_rendering_and_retries_next_tick(self):
        self.seed(RENDERING)
        self.render.state = "failed"
        dispatcher = self.dispatcher()

        self.tick(dispatcher)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, RENDERING)
        self.assertIsNone(job.render_token)
        self.assertIn("dựng", job.last_error)

        self.render.state = "pending"
        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(job.state, RENDERING)
        self.assertEqual(job.render_token, "token-1")
        self.assertEqual(job.step_attempts, 1)
        self.assertEqual(job.step_key, "render")
        self.assertIsNone(job.next_attempt_at)
        self.assertIsNone(job.last_error)

    def test_render_failures_stop_after_the_attempt_limit(self):
        self.seed(RENDERING)
        self.render.state = "failed"
        self.settings = DispatcherSettings(
            repo="acme/marketing-code",
            interval_seconds=INTERVAL,
            state_db=self.db,
            packages_root=str(self.packages),
            max_step_attempts=2,
        )
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.step_attempts, 1)
        self.assertIsNone(job.render_token)
        self.assertEqual(job.next_attempt_at, NOW + 60)

        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(job.step_attempts, 1)
        self.assertEqual(job.step_key, "render")

        self.tick(dispatcher, 120)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.step_attempts, 2)
        self.assertIsNone(job.render_token)
        self.assertIn("đã thử 2 lần; cần người xử lý", job.last_error)

        # Thẻ đã bị đánh 🔴 nên không còn trong danh sách Ready của GitHub thật.
        self.cards.cards = []
        for offset in (180, 240, 300):
            self.tick(dispatcher, offset)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(
            sum(
                "cần người xử lý" in (comment or "")
                for comment in self.updater.comments()
            ),
            1,
        )
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)

    def test_voice_too_long_returns_to_text_done_with_a_revision_hint(self):
        self.write_script()
        self.seed(RENDERING)
        self.approvals.requests["script-1"] = {
            "kind": "script",
            "content_id": CONTENT_ID,
            "state": "pending",
            "hash": "sha256:" + "a" * 64,
        }
        self.render = TooLongRenderStep(total_s=72.5, limit_s=60.0)
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, TEXT_DONE)
        expected = (
            "Giọng thật 72.5 giây > 60 giây; cần viết lại kịch bản ngắn hơn"
        )
        self.assertEqual(job.reason, expected)
        self.assertEqual(self.render.resets, 1)
        self.assertEqual(self.render.start_calls, 0)
        self.assertEqual(job.step_attempts, 0)
        self.assertEqual(self.approvals.requests["script-1"]["state"], "expired")
        self.assertIn(expected, self.updater.comments())

        # Nhịp sau: bước chữ nhận ghi chú và viết kịch bản mới, không sửa bản đã duyệt.
        (self.packages / CONTENT_ID / "script.yaml").write_text(
            "version: 2\n", encoding="utf-8"
        )
        rewritten_digest = package.collect_file_hashes(
            str(self.packages), CONTENT_ID, ["script.yaml"]
        )["script.yaml"]
        self.text = FakeTextStep(script_hash=rewritten_digest)
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 60)
        self.assertEqual(self.text.revision_hints, [expected])
        rewritten = self.store.get(CONTENT_ID)
        self.assertEqual(rewritten.state, TEXT_DONE)
        self.assertEqual(rewritten.script_hash, rewritten_digest)
        self.assertIsNone(rewritten.reason)

        # Duyệt bản mới rồi giọng thật vẫn quá dài: quay lại text_done đúng một lần,
        # không lặp dựng trong rendering.
        self.tick(dispatcher, 120)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        self.approvals.decide("script", CONTENT_ID, "approved")
        self.tick(dispatcher, 180)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)
        self.assertEqual(self.render.start_calls, 1)

        self.tick(dispatcher, 240)
        again = self.store.get(CONTENT_ID)
        self.assertEqual(again.state, TEXT_DONE)
        self.assertEqual(again.reason, expected)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(again.step_attempts, 0)

    def test_render_status_script_changed_resets_to_text_done_with_the_new_digest(self):
        digest = self.write_script("version: 1\n")
        self.seed(RENDERING)
        self.render = ScriptChangedRenderStep()
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertEqual(job.script_hash, digest)
        self.assertEqual(self.render.resets, 1)
        self.assertEqual(self.render.start_calls, 0)

    def test_failed_render_start_backs_off_between_attempts(self):
        self.seed(RENDERING)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW,
                render_token=None,
                render_requested_at=None,
            )
        )
        self.render.start_error = StepError("thiếu composition.html")
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        self.assertEqual(self.render.start_calls, 1)
        self.assertEqual(self.store.get(CONTENT_ID).step_attempts, 1)

        self.tick(dispatcher, 60)
        self.assertEqual(self.render.start_calls, 2)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.step_attempts, 2)
        self.assertEqual(job.next_attempt_at, NOW + 180)

        self.tick(dispatcher, 120)
        self.assertEqual(self.render.start_calls, 2)

        self.tick(dispatcher, 180)
        self.assertEqual(self.render.start_calls, 3)

    def test_pending_render_keeps_the_job_healthy(self):
        self.seed(RENDERING)
        self.render.state = "pending"
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, RENDERING)
        self.assertEqual(job.render_token, "token-1")
        self.assertIsNone(job.last_error)
        self.assertEqual(self.render.start_calls, 0)
        self.assertNotIn("tt:bi-chan", self.updater.statuses())
        self.assertNotIn("🔴", " ".join(self.updater.comments()))

    def test_failed_render_does_not_block_another_jobs_text_step(self):
        self.seed(RENDERING)
        self.seed(NEW, content_id=OTHER_CONTENT_ID, card_number=8)
        self.cards.cards = [
            card(number=7),
            card(number=8, content_id=OTHER_CONTENT_ID),
        ]
        self.render.state = "failed"
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        self.assertEqual(self.text.calls, 1)
        self.assertEqual(self.store.get(OTHER_CONTENT_ID).state, TEXT_DONE)
        self.assertEqual(self.render.start_calls, 0)
        failed = self.store.get(CONTENT_ID)
        self.assertEqual(failed.state, RENDERING)
        self.assertIsNone(failed.render_token)
        self.assertIn("dựng", failed.last_error)

    def test_pending_render_does_not_block_another_jobs_text_step(self):
        self.seed(RENDERING)
        self.seed(NEW, content_id=OTHER_CONTENT_ID, card_number=8)
        self.cards.cards = [
            card(number=7),
            card(number=8, content_id=OTHER_CONTENT_ID),
        ]
        self.render.state = "pending"
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        self.assertEqual(self.text.calls, 1)
        self.assertEqual(self.store.get(OTHER_CONTENT_ID).state, TEXT_DONE)
        self.assertEqual(self.render.start_calls, 0)
        pending = self.store.get(CONTENT_ID)
        self.assertEqual(pending.state, RENDERING)
        self.assertEqual(pending.render_token, "token-1")
        self.assertIsNone(pending.last_error)

    def test_failed_render_start_does_not_block_another_jobs_text_step(self):
        self.seed(RENDERING)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW,
                render_token=None,
                render_requested_at=None,
            )
        )
        self.seed(NEW, content_id=OTHER_CONTENT_ID, card_number=8)
        self.cards.cards = [
            card(number=7),
            card(number=8, content_id=OTHER_CONTENT_ID),
        ]
        self.render.start_error = StepError("thiếu composition.html")
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        self.assertEqual(self.text.calls, 1)
        self.assertEqual(self.store.get(OTHER_CONTENT_ID).state, TEXT_DONE)
        failed = self.store.get(CONTENT_ID)
        self.assertEqual(failed.state, RENDERING)
        self.assertIn("ghi yêu cầu dựng", failed.last_error)

    def test_rendered_job_with_a_changed_script_is_not_packaged(self):
        self.seed(RENDERED)
        changed = "sha256:" + "c" * 64
        dispatcher = self.dispatcher(script_digest_of=lambda content_id: changed)

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.package_step.calls, 0)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertEqual(job.script_hash, changed)
        self.assertIsNone(job.package_hash)
        self.assertEqual(self.render.resets, 1)
        self.assertTrue(
            any("sau khi dựng" in (c or "") for c in self.updater.comments())
        )

    def test_packaged_job_with_a_changed_script_is_not_posted(self):
        self.seed(PACKAGED)
        changed = "sha256:" + "c" * 64
        dispatcher = self.dispatcher(script_digest_of=lambda content_id: changed)

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(self.approvals.package_posts, 0)
        self.assertEqual(job.state, TEXT_DONE)
        self.assertIsNone(job.package_request)
        self.assertEqual(job.script_hash, changed)

    def test_package_approval_with_a_changed_script_is_not_queued(self):
        self.seed(PACKAGE_REVIEW)
        job = self.store.get(CONTENT_ID)
        self.approvals.requests["package-1"] = {
            "kind": "package",
            "content_id": CONTENT_ID,
            "state": "approved",
            "hash": job.package_hash,
        }
        changed = "sha256:" + "c" * 64
        dispatcher = self.dispatcher(script_digest_of=lambda content_id: changed)

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertNotEqual(job.state, QUEUED)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertEqual(job.script_hash, changed)
        self.assertIsNone(job.package_request)

    def test_stalled_render_times_out_once_without_a_new_request(self):
        self.seed(RENDERING)
        self.render.state = "pending"
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        self.tick(dispatcher, 3600)
        self.assertIsNone(self.store.get(CONTENT_ID).last_error)

        self.tick(dispatcher, 3661)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, RENDERING)
        self.assertEqual(job.render_token, "token-1")
        self.assertEqual(
            job.last_error, "video-factory chưa trả kết quả sau 61 phút"
        )
        self.assertEqual(self.render.start_calls, 0)

        self.tick(dispatcher, 3721)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(
            job.last_error, "video-factory chưa trả kết quả sau 61 phút"
        )
        self.assertEqual(
            sum(
                "chưa trả kết quả" in comment
                for comment in self.updater.comments()
            ),
            1,
        )
        self.assertEqual(self.render.start_calls, 0)

    def test_late_render_result_clears_the_timeout_error(self):
        self.seed(RENDERING)
        self.render.state = "pending"
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        self.tick(dispatcher, 3601)
        self.assertIsNotNone(self.store.get(CONTENT_ID).last_error)

        self.render.state = "done"
        self.tick(dispatcher, 3661)

        job = self.store.get(CONTENT_ID)
        self.assertIsNone(job.last_error)
        self.assertEqual(job.state, PACKAGED)

    def test_package_step_takes_the_fingerprint_after_running(self):
        write_package(self.packages)
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.seed(RENDERED)
        order = []

        class CheckingPackage(FakePackageStep):
            def run(self, content_id, now):
                order.append("run")
                return super().run(content_id, now)

        step = CheckingPackage(package_hash=current)
        dispatcher = self.dispatcher(package_step=step)
        original = package.current_hash_of

        def counting(content_id, root=None):
            order.append("hash")
            return original(content_id, root)

        with mock.patch.object(
            dispatcher, "_package_fingerprint", side_effect=lambda c: "fp-after"
        ), mock.patch.object(package, "current_hash_of", side_effect=counting):
            self.tick(dispatcher)

        # Bước thật ghi manifest + file kết quả, nên fingerprint phải chụp sau khi
        # chạy và hash được đọc lại giữa hai lần chụp.
        self.assertEqual(order, ["run", "hash"])
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGED)
        self.assertEqual(job.package_hash, current)
        self.assertEqual(job.package_fingerprint, "fp-after")

    def test_package_step_does_not_pin_a_fingerprint_that_moved_while_hashing(self):
        write_package(self.packages)
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.seed(RENDERED)
        step = FakePackageStep(package_hash=current)
        dispatcher = self.dispatcher(package_step=step)
        fingerprints = iter(["fp-first", "fp-moved"])

        with mock.patch.object(
            dispatcher,
            "_package_fingerprint",
            side_effect=lambda content_id: next(fingerprints),
        ):
            self.tick(dispatcher)

        # File đổi trong lúc tính hash: không ghim cặp (hash, fingerprint).
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGED)
        self.assertIsNone(job.package_fingerprint)

    def test_post_package_refreshes_the_fingerprint_when_the_hash_is_unchanged(self):
        write_package(self.packages)
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.seed(PACKAGED)
        self.store.update(
            CONTENT_ID,
            expected_state=PACKAGED,
            now=NOW,
            package_hash=current,
        )
        dispatcher = self.dispatcher()

        with mock.patch.object(
            dispatcher, "_package_fingerprint", side_effect=lambda c: "fp-fresh"
        ):
            self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_hash, current)
        self.assertEqual(job.package_fingerprint, "fp-fresh")

    def test_post_package_takes_the_fingerprint_before_reading_the_hash(self):
        self.seed(PACKAGED)
        write_package(self.packages)
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertNotEqual(current, self.store.get(CONTENT_ID).package_hash)
        dispatcher = self.dispatcher()
        fingerprints = iter(["fp-before", "fp-after"])

        with mock.patch.object(
            dispatcher,
            "_package_fingerprint",
            side_effect=lambda content_id: next(fingerprints),
        ):
            self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_hash, current)
        self.assertEqual(job.package_fingerprint, "fp-before")

    def test_package_error_keeps_rendered_and_retries_next_tick(self):
        self.seed(RENDERED)
        self.package_step.fail_times = 1
        dispatcher = self.dispatcher()

        self.tick(dispatcher)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERED)
        self.assertIn("đóng gói", self.store.get(CONTENT_ID).last_error)

        self.tick(dispatcher, 60)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGED)
        self.assertEqual(self.package_step.calls, 2)

    def test_card_error_hides_paths_urls_and_tokens(self):
        class LeakyText(FakeTextStep):
            def run(self, card, brief, now):
                raise RuntimeError(
                    "không đọc được /data/packages/vn-0001/script.yaml"
                    " từ https://internal.example/api?token=abc123"
                    " với unit-test-token-0123456789abcdef"
                    " " + "lỗi nội bộ " * 60
                )

        self.text = LeakyText()
        dispatcher = self.dispatcher()
        with self.assertLogs("dispatcher", level="DEBUG") as logs:
            self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        comment = " ".join(self.updater.comments())
        for text in (job.last_error or "", comment):
            self.assertNotIn("/data/packages", text)
            self.assertNotIn("https://", text)
            self.assertNotIn("unit-test-token-0123456789abcdef", text)
        self.assertLessEqual(len(comment), 220)
        self.assertIn("bước chữ", comment)
        self.assertIn("RuntimeError", comment)

        logged = " ".join(logs.output)
        self.assertIn("RuntimeError", logged)
        self.assertNotIn("https://internal.example", logged)
        self.assertNotIn("unit-test-token-0123456789abcdef", logged)

    def test_card_content_id_change_blocks_the_text_step(self):
        self.seed(NEW)
        self.cards.cards = [card(number=7, content_id=OTHER_CONTENT_ID)]
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, NEW)
        self.assertIsNone(job.script_hash)
        self.assertEqual(self.text.calls, 0)
        self.assertIsNotNone(job.last_error)
        self.assertIn("content_id", job.last_error)
        self.assertIn("🔴", " ".join(self.updater.comments()))

    def test_queued_job_does_not_keep_a_stale_error_on_the_card(self):
        self.seed(PACKAGE_REVIEW)
        write_package(self.packages)
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=PACKAGE_REVIEW,
                now=NOW,
                package_hash=current,
            )
        )
        self.approvals.requests["package-1"] = {
            "kind": "package",
            "content_id": CONTENT_ID,
            "state": "pending",
            "hash": current,
        }
        self.store.set_error(CONTENT_ID, "🔴 lỗi cũ", NOW)
        self.approvals.decide("package", CONTENT_ID, "approved")
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, QUEUED)
        self.assertIsNone(job.last_error)
        self.assertEqual(self.updater.updates[-1]["status"], "tt:xong")
        self.assertNotIn("🔴", self.updater.updates[-1]["comment"] or "")

    def test_rejected_job_shows_its_reason_instead_of_a_stale_error(self):
        self.seed(SCRIPT_REVIEW)
        self.store.set_error(CONTENT_ID, "🔴 lỗi cũ", NOW)
        self.approvals.decide("script", CONTENT_ID, "rejected")
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, REJECTED)
        self.assertIsNone(job.last_error)
        self.assertEqual(self.updater.updates[-1]["status"], "tt:bi-chan")
        comment = self.updater.updates[-1]["comment"] or ""
        self.assertIn("từ chối kịch bản", comment)
        self.assertNotIn("🔴 lỗi cũ", comment)

    def test_a_valid_package_request_clears_a_stale_error(self):
        self.seed(PACKAGE_REVIEW)
        write_package(self.packages)
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=PACKAGE_REVIEW,
                now=NOW,
                package_hash=current,
            )
        )
        self.approvals.requests["package-1"] = {
            "kind": "package",
            "content_id": CONTENT_ID,
            "state": "pending",
            "hash": current,
        }
        self.store.set_error(CONTENT_ID, "kiểm tra gói: lỗi cũ", NOW)
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertIsNone(job.last_error)
        self.assertEqual(job.step_attempts, 0)

    def test_closed_card_rejects_the_job_without_more_steps(self):
        self.seed(NEW)
        self.cards.cards = [
            ContentCard(
                number=7,
                title="Viết kịch bản VN",
                body=card().body,
                labels=(),
                closed=True,
            )
        ]
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, REJECTED)
        self.assertEqual(job.reason, "Thẻ đã đóng")
        self.assertEqual(self.text.calls, 0)
        self.assertEqual(self.render.start_calls, 0)
        self.assertEqual(self.package_step.calls, 0)

    def test_closed_card_before_package_review_creates_no_publish_job(self):
        self.seed(PACKAGE_REVIEW)
        self.approvals.decide("package", CONTENT_ID, "approved")
        self.cards.cards = [
            ContentCard(
                number=7,
                title="Viết kịch bản VN",
                body=card().body,
                labels=(),
                closed=True,
            )
        ]
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, REJECTED)
        self.assertEqual(job.reason, "Thẻ đã đóng")
        self.assertNotEqual(self.store.get(CONTENT_ID).state, QUEUED)

    def test_card_problem_is_retried_after_a_failed_card_update(self):
        class FlakyUpdater(FakeCardUpdater):
            def __init__(self):
                super().__init__()
                self.fail_next = True

            def update(self, card, *, status, comment=None):
                if self.fail_next:
                    self.fail_next = False
                    raise RuntimeError("github tạm lỗi")
                super().update(card, status=status, comment=comment)

        self.updater = FlakyUpdater()
        self.cards.cards = [
            ContentCard(
                number=7,
                title="x",
                body="không có brief",
                labels=("tt:ready",),
            )
        ]
        dispatcher = self.dispatcher()

        self.tick(dispatcher)
        self.assertIsNone(self.store.card_problem(7))

        self.tick(dispatcher, 60)
        self.assertIsNotNone(self.store.card_problem(7))
        self.assertIn("brief", self.store.card_problem(7))
        self.assertTrue(
            any("brief" in (comment or "") for comment in self.updater.comments())
        )

    def test_duplicate_content_id_on_another_card_does_not_create_a_job(self):
        second = card(number=8)
        self.cards.cards = [card(), second]
        dispatcher = self.dispatcher()

        self.tick(dispatcher)

        self.assertEqual(len(self.store.list_jobs()), 1)
        self.assertTrue(
            any(
                update["number"] == 8 and update["status"] == "tt:bi-chan"
                for update in self.updater.updates
            )
        )

    def test_thread_executor_runs_step_without_sqlite_thread_error(self):
        dispatcher = self.dispatcher(executor=ThreadExecutor())

        dispatcher.tick(NOW)

        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            job = self.store.get(CONTENT_ID)
            if job is not None and job.state == TEXT_DONE and not dispatcher._busy:
                break
            time.sleep(0.01)
        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)
        self.assertEqual(self.text.calls, 1)
        self.assertFalse(dispatcher._busy)

    def test_close_waits_for_the_running_step_then_closes_the_store(self):
        started = threading.Event()

        class SlowText(FakeTextStep):
            def run(self, card, brief, now):
                started.set()
                time.sleep(0.1)
                return super().run(card, brief, now)

        self.text = SlowText()
        dispatcher = self.dispatcher(executor=ThreadExecutor())
        reader = DispatcherStore(self.db)
        self.addCleanup(reader.close)

        dispatcher.tick(NOW)
        self.assertTrue(started.wait(2))
        dispatcher.close()

        self.assertEqual(reader.get(CONTENT_ID).state, TEXT_DONE)
        with self.assertRaises(sqlite3.ProgrammingError):
            self.store.get(CONTENT_ID)

    def test_close_leaves_the_store_open_when_the_step_is_still_running(self):
        class StuckExecutor:
            finished = False

            def submit(self, function):
                return None

            def join(self, timeout=None):
                return self.finished

        self.seed(NEW)
        executor = StuckExecutor()
        dispatcher = self.dispatcher(executor=executor, close_timeout=0.01)
        dispatcher.tick(NOW)
        self.assertTrue(dispatcher._busy)

        with self.assertLogs("dispatcher", level="WARNING"):
            dispatcher.close()
        self.assertEqual(self.store.get(CONTENT_ID).state, NEW)

        dispatcher._busy = False
        executor.finished = True
        dispatcher.close()
        with self.assertRaises(sqlite3.ProgrammingError):
            self.store.get(CONTENT_ID)

    def test_restart_does_not_duplicate_card_comments(self):
        self.text.fail_times = 100
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.assertEqual(
            sum("bước chữ" in (c or "") for c in self.updater.comments()), 1
        )
        dispatcher.close()

        store = DispatcherStore(self.db)
        self.addCleanup(store.close)
        updater = FakeCardUpdater()
        restarted = Dispatcher(
            self.settings,
            store,
            cards=self.cards,
            updater=updater,
            text=self.text,
            render=self.render,
            package_step=self.package_step,
            approvals=self.approvals,
        )

        self.tick(restarted, 60)

        self.assertEqual(updater.comments(), [])
        self.assertEqual(store.get(CONTENT_ID).step_attempts, 2)

    def test_stop_flag_prevents_later_jobs_from_running(self):
        dispatcher = self.dispatcher()
        dispatcher._stopping = True

        self.assertEqual(self.tick(dispatcher), [])
        self.assertEqual(self.text.calls, 0)

    def test_stop_set_during_a_failed_step_leaves_later_jobs_untouched(self):
        self.seed(NEW)
        self.seed(NEW, content_id=OTHER_CONTENT_ID, card_number=8)
        self.cards.cards = [
            card(number=7),
            card(number=8, content_id=OTHER_CONTENT_ID),
        ]
        dispatcher = self.dispatcher()
        original_run = self.text.run

        def stop_and_fail(card, brief, now):
            self.text.calls += 1
            dispatcher._stopping = True
            raise RuntimeError("boom")

        self.text.run = stop_and_fail
        self.addCleanup(setattr, self.text, "run", original_run)

        self.tick(dispatcher)

        self.assertEqual(self.store.get(CONTENT_ID).state, NEW)
        self.assertEqual(self.store.get(OTHER_CONTENT_ID).state, NEW)
        self.assertEqual(self.text.calls, 1)

    def test_background_tick_logs_and_recovers_from_an_unexpected_error(self):
        class FlakyStore(DispatcherStore):
            fail = False

            def active_jobs(self):
                if self.fail:
                    raise RuntimeError("boom https://internal.example/token=secret")
                return super().active_jobs()

        store = FlakyStore(self.db)
        self.addCleanup(store.close)
        store.fail = True
        dispatcher = Dispatcher(
            self.settings,
            store,
            cards=self.cards,
            updater=self.updater,
            text=self.text,
            render=self.render,
            package_step=self.package_step,
            approvals=self.approvals,
            executor=ThreadExecutor(),
        )

        with self.assertLogs("dispatcher", level="ERROR") as captured:
            dispatcher.tick(NOW)
            deadline = time.monotonic() + 2
            while dispatcher._busy and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(dispatcher._busy)

        self.assertEqual(len(captured.records), 1)
        message = captured.output[0]
        self.assertIn("RuntimeError", message)
        self.assertNotIn("internal.example", message)
        self.assertNotIn("secret", message)

        store.fail = False
        dispatcher.tick(NOW + 60)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if (
                self.store.get(CONTENT_ID).state == TEXT_DONE
                and not dispatcher._busy
            ):
                break
            time.sleep(0.01)
        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)
        self.assertEqual(self.text.calls, 1)

    def test_interval_throttles_ticks(self):
        dispatcher = self.dispatcher()
        dispatcher.tick(NOW)
        calls = self.text.calls

        self.assertEqual(dispatcher.tick(NOW + 30), [])
        self.assertEqual(self.text.calls, calls)

        dispatcher.tick(NOW + 60)
        self.assertEqual(self.text.calls, calls)

    def test_seed_reaches_every_state(self):
        for index, state in enumerate(STATES):
            with self.subTest(state=state):
                content_id = f"vn-{index + 10:04d}"
                self.seed(
                    state, content_id=content_id, card_number=index + 10
                )
                self.assertEqual(self.store.get(content_id).state, state)

    def test_queued_and_rejected_are_terminal(self):
        for state in (QUEUED, REJECTED):
            with self.subTest(state=state):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                root = pathlib.Path(tmp.name)
                store = DispatcherStore(str(root / "db.sqlite"))
                self.addCleanup(store.close)
                store.create(content_id=CONTENT_ID, card_number=7, now=NOW)
                if state == QUEUED:
                    path = [TEXT_DONE, SCRIPT_REVIEW, RENDERING, RENDERED,
                            PACKAGED, PACKAGE_REVIEW, QUEUED]
                    previous = NEW
                    for target in path:
                        store.update(
                            CONTENT_ID,
                            expected_state=previous,
                            new_state=target,
                            now=NOW,
                        )
                        previous = target
                else:
                    store.update(
                        CONTENT_ID,
                        expected_state=NEW,
                        new_state=REJECTED,
                        now=NOW,
                        reason="từ chối",
                    )
                text = FakeTextStep()
                approvals = FakeApprovals()
                dispatcher = Dispatcher(
                    DispatcherSettings(
                        repo="acme/marketing-code",
                        interval_seconds=INTERVAL,
                        state_db=str(root / "db.sqlite"),
                    ),
                    store,
                    cards=FakeCardSource(),
                    updater=FakeCardUpdater(),
                    text=text,
                    render=FakeRenderStep(),
                    package_step=FakePackageStep(),
                    approvals=approvals,
                )
                dispatcher.tick(NOW)
                self.assertEqual(text.calls, 0)
                self.assertEqual(approvals.script_posts, 0)
                self.assertEqual(approvals.package_posts, 0)

    def test_targets_change_keeps_old_behaviour_when_the_channel_cannot_pin(self):
        # Kênh duyệt cũ không có ``pinned_targets``: chỉ so hash, không chặn job.
        write_package(self.packages)
        self.package_step.package_hash = package.current_hash_of(
            CONTENT_ID, str(self.packages)
        )
        self.assertFalse(hasattr(self.approvals, "pinned_targets"))
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.approvals.decide("script", CONTENT_ID, "approved")
        self.tick(dispatcher, 120)
        self.render.state = "done"
        self.tick(dispatcher, 180)
        self.tick(dispatcher, 240)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        request = job.package_request

        write_package(self.packages, targets=("telegram-main", "telegram-vn"))
        self.tick(dispatcher, 300)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_request, request)
        self.assertEqual(self.approvals.package_posts, 1)


class ApprovalsIntegrationTest(BaseDispatcherTest):
    def setUp(self):
        super().setUp()
        self.queue_path = str(self.root / "ops.db")
        self.queue = OpsQueue(self.queue_path)
        self.addCleanup(self.queue.close)
        write_package(self.packages)
        self.resend_dir = self.root / "approval-requests"
        self.resend_dir.mkdir()
        self.telegram = FakeTelegram()
        self.approval_store = ApprovalStore(str(self.root / "approvals.db"))
        self.addCleanup(self.approval_store.close)
        self.approval_settings = ApprovalSettings(
            chat_id=CHAT_ID,
            message_thread_id=THREAD_ID,
            owner_id=OWNER,
            target_queues={"telegram-main": self.queue_path},
            state_db=str(self.root / "approvals.db"),
        )
        self.service = ApprovalService(
            self.approval_settings,
            self.approval_store,
            {"telegram-main": self.queue},
            bot_token=TOKEN,
            transport=self.telegram,
            packages_root=str(self.packages),
            clock=lambda: NOW,
            resend_dir=str(self.resend_dir),
            job_state_reader=self.job_state_reader,
        )
        self.approvals = TelegramApprovalChannel(self.service)
        self.text = FakeTextStep(
            script_hash=package.current_hash_of(CONTENT_ID, str(self.packages))
        )
        self.package_step = FakePackageStep(
            package_hash=package.current_hash_of(CONTENT_ID, str(self.packages))
        )

    def job_state_reader(self, content_id):
        job = self.store.get(content_id)
        if job is None:
            return None
        return DispatcherJobView(
            job.state, job.script_request, job.package_request
        )

    def press(self, request, *, action=ACTION_APPROVE, update_id=1, from_id=OWNER,
              message_id=None):
        data = (
            callback_data(action, request.kind, request.short_id)
        )
        self.telegram.updates.append(
            callback_update(
                update_id,
                data,
                from_id=from_id,
                message_id=request.message_id if message_id is None else message_id,
            )
        )
        return self.service.tick(NOW)

    def latest(self, kind):
        request = self.approval_store.latest_request(kind, CONTENT_ID)
        self.assertIsNotNone(request)
        return request

    def sent_messages(self):
        return [
            call
            for call in self.telegram.calls
            if call["method"] == "sendMessage"
            and "reply_markup" in call["body"]
        ]

    def test_script_request_pins_the_digest_and_reuses_only_a_pending_match(self):
        digest = "sha256:" + "d" * 64
        other = "sha256:" + "e" * 64

        first = self.approvals.post_script(CONTENT_ID, "Duyệt kịch bản", digest, NOW)
        request = self.approval_store.get_request(first)
        self.assertIsNotNone(request)
        self.assertEqual(request.kind, "script")
        self.assertEqual(request.pinned_hash, digest)
        sent = len(self.sent_messages())

        self.assertEqual(
            self.approvals.post_script(CONTENT_ID, "Duyệt kịch bản", digest, NOW),
            first,
        )
        self.assertEqual(len(self.sent_messages()), sent)

        self.approval_store.decide(first, "approved", OWNER, NOW)
        after_decision = self.approvals.post_script(
            CONTENT_ID, "Duyệt kịch bản", digest, NOW
        )
        self.assertNotEqual(after_decision, first)
        self.assertEqual(
            self.approval_store.get_request(after_decision).state, "pending"
        )
        self.assertEqual(len(self.sent_messages()), sent + 1)

        changed = self.approvals.post_script(CONTENT_ID, "Duyệt kịch bản", other, NOW)
        self.assertNotEqual(changed, after_decision)
        self.assertEqual(self.approval_store.get_request(changed).pinned_hash, other)
        self.assertEqual(len(self.sent_messages()), sent + 2)

        self.assertEqual(
            self.approvals.post_script(CONTENT_ID, "Duyệt kịch bản", other, NOW),
            changed,
        )
        self.assertEqual(len(self.sent_messages()), sent + 2)

    def test_text_only_package_request_is_reused_without_a_video(self):
        (self.packages / CONTENT_ID / "video.mp4").unlink()
        write_package(self.packages, include_video=False)
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertIsNotNone(current)
        sent = len(self.sent_messages())

        first = self.approvals.post_package(CONTENT_ID, current, NOW)
        second = self.approvals.post_package(CONTENT_ID, current, NOW)

        self.assertEqual(first, second)
        self.assertEqual(len(self.sent_messages()), sent + 1)
        request = self.approval_store.get_request(first)
        self.assertIsNone(request.video_message_id)
        self.assertEqual(request.state, "pending")
        self.assertFalse(
            [call for call in self.telegram.calls if call["method"] == "sendVideo"]
        )

    def test_replacement_request_expires_an_old_pending_request_without_video(self):
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertIsNotNone(current)
        self.approval_store.create_request(
            short_id="oldvid001",
            kind="package",
            content_id=CONTENT_ID,
            created_at=NOW - 10,
            package_hash=current,
            targets=("telegram-main",),
        )
        self.approval_store.set_message_id("oldvid001", "55")
        old = self.approval_store.get_request("oldvid001")
        sent = len(self.sent_messages())

        new_id = self.approvals.post_package(CONTENT_ID, current, NOW)

        self.assertNotEqual(new_id, "oldvid001")
        self.assertEqual(
            self.approval_store.get_request("oldvid001").state, "expired"
        )
        new = self.approval_store.get_request(new_id)
        self.assertEqual(new.state, "pending")
        self.assertIsNotNone(new.video_message_id)
        self.assertEqual(len(self.sent_messages()), sent + 1)

        self.press(old, update_id=1)
        self.assertIn(
            "được thay bằng yêu cầu mới", self.telegram.answers[-1]["text"]
        )
        self.assertEqual(self.queue.list_jobs(), [])

    def test_recreated_state_db_does_not_advance_on_another_lifecycles_approval(self):
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        old_request = self.latest("script")
        self.press(old_request, update_id=1)
        self.tick(dispatcher, 120)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)

        # DB trạng thái bị tạo lại: mất job; DB duyệt vẫn còn yêu cầu đã ✅ cũ.
        dispatcher.close()
        for suffix in ("", "-wal", "-shm"):
            pathlib.Path(self.db + suffix).unlink(missing_ok=True)
        self.store = DispatcherStore(self.db)
        self.addCleanup(self.store.close)
        dispatcher = self.dispatcher()
        starts = self.render.start_calls

        self.tick(dispatcher, 180)
        self.tick(dispatcher, 240)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertNotEqual(job.script_request, old_request.short_id)
        new_request = self.approval_store.get_request(job.script_request)
        self.assertEqual(new_request.state, "pending")
        self.assertEqual(new_request.pinned_hash, job.script_hash)

        # ✅ khác cùng content_id (post tay ở vòng đời khác) không được tiến job.
        self.approval_store.create_request(
            short_id="manual-approve",
            kind="script",
            content_id=CONTENT_ID,
            created_at=NOW + 400,
            package_hash=job.script_hash,
        )
        self.approval_store.decide("manual-approve", "approved", OWNER, NOW + 400)
        self.approval_store.set_message_id("manual-approve", "999")
        self.tick(dispatcher, 300)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        self.assertEqual(self.render.start_calls, starts)
        self.assertEqual(self.queue.list_jobs(), [])

    def _reach_script_review_with_script(self):
        script_path = self.packages / CONTENT_ID / "script.yaml"
        script_path.write_text(
            "version: 1\nvideo:\n  hook: Hook đầu\n", encoding="utf-8"
        )
        digest = package.collect_file_hashes(
            str(self.packages), CONTENT_ID, ["script.yaml"]
        )["script.yaml"]
        self.text = FakeTextStep(script_hash=digest)
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        return dispatcher

    def test_concurrent_service_and_dispatcher_ticks_keep_the_decision(self):
        self._reach_script_review_with_script()
        request = self.latest("script")
        self.telegram.updates.append(
            callback_update(
                9,
                callback_data(ACTION_APPROVE, request.kind, request.short_id),
                message_id=request.message_id,
            )
        )
        dispatcher = self.dispatcher(executor=ThreadExecutor())
        errors = []

        def approval_loop():
            try:
                for _ in range(20):
                    self.service.tick(NOW)
                    time.sleep(0.001)
            except Exception as exc:  # pragma: no cover - chỉ lỗi SQLite mới vào đây
                errors.append(exc)

        thread = threading.Thread(target=approval_loop)
        thread.start()
        dispatcher.tick(NOW + 120)
        deadline = time.monotonic() + 2
        while dispatcher._busy and time.monotonic() < deadline:
            time.sleep(0.005)
        thread.join()

        self.assertEqual(errors, [])
        self.assertEqual(
            self.approval_store.get_request(request.short_id).state, "approved"
        )
        if self.store.get(CONTENT_ID).state != RENDERING:
            dispatcher.tick(NOW + 180)
            deadline = time.monotonic() + 2
            while dispatcher._busy and time.monotonic() < deadline:
                time.sleep(0.005)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)
        self.assertEqual(self.render.start_calls, 1)

    def test_recreated_approvals_db_posts_one_new_script_request(self):
        dispatcher = self._reach_script_review_with_script()
        old = self.latest("script")
        sent = len(self.sent_messages())

        self.approval_store.close()
        for suffix in ("", "-wal", "-shm"):
            pathlib.Path(str(self.root / "approvals.db") + suffix).unlink(
                missing_ok=True
            )
        self.approval_store = ApprovalStore(str(self.root / "approvals.db"))
        self.addCleanup(self.approval_store.close)
        self.service = ApprovalService(
            self.approval_settings,
            self.approval_store,
            {"telegram-main": self.queue},
            bot_token=TOKEN,
            transport=self.telegram,
            packages_root=str(self.packages),
            clock=lambda: NOW,
        )
        self.approvals = TelegramApprovalChannel(self.service)
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 120)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertNotEqual(job.script_request, old.short_id)
        new = self.approval_store.get_request(job.script_request)
        self.assertEqual(new.state, "pending")
        self.assertEqual(new.pinned_hash, job.script_hash)
        self.assertEqual(len(self.sent_messages()), sent + 1)

        self.tick(dispatcher, 180)
        self.tick(dispatcher, 240)
        self.assertEqual(len(self.sent_messages()), sent + 1)
        self.assertEqual(self.store.get(CONTENT_ID).script_request, job.script_request)

    def test_expired_script_request_posts_a_new_one(self):
        dispatcher = self._reach_script_review_with_script()
        first = self.latest("script")
        sent = len(self.sent_messages())
        self.service.expire(first.short_id)

        self.tick(dispatcher, 120)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        second = self.approval_store.get_request(job.script_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, job.script_hash)
        self.assertEqual(len(self.sent_messages()), sent + 1)

        self.tick(dispatcher, 180)
        self.assertEqual(len(self.sent_messages()), sent + 1)

    def test_director_resend_reposts_the_script_with_the_director_comment(self):
        dispatcher = self._reach_script_review_with_script()
        first = self.latest("script")
        sent = len(self.sent_messages())
        request = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW)

        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, request, timeout=1.0
            ).ok
        )
        self.tick(dispatcher, 120)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        second = self.approval_store.get_request(job.script_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, job.script_hash)
        self.assertEqual(len(self.sent_messages()), sent + 1)
        self.assertIn(
            "Gửi lại yêu cầu duyệt theo yêu cầu của Giám đốc.",
            self.updater.comments(),
        )

    def test_resend_is_refused_when_the_script_job_left_the_review_step(self):
        dispatcher = self._reach_script_review_with_script()
        first = self.latest("script")
        self.press(first)
        self.tick(dispatcher, 120)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)
        stale = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=first.pinned_hash,
            now=NOW + 120,
        )
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW + 120)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("chưa gửi lại", reply.error)
        self.assertEqual(
            self.approval_store.get_request(stale.short_id).state, "pending"
        )
        self.assertIsNone(
            self.approval_store.resend_requested_at(CONTENT_ID)
        )

    def test_resend_is_refused_when_the_script_job_points_to_another_request(self):
        self._reach_script_review_with_script()
        first = self.latest("script")
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.script_request, first.short_id)
        later = self.clock + 1
        newer = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=job.script_hash,
            now=later,
        )
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(later)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("chưa gửi lại", reply.error)
        self.assertEqual(
            self.approval_store.get_request(newer.short_id).state, "pending"
        )
        self.assertEqual(
            self.approval_store.get_request(first.short_id).state, "pending"
        )

    def test_job_state_reader_reads_the_request_ids_from_the_dispatcher_db(self):
        self.seed(SCRIPT_REVIEW)
        reader = dispatcher_job_reader(self.db)

        view = reader(CONTENT_ID)

        self.assertIsNotNone(view)
        self.assertEqual(view.state, SCRIPT_REVIEW)
        self.assertEqual(view.script_request, "script-1")
        self.assertIsNone(view.package_request)
        self.assertIsNone(reader("vn-9999"))
        missing = dispatcher_job_reader(str(self.root / "missing.db"))
        self.assertIsNone(missing(CONTENT_ID))

    def test_request_with_a_different_pinned_hash_does_not_advance(self):
        stale = "sha256:" + "d" * 64
        request = self.service.post_request(
            CONTENT_ID,
            kind=KIND_SCRIPT,
            summary="Duyệt kịch bản",
            pinned_hash=stale,
            now=NOW,
        )
        self.seed(SCRIPT_REVIEW)
        self.assertNotEqual(
            request.pinned_hash, self.store.get(CONTENT_ID).script_hash
        )
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=SCRIPT_REVIEW,
                now=NOW,
                script_request=request.short_id,
            )
        )
        self.press(request, update_id=1)
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 60)

        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        self.assertEqual(self.render.approve_calls, 0)
        self.assertEqual(self.render.start_calls, 0)

    def test_script_change_after_approval_posts_a_new_request(self):
        script_path = self.packages / CONTENT_ID / "script.yaml"
        script_path.write_text(
            "version: 1\nvideo:\n  hook: Hook đầu\n", encoding="utf-8"
        )
        current = {
            "value": package.collect_file_hashes(
                str(self.packages), CONTENT_ID, ["script.yaml"]
            )["script.yaml"]
        }
        self.text = FakeTextStep(script_hash=current["value"])
        dispatcher = self.dispatcher(
            script_digest_of=lambda content_id: current["value"]
        )

        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        first = self.latest("script")
        self.assertEqual(first.pinned_hash, current["value"])
        self.press(first, update_id=1)

        script_path.write_text(
            "version: 1\nvideo:\n  hook: Hook đổi sau duyệt\n", encoding="utf-8"
        )
        current["value"] = package.collect_file_hashes(
            str(self.packages), CONTENT_ID, ["script.yaml"]
        )["script.yaml"]
        self.tick(dispatcher, 120)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, SCRIPT_REVIEW)
        self.assertEqual(job.script_hash, current["value"])
        self.assertIsNone(job.last_error)
        self.assertEqual(self.render.start_calls, 0)
        self.assertTrue(
            any(
                "không còn hiệu lực" in comment
                for comment in self.updater.comments()
            )
        )
        second = self.approval_store.get_request(job.script_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, current["value"])
        self.assertIn("Hook đổi sau duyệt", job.script_summary or "")
        footer = "Bấm ✅ để dựng video hoặc ❌ để từ chối."
        self.assertEqual(self.sent_messages()[-1]["body"]["text"].count(footer), 1)
        sent = len(self.sent_messages())

        self.tick(dispatcher, 180)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        self.assertEqual(len(self.sent_messages()), sent)
        self.assertEqual(self.render.start_calls, 0)

        self.tick(dispatcher, 240)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)
        self.assertEqual(self.render.start_calls, 0)

        self.press(second, update_id=2)
        self.tick(dispatcher, 300)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)
        self.assertEqual(self.render.start_calls, 1)

    def _reach_package_review(self):
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.press(self.latest("script"), update_id=1)
        self.tick(dispatcher, 120)
        self.render.state = "done"
        self.tick(dispatcher, 180)
        self.tick(dispatcher, 240)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)
        return dispatcher

    def test_old_package_button_cannot_queue_after_the_card_closes(self):
        dispatcher = self._reach_package_review()
        request = self.latest("package")
        self.cards.cards = [
            ContentCard(
                number=7,
                title="Viết kịch bản VN",
                body=card().body,
                labels=(),
                closed=True,
            )
        ]

        self.tick(dispatcher, 300)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, REJECTED)
        self.assertEqual(job.reason, "Thẻ đã đóng")
        self.assertEqual(
            self.approval_store.get_request(request.short_id).state, "expired"
        )

        self.press(request, update_id=2)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn(
            "được thay bằng yêu cầu mới", self.telegram.answers[-1]["text"]
        )
        self.assertEqual(self.store.get(CONTENT_ID).state, REJECTED)

    def test_unchanged_package_is_not_rehashed_every_tick(self):
        dispatcher = self._reach_package_review()
        original = package.current_hash_of
        calls = []

        def counting(content_id, root=None):
            calls.append(content_id)
            return original(content_id, root)

        with mock.patch.object(package, "current_hash_of", side_effect=counting):
            self.tick(dispatcher, 300)
            self.tick(dispatcher, 360)
        self.assertEqual(calls, [])
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)

        # Gói đổi: Dispatcher tính lại hash (T021 cũng tự tính khi ghim yêu cầu mới).
        write_package(self.packages, text="bản đổi sau khi chờ duyệt")
        with mock.patch.object(package, "current_hash_of", side_effect=counting):
            self.tick(dispatcher, 420)
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)

    def test_real_packaging_rewrite_is_hashed_once_then_cached(self):
        # Bước giả no-op cũ không tái hiện lỗi: bước thật ghi manifest.json và thêm
        # video.mp4, nên fingerprint chụp trước khi chạy không bao giờ khớp gói đã đóng.
        step = RewritingPackageStep(self.packages)
        dispatcher = self.dispatcher(package_step=step)
        original = package.current_hash_of
        calls = []

        def counting(content_id, root=None):
            calls.append(content_id)
            return original(content_id, root)

        with mock.patch.object(package, "current_hash_of", side_effect=counting):
            self.tick(dispatcher, 0)
            self.tick(dispatcher, 60)
            self.press(self.latest("script"), update_id=1)
            self.tick(dispatcher, 120)
            self.render.state = "done"
            self.tick(dispatcher, 180)
            # Đóng gói xong: đọc lại hash đúng một lần để xác minh cặp (hash, fingerprint).
            self.assertEqual(len(calls), 1)
            calls.clear()

            self.tick(dispatcher, 240)
            # Gửi yêu cầu duyệt: T021 tính hash một lần để ghim; lần kiểm ngay trước
            # upload dùng chính byte video đã đọc qua package_hash_with_bytes, không
            # đọc lại cả gói bằng current_hash_of (và không phải Dispatcher đọc mỗi nhịp).
            self.assertEqual(len(calls), 1)
            calls.clear()

            self.tick(dispatcher, 300)
            self.tick(dispatcher, 360)
            self.assertEqual(calls, [])
            self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)

            # Gói đổi thật sau khi chờ duyệt vẫn được phát hiện.
            write_package(self.packages, text="bản đổi sau khi chờ duyệt")
            self.tick(dispatcher, 420)
            self.assertGreaterEqual(len(calls), 1)

    def test_package_change_while_pending_expires_and_reposts(self):
        dispatcher = self._reach_package_review()
        first = self.latest("package")
        self.assertEqual(
            first.pinned_hash, self.store.get(CONTENT_ID).package_hash
        )

        write_package(self.packages, text="Bản gói đổi trong lúc chờ duyệt")
        new_hash = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertNotEqual(new_hash, self.store.get(CONTENT_ID).package_hash)
        self.tick(dispatcher, 300)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_hash, new_hash)
        self.assertEqual(
            self.approval_store.get_request(first.short_id).state, "expired"
        )
        second = self.approval_store.get_request(job.package_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, new_hash)
        self.assertTrue(
            any("Gói đã đổi sau khi gửi duyệt" in c for c in self.updater.comments())
        )
        self.assertEqual(self.queue.list_jobs(), [])

        self.press(first, update_id=2)
        self.assertIn(
            "được thay bằng yêu cầu mới", self.telegram.answers[-1]["text"]
        )
        self.assertEqual(self.queue.list_jobs(), [])
        self.tick(dispatcher, 360)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)

        self.press(second, update_id=3)
        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].approved_hash, new_hash)
        self.tick(dispatcher, 420)
        self.assertEqual(self.store.get(CONTENT_ID).state, QUEUED)

    def test_targets_change_while_pending_expires_and_reposts(self):
        dispatcher = self._reach_package_review()
        first = self.latest("package")
        old_hash = self.store.get(CONTENT_ID).package_hash
        self.assertEqual(first.targets, ("telegram-main",))
        sent = len(self.sent_messages())

        # Chỉ đổi targets: cùng file nên package_hash không đổi. Không được kẹt ở
        # package_review với một yêu cầu mà T021 sẽ từ chối mãi.
        write_package(self.packages, targets=("telegram-main", "telegram-vn"))
        self.assertEqual(
            package.current_hash_of(CONTENT_ID, str(self.packages)), old_hash
        )
        self.tick(dispatcher, 300)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_hash, old_hash)
        self.assertEqual(
            self.approval_store.get_request(first.short_id).state, "expired"
        )
        self.assertNotEqual(job.package_request, first.short_id)
        second = self.approval_store.get_request(job.package_request)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, old_hash)
        self.assertEqual(second.targets, ("telegram-main", "telegram-vn"))
        self.assertEqual(len(self.sent_messages()), sent + 1)
        self.assertIn(
            "Đăng lên: telegram-main, telegram-vn",
            self.sent_messages()[-1]["body"]["text"],
        )
        self.assertTrue(
            any(
                "Danh sách tài khoản đăng đã đổi" in comment
                for comment in self.updater.comments()
            )
        )
        self.assertEqual(self.queue.list_jobs(), [])

        # Nút của yêu cầu cũ không tạo job nào cho danh sách đích cũ.
        self.press(first, update_id=2)
        self.assertIn(
            "được thay bằng yêu cầu mới", self.telegram.answers[-1]["text"]
        )
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)

    def test_expired_package_request_posts_a_new_one(self):
        dispatcher = self._reach_package_review()
        first = self.latest("package")
        self.service.expire(first.short_id)

        events = self.tick(dispatcher, 300)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        second = self.approval_store.get_request(job.package_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, job.package_hash)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIn(
            "Yêu cầu duyệt cũ đã hết hiệu lực; gửi yêu cầu duyệt mới.",
            self.updater.comments(),
        )
        self.assertIn(
            f"{CONTENT_ID}: yêu cầu duyệt gói đã hết hiệu lực; duyệt lại",
            events,
        )

    def test_director_resend_reposts_the_package_with_the_director_comment(self):
        dispatcher = self._reach_package_review()
        first = self.latest("package")
        sent = len(self.sent_messages())
        pins = len(
            [call for call in self.telegram.calls if call["method"] == "pinChatMessage"]
        )
        request = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW)

        self.assertTrue(
            approval_resend.wait_for_reply(
                self.resend_dir, request, timeout=1.0
            ).ok
        )
        self.assertEqual(
            self.approval_store.get_request(first.short_id).state, "expired"
        )
        self.assertEqual(
            self.approval_store.get_request(first.short_id).expire_reason,
            approval_resend.EXPIRE_REASON_DIRECTOR_RESEND,
        )
        events = self.tick(dispatcher, 300)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        second = self.approval_store.get_request(job.package_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, job.package_hash)
        self.assertEqual(len(self.sent_messages()), sent + 1)
        self.assertIn(
            "Gửi lại yêu cầu duyệt theo yêu cầu của Giám đốc.",
            self.updater.comments(),
        )
        self.assertIn(
            f"{CONTENT_ID}: Giám đốc yêu cầu gửi lại yêu cầu duyệt; duyệt lại",
            events,
        )
        pins_after = [
            call
            for call in self.telegram.calls
            if call["method"] == "pinChatMessage"
        ]
        self.assertEqual(len(pins_after), pins + 1)
        self.assertEqual(
            pins_after[-1]["body"]["message_id"], int(second.message_id)
        )
        self.assertEqual(self.queue.list_jobs(), [])

    def test_resend_is_refused_when_the_package_job_is_not_at_package_review(self):
        self.seed(PACKAGED)
        request = self.service.post_request(CONTENT_ID, kind="package", now=NOW)
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(NOW)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("chưa gửi lại", reply.error)
        self.assertEqual(
            self.approval_store.get_request(request.short_id).state, "pending"
        )
        self.assertIsNone(
            self.approval_store.resend_requested_at(CONTENT_ID)
        )

    def test_resend_is_refused_when_the_package_job_points_to_another_request(self):
        self._reach_package_review()
        first = self.latest("package")
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.package_request, first.short_id)
        later = self.clock + 1
        newer = self.service.post_request(
            CONTENT_ID, kind="package", now=later
        )
        sent = approval_resend.open_request(self.resend_dir, CONTENT_ID)

        self.service.tick(later)

        reply = approval_resend.wait_for_reply(
            self.resend_dir, sent, timeout=1.0
        )
        self.assertFalse(reply.ok)
        self.assertIn("chưa gửi lại", reply.error)
        self.assertEqual(
            self.approval_store.get_request(newer.short_id).state, "pending"
        )
        self.assertEqual(
            self.approval_store.get_request(first.short_id).state, "pending"
        )

    def test_missing_package_request_record_posts_a_new_one_with_the_real_reason(
        self,
    ):
        dispatcher = self._reach_package_review()
        first = self.latest("package")
        # Bản ghi duyệt mất (DB bị dựng lại) nhưng job vẫn trỏ mã cũ: không có
        # yêu cầu nào để đọc quyết định, và yêu cầu cũ đã bị expire trước đó.
        self.service.expire(first.short_id)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=PACKAGE_REVIEW,
                now=NOW + 1,
                package_request="missing01",
            )
        )

        events = self.tick(dispatcher, 300)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertNotEqual(job.package_request, "missing01")
        second = self.approval_store.get_request(job.package_request)
        self.assertEqual(second.state, "pending")
        self.assertIn(
            "Yêu cầu duyệt cũ đã hết hiệu lực; gửi yêu cầu duyệt mới.",
            self.updater.comments(),
        )
        self.assertIn(
            f"{CONTENT_ID}: không còn bản ghi yêu cầu duyệt gói; duyệt lại",
            events,
        )

    def test_package_change_between_packaging_and_posting_is_recovered(self):
        old_hash = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertEqual(self.package_step.package_hash, old_hash)
        self.seed(RENDERED)
        dispatcher = self.dispatcher()

        self.tick(dispatcher, 0)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGED)
        self.assertEqual(job.package_hash, old_hash)
        sent = len(self.sent_messages())

        # Gói đổi sau _step_package nhưng trước _step_post_package: bước gửi duyệt
        # tính lại hash, ghi hash mới vào job rồi mới gửi đúng một yêu cầu.
        write_package(self.packages, text="Bản gói đổi trước khi gửi duyệt")
        new_hash = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.assertNotEqual(new_hash, old_hash)

        self.tick(dispatcher, 60)
        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_hash, new_hash)
        first = self.approval_store.get_request(job.package_request)
        self.assertEqual(first.pinned_hash, new_hash)
        self.assertEqual(
            self.approvals.package_status(first.short_id, job.package_hash),
            "pending",
        )
        self.assertEqual(len(self.sent_messages()), sent + 1)
        self.assertEqual(self.store.get(CONTENT_ID).package_request, first.short_id)

        # Gói đứng yên: tick thêm không gửi thêm yêu cầu nào.
        self.tick(dispatcher, 120)
        self.assertEqual(len(self.sent_messages()), sent + 1)
        self.assertEqual(self.store.get(CONTENT_ID).package_request, first.short_id)

        self.press(first, update_id=1)
        self.tick(dispatcher, 180)
        self.assertEqual(self.store.get(CONTENT_ID).state, QUEUED)

    def test_approved_mismatched_package_request_does_not_queue_the_job(self):
        current = package.current_hash_of(CONTENT_ID, str(self.packages))
        first = self.service.post_request(CONTENT_ID, kind="package", now=NOW)
        self.assertEqual(first.pinned_hash, current)
        other = "sha256:" + "f" * 64
        self.seed(PACKAGE_REVIEW)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=PACKAGE_REVIEW,
                now=NOW,
                package_hash=other,
                package_request=first.short_id,
            )
        )
        dispatcher = self.dispatcher()

        # Giám đốc bấm ✅ trên yêu cầu ghim hash khác hash job đang giữ: T021 xếp
        # hàng theo hash hiện tại, nhưng job không được sang queued.
        self.press(first, update_id=1)
        self.assertEqual(
            self.approval_store.get_request(first.short_id).state, "approved"
        )
        self.tick(dispatcher, 60)

        job = self.store.get(CONTENT_ID)
        self.assertNotEqual(job.state, QUEUED)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_hash, current)
        second = self.approval_store.get_request(job.package_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, current)

    def test_restart_in_every_state_posts_no_duplicate_requests(self):
        script_digest = "sha256:" + "a" * 64

        def sent(telegram):
            return sum(
                1 for call in telegram.calls if call["method"] == "sendMessage"
            )

        for state in STATES:
            with self.subTest(state=state):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                root = pathlib.Path(tmp.name)
                packages = root / "packages"
                packages.mkdir()
                write_package(packages)
                queue = OpsQueue(str(root / "ops.db"))
                self.addCleanup(queue.close)
                approval_store = ApprovalStore(str(root / "approvals.db"))
                self.addCleanup(approval_store.close)
                telegram = FakeTelegram()
                service = ApprovalService(
                    ApprovalSettings(
                        chat_id=CHAT_ID,
                        message_thread_id=THREAD_ID,
                        owner_id=OWNER,
                        target_queues={"telegram-main": str(root / "ops.db")},
                        state_db=str(root / "approvals.db"),
                    ),
                    approval_store,
                    {"telegram-main": queue},
                    bot_token=TOKEN,
                    transport=telegram,
                    packages_root=str(packages),
                    clock=lambda: NOW,
                )
                channel = TelegramApprovalChannel(service)
                job_db = str(root / "dispatcher.db")
                jobs = DispatcherStore(job_db)
                self.addCleanup(jobs.close)
                self.seed(state, store=jobs)
                package_hash = package.current_hash_of(CONTENT_ID, str(packages))

                if state in (TEXT_DONE, SCRIPT_REVIEW):
                    request = service.post_request(
                        CONTENT_ID,
                        kind=KIND_SCRIPT,
                        summary="Duyệt kịch bản",
                        pinned_hash=script_digest,
                        now=NOW,
                    )
                    if state == SCRIPT_REVIEW:
                        self.assertTrue(
                            jobs.update(
                                CONTENT_ID,
                                expected_state=SCRIPT_REVIEW,
                                now=NOW,
                                script_request=request.short_id,
                            )
                        )
                elif state in (PACKAGED, PACKAGE_REVIEW):
                    request = service.post_request(
                        CONTENT_ID, kind="package", now=NOW
                    )
                    if state == PACKAGE_REVIEW:
                        self.assertTrue(
                            jobs.update(
                                CONTENT_ID,
                                expected_state=PACKAGE_REVIEW,
                                now=NOW,
                                package_hash=package_hash,
                                package_request=request.short_id,
                            )
                        )
                    else:
                        self.assertTrue(
                            jobs.update(
                                CONTENT_ID,
                                expected_state=PACKAGED,
                                now=NOW,
                                package_hash=package_hash,
                            )
                        )

                before = sent(telegram)
                restarted_jobs = DispatcherStore(job_db)
                self.addCleanup(restarted_jobs.close)
                dispatcher = Dispatcher(
                    DispatcherSettings(
                        repo="acme/marketing-code",
                        interval_seconds=INTERVAL,
                        state_db=job_db,
                        packages_root=str(packages),
                    ),
                    restarted_jobs,
                    cards=FakeCardSource(),
                    updater=FakeCardUpdater(),
                    text=FakeTextStep(script_hash=script_digest),
                    render=FakeRenderStep(),
                    package_step=FakePackageStep(package_hash=package_hash),
                    approvals=channel,
                )

                dispatcher.tick(NOW + INTERVAL)

                self.assertEqual(sent(telegram), before)
                self.assertEqual(len(restarted_jobs.list_jobs()), 1)
                expected = {
                    NEW: TEXT_DONE,
                    TEXT_DONE: SCRIPT_REVIEW,
                    SCRIPT_REVIEW: SCRIPT_REVIEW,
                    RENDERING: RENDERING,
                    RENDERED: PACKAGED,
                    PACKAGED: PACKAGE_REVIEW,
                    PACKAGE_REVIEW: PACKAGE_REVIEW,
                    QUEUED: QUEUED,
                    REJECTED: REJECTED,
                }
                job = restarted_jobs.get(CONTENT_ID)
                self.assertEqual(job.state, expected[state])
                if state == TEXT_DONE:
                    self.assertEqual(job.script_request, request.short_id)
                if state == PACKAGED:
                    self.assertEqual(job.package_request, request.short_id)

    def test_two_owner_approvals_only_path_to_queued(self):
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)      # new → text_done
        self.tick(dispatcher, 60)     # text_done → script_review
        script_request = self.latest("script")

        stranger = self.press(script_request, from_id=STRANGER)
        self.assertFalse(stranger[0].authorized)
        self.assertEqual(self.approval_store.get_request(script_request.short_id).state,
                         "pending")
        self.tick(dispatcher, 120)
        self.assertEqual(self.store.get(CONTENT_ID).state, SCRIPT_REVIEW)

        owner = self.press(script_request, update_id=2)
        self.assertTrue(owner[0].authorized)
        self.tick(dispatcher, 180)
        self.assertEqual(self.store.get(CONTENT_ID).state, RENDERING)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertIsNone(self.approval_store.latest_request("package", CONTENT_ID))

        self.render.state = "done"
        self.tick(dispatcher, 240)    # rendered + packaged
        self.tick(dispatcher, 300)    # package_review
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)
        package_request = self.latest("package")

        stranger_package = self.press(package_request, update_id=3, from_id=STRANGER)
        self.assertFalse(stranger_package[0].authorized)
        self.assertEqual(self.queue.list_jobs(), [])
        self.tick(dispatcher, 360)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGE_REVIEW)

        owner_package = self.press(package_request, update_id=4)
        self.assertTrue(owner_package[0].authorized)
        jobs = self.queue.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].state, State.QUEUED)
        self.assertEqual(
            jobs[0].approved_hash,
            package.current_hash_of(CONTENT_ID, str(self.packages)),
        )

        self.tick(dispatcher, 420)
        self.assertEqual(self.store.get(CONTENT_ID).state, QUEUED)

    def test_approved_package_with_a_changed_hash_is_not_queued(self):
        dispatcher = self._reach_package_review()
        first = self.latest("package")
        self.press(first, update_id=1)

        write_package(self.packages, text="bản đổi sau khi bấm duyệt")
        new_hash = package.current_hash_of(CONTENT_ID, str(self.packages))
        self.tick(dispatcher, 300)

        job = self.store.get(CONTENT_ID)
        self.assertNotEqual(job.state, QUEUED)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(job.package_hash, new_hash)
        second = self.approval_store.get_request(job.package_request)
        self.assertNotEqual(second.short_id, first.short_id)
        self.assertEqual(second.state, "pending")
        self.assertEqual(second.pinned_hash, new_hash)
        self.assertNotIn("tt:xong", self.updater.statuses())
        self.assertTrue(
            any("Gói đã đổi sau khi gửi duyệt" in c for c in self.updater.comments())
        )

    def test_package_change_after_approval_blocks_publish(self):
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.press(self.latest("script"), update_id=1)
        self.tick(dispatcher, 120)
        self.render.state = "done"
        self.tick(dispatcher, 180)
        self.tick(dispatcher, 240)
        self.press(self.latest("package"), update_id=2)
        self.tick(dispatcher, 300)
        self.assertEqual(self.store.get(CONTENT_ID).state, QUEUED)
        self.assertEqual(len(self.queue.list_jobs()), 1)

        # Đổi file gói sau khi ✅: hash lần hai của T031/ops_queue phải chặn đăng.
        write_package(self.packages, text="bản bị đổi sau khi duyệt")

        class Platform:
            def __init__(self):
                self.published = []

            def find_by_key(self, key):
                return None

            def publish(self, key, payload):
                self.published.append((key, payload))
                return "remote-1"

        platform = Platform()
        self.queue.publish_due(
            NOW + 400,
            platform,
            lambda content_id: package.current_hash_of(
                content_id, str(self.packages)
            ),
        )
        self.assertEqual(platform.published, [])
        job = self.queue.list_jobs()[0]
        self.assertEqual(job.state, State.FAILED)
        self.assertIn("Hash nội dung không khớp", job.last_error)


LEGACY_APPROVAL_SCHEMA = """
CREATE TABLE approval_requests (
    short_id    TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    content_id  TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('pending','approved','rejected')),
    message_id  TEXT,
    package_hash TEXT,
    targets     TEXT,
    created_at  REAL NOT NULL,
    decided_at  REAL,
    decided_by  INTEGER
);
CREATE TABLE approval_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class LegacyVideoRequestUpgradeTest(BaseDispatcherTest):
    """DB duyệt tạo trước bản video: yêu cầu pending không có video_message_id."""

    def setUp(self):
        super().setUp()
        write_package(self.packages)
        self.current_hash = package.current_hash_of(
            CONTENT_ID, str(self.packages)
        )
        self.assertIsNotNone(self.current_hash)
        self.queue_path = str(self.root / "ops.db")
        self.queue = OpsQueue(self.queue_path)
        self.addCleanup(self.queue.close)
        self.telegram = FakeTelegram()
        approvals_db = str(self.root / "approvals.db")
        conn = sqlite3.connect(approvals_db)
        conn.executescript(LEGACY_APPROVAL_SCHEMA)
        conn.execute(
            "INSERT INTO approval_requests"
            " (short_id, kind, content_id, state, message_id, package_hash,"
            " targets, created_at)"
            " VALUES ('legacy01', 'package', ?, 'pending', '55', ?, ?, ?)",
            (
                CONTENT_ID,
                self.current_hash,
                '["telegram-main"]',
                NOW,
            ),
        )
        conn.commit()
        conn.close()
        self.approval_store = ApprovalStore(approvals_db)
        self.addCleanup(self.approval_store.close)
        self.service = ApprovalService(
            ApprovalSettings(
                chat_id=CHAT_ID,
                message_thread_id=THREAD_ID,
                owner_id=OWNER,
                target_queues={"telegram-main": self.queue_path},
                state_db=approvals_db,
            ),
            self.approval_store,
            {"telegram-main": self.queue},
            bot_token=TOKEN,
            transport=self.telegram,
            packages_root=str(self.packages),
            clock=lambda: NOW,
        )
        self.approvals = TelegramApprovalChannel(self.service)
        self.seed(PACKAGE_REVIEW)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=PACKAGE_REVIEW,
                now=NOW,
                package_hash=self.current_hash,
                package_request="legacy01",
            )
        )

    def sent(self, method):
        return [call for call in self.telegram.calls if call["method"] == method]

    def test_legacy_video_request_is_replaced_by_one_request_with_video(self):
        dispatcher = self.dispatcher(approvals=self.approvals)

        events = self.tick(dispatcher, 0)

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.state, PACKAGE_REVIEW)
        self.assertEqual(
            self.approval_store.get_request("legacy01").state, "expired"
        )
        new = self.approval_store.get_request(job.package_request)
        self.assertIsNotNone(new)
        self.assertNotEqual(new.short_id, "legacy01")
        self.assertEqual(new.state, "pending")
        self.assertIsNotNone(new.video_message_id)
        self.assertEqual(len(self.sent("sendVideo")), 1)
        self.assertEqual(len(self.sent("sendMessage")), 2)
        self.assertIn(
            "Yêu cầu duyệt cũ chưa có video xem trước;"
            " gửi yêu cầu mới kèm video.",
            self.updater.comments(),
        )
        self.assertIn(
            f"{CONTENT_ID}: yêu cầu duyệt gói chưa có video xem trước; duyệt lại",
            events,
        )

        self.tick(dispatcher, 60)

        self.assertEqual(self.store.get(CONTENT_ID).package_request, new.short_id)
        self.assertEqual(len(self.sent("sendVideo")), 1)
        self.assertEqual(len(self.sent("sendMessage")), 2)

    def test_pressing_the_legacy_button_after_upgrade_creates_no_job(self):
        dispatcher = self.dispatcher(approvals=self.approvals)
        self.tick(dispatcher, 0)
        self.telegram.updates.append(
            callback_update(
                1,
                "approve:package:legacy01",
                message_id=55,
            )
        )

        outcomes = self.service.tick(NOW + 1)

        self.assertEqual(outcomes[0].accounts, ())
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertEqual(
            self.approval_store.get_request("legacy01").state, "expired"
        )
        self.assertIn(
            "được thay bằng yêu cầu mới", self.telegram.answers[-1]["text"]
        )

    def test_a_reused_request_still_expires_a_stale_pending_legacy_one(self):
        # Mô phỏng chết giữa lúc gửi yêu cầu mới và lúc expire yêu cầu cũ: lần
        # post_package sau (sau khởi động) phải thử expire lại, không bỏ mất.
        new = self.service.post_request(CONTENT_ID, now=NOW)

        short_id = self.approvals.post_package(
            CONTENT_ID, self.current_hash, NOW + 1
        )

        self.assertEqual(short_id, new.short_id)
        self.assertEqual(
            self.approval_store.get_request("legacy01").state, "expired"
        )
        self.assertEqual(len(self.sent("sendVideo")), 1)


class GitHubCardAdapterTest(BaseDispatcherTest):
    class _HTTP:
        def __init__(self, issue):
            self.issue = issue
            self.calls = []

        def __call__(self, method, url, headers, data, timeout, max_bytes):
            self.calls.append(
                {"method": method, "url": url, "data": data, "headers": headers}
            )
            if method == "GET" and url.endswith("/issues/7"):
                return 200, json.dumps(self.issue).encode("utf-8")
            if method == "GET":
                return 200, json.dumps([self.issue]).encode("utf-8")
            if method == "PUT":
                return 200, json.dumps(
                    [{"name": "tt:dang-lam"}, {"name": "nv:copywriter-vn"},
                     {"name": "kenh:vn"}]
                ).encode("utf-8")
            if method == "POST":
                return 201, json.dumps({"id": 99}).encode("utf-8")
            return 200, b"[]"

    def issue(self, labels=None):
        return {
            "number": 7,
            "title": "Viết kịch bản VN",
            "body": card().body,
            "labels": [
                {"name": name}
                for name in (
                    labels
                    if labels is not None
                    else ("tt:ready", "nv:copywriter-vn", "kenh:vn", CONTENT_LABEL)
                )
            ],
        }

    def test_source_reads_ready_cards_and_get_card_by_number(self):
        http = self._HTTP(self.issue())
        source = GitHubCardSource(http, repo="acme/marketing-code", token="fake")

        cards = source.ready_cards()
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].number, 7)
        self.assertEqual(
            cards[0].labels,
            ("tt:ready", "nv:copywriter-vn", "kenh:vn", CONTENT_LABEL),
        )
        self.assertIn("labels=tt%3Aready", http.calls[0]["url"].split("?")[1])

        by_number = source.get_card(7)
        self.assertEqual(by_number.number, 7)
        self.assertFalse(by_number.closed)

    def test_dev_issue_without_content_label_never_becomes_a_job(self):
        http = self._HTTP(self.issue(labels=("tt:ready", "phase-4")))
        source = GitHubCardSource(http, repo="acme/marketing-code", token="fake")

        self.assertEqual(source.ready_cards(), ())
        self.assertIsNone(source.get_card(7))

    def test_get_card_marks_a_closed_issue(self):
        issue = self.issue()
        issue["state"] = "closed"
        http = self._HTTP(issue)
        source = GitHubCardSource(http, repo="acme/marketing-code", token="fake")

        card = source.get_card(7)

        self.assertIsNotNone(card)
        self.assertTrue(card.closed)

    def test_updater_refuses_a_dev_issue(self):
        http = self._HTTP(self.issue(labels=("tt:ready", "phase-4")))
        updater = GitHubCardUpdater(http, repo="acme/marketing-code", token="fake")

        with self.assertRaises(ValueError):
            updater.update(card(), status="tt:dang-lam")

        self.assertEqual(
            [call for call in http.calls if call["method"] == "PUT"], []
        )

    def test_updater_replaces_only_status_label_and_comments(self):
        http = self._HTTP(self.issue())
        updater = GitHubCardUpdater(http, repo="acme/marketing-code", token="fake")

        updater.update(card(), status="tt:dang-lam", comment="🔴 lỗi bước chữ")

        put = [call for call in http.calls if call["method"] == "PUT"][0]
        payload = json.loads(put["data"].decode("utf-8"))
        self.assertEqual(
            payload["labels"],
            ["tt:dang-lam", "nv:copywriter-vn", "kenh:vn", CONTENT_LABEL],
        )
        post = [call for call in http.calls if call["method"] == "POST"][0]
        self.assertIn("🔴", json.loads(post["data"].decode("utf-8"))["body"])


class RenderStepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.package = self.root / CONTENT_ID
        self.package.mkdir(parents=True)
        (self.package / "script.yaml").write_text("version: 1\n", encoding="utf-8")
        self.video_factory = (
            pathlib.Path(__file__).resolve().parents[2] / "services" / "video-factory"
        )
        self.step = VideoFactoryRenderStep(
            self.root, video_factory_dir=self.video_factory
        )

    def test_approve_script_promotes_draft_idempotently(self):
        write_package(self.root, state="draft")

        self.step.approve_script(CONTENT_ID)
        self.assertEqual(
            package.read_manifest(self.root, CONTENT_ID)["state"], "script_approved"
        )
        self.step.approve_script(CONTENT_ID)
        self.assertEqual(
            package.read_manifest(self.root, CONTENT_ID)["state"], "script_approved"
        )

    def test_approve_script_refuses_a_packaged_package(self):
        write_package(self.root, state="packaged")
        with self.assertRaises(StepError):
            self.step.approve_script(CONTENT_ID)

    def test_start_requires_the_script(self):
        (self.package / "script.yaml").unlink()
        with self.assertRaises(StepError):
            self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)

    def test_start_writes_a_voice_request_pinned_to_the_digest(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)

        payload = json.loads((self.package / "voice.request").read_text(encoding="utf-8"))
        self.assertEqual(payload["script_hash"], SCRIPT_DIGEST)
        self.assertEqual(payload["voice"], "vieneu-default")
        self.assertFalse((self.package / "render.request").exists())
        self.assertEqual(self.step.status(CONTENT_ID, token).state, "pending")

    def test_start_reuses_a_pending_request_after_a_crash(self):
        first = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        second = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW + 1)

        self.assertEqual(first, second)
        self.assertEqual(
            self.step.status(CONTENT_ID, first).state,
            "pending",
        )

    def _write_render_request(
        self, token: str, digest: str = SCRIPT_DIGEST, *, voice_digest: str | None = None
    ) -> int:
        request = self.package / "render.request"
        payload = {"version": 1, "script_hash": digest}
        if voice_digest is not None:
            payload["voice_digest"] = voice_digest
        request.write_text(json.dumps(payload), encoding="utf-8")
        request_ns = int(token) + 1_000
        os.utime(request, ns=(request_ns, request_ns))
        return request_ns

    def _mark(self, name: str, ns: int, payload: dict | None = None) -> None:
        path = self.package / name
        path.write_text(json.dumps(payload or {}), encoding="utf-8")
        os.utime(path, ns=(ns, ns))

    def test_status_reads_done_and_failed_markers_of_the_render(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        request_ns = self._write_render_request(token)

        self.assertEqual(self.step.status(CONTENT_ID, token).state, "pending")
        self._mark("render.done", request_ns + 1)
        self.assertEqual(self.step.status(CONTENT_ID, token).state, "done")

        (self.package / "render.done").unlink()
        self._mark("render.failed", request_ns + 1, {"status": "failed", "reason": "render_error"})
        status = self.step.status(CONTENT_ID, token)
        self.assertEqual(status.state, "failed")
        self.assertIn("render_error", status.detail)

    def test_status_rejects_a_script_changed_after_the_voice_pass(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        self._mark("voice.done", int(token) + 1)
        (self.package / "voice.json").write_text(
            json.dumps(
                {
                    "script_hash": SCRIPT_DIGEST,
                    "scene_durations": {"s1": 1.0},
                }
            ),
            encoding="utf-8",
        )
        (self.package / "script.yaml").write_text("version: 2\n", encoding="utf-8")

        status = self.step.status(CONTENT_ID, token)

        self.assertEqual(status.state, "failed")
        self.assertEqual(status.reason, "script_changed")

    def test_status_reports_a_failed_voice_pass(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        self._mark(
            "voice.failed",
            int(token) + 1,
            {
                "status": "failed",
                "reason": "too_long",
                "total_s": 72.5,
                "limit_s": 60.0,
                "errors": [{"message": "giọng dài 72.5 giây, định dạng short tối đa 60 giây"}],
            },
        )

        status = self.step.status(CONTENT_ID, token)

        self.assertEqual(status.state, "failed")
        self.assertIn("giọng", status.detail)
        self.assertIn("too_long", status.detail)
        self.assertIn("72.5", status.detail)
        self.assertEqual(status.reason, "too_long")
        self.assertAlmostEqual(status.total_s, 72.5)
        self.assertAlmostEqual(status.limit_s, 60.0)

    def test_render_request_of_another_digest_is_ignored(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        request_ns = self._write_render_request(token, digest="sha256:" + "b" * 64)
        self._mark("render.done", request_ns + 1)

        self.assertEqual(self.step.status(CONTENT_ID, token).state, "pending")

    def test_start_writes_a_new_request_when_the_script_digest_changes(self):
        first_digest = "sha256:" + "a" * 64
        second_digest = "sha256:" + "b" * 64
        first = self.step.start(CONTENT_ID, first_digest, NOW)
        self._mark("voice.done", int(first) + 1)
        request_ns = self._write_render_request(first, digest=first_digest)
        self._mark("render.done", request_ns + 1)
        self.assertEqual(self.step.status(CONTENT_ID, first).state, "done")

        second = self.step.start(CONTENT_ID, second_digest, NOW + 2)

        payload = json.loads((self.package / "voice.request").read_text(encoding="utf-8"))
        self.assertEqual(payload["script_hash"], second_digest)
        for name in ("voice.done", "render.request", "render.done"):
            self.assertFalse((self.package / name).exists(), name)
        self.assertEqual(self.step.status(CONTENT_ID, second).state, "pending")

    def test_retry_after_a_render_error_keeps_the_voice_and_composition(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        self._mark("voice.done", int(token) + 1)
        voice_path = self.package / "voice.json"
        voice_path.write_text(
            json.dumps(
                {
                    "script_hash": SCRIPT_DIGEST,
                    "scene_durations": {"s1": 1.0},
                }
            ),
            encoding="utf-8",
        )
        voice_digest = "sha256:" + hashlib.sha256(voice_path.read_bytes()).hexdigest()
        (self.package / "composition.html").write_text("<html></html>", encoding="utf-8")
        request_ns = self._write_render_request(token, voice_digest=voice_digest)
        self._mark("render.failed", request_ns + 1, {"status": "failed", "reason": "render_error"})
        self.assertEqual(self.step.status(CONTENT_ID, token).state, "failed")

        again = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW + 3)

        self.assertEqual(again, token)
        self.assertTrue((self.package / "voice.done").exists())
        self.assertTrue((self.package / "composition.html").exists())
        self.assertTrue((self.package / "render.request").exists())
        self.assertFalse((self.package / "render.failed").exists())
        self.assertEqual(self.step.status(CONTENT_ID, token).state, "pending")

    def test_static_check_failure_drops_the_composition_for_a_rewrite(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        self._mark("voice.done", int(token) + 1)
        (self.package / "composition.html").write_text("<html></html>", encoding="utf-8")
        request_ns = self._write_render_request(token)
        self._mark("render.failed", request_ns + 1, {"status": "failed", "reason": "static_check"})
        self.assertEqual(self.step.status(CONTENT_ID, token).state, "failed")

        self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW + 3)

        self.assertTrue((self.package / "voice.done").exists())
        self.assertFalse((self.package / "composition.html").exists())
        self.assertFalse((self.package / "render.request").exists())
        self.assertFalse((self.package / "render.failed").exists())

    def test_reset_discards_voice_and_render_files(self):
        token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        for name in ("voice.done", "voice.json", "render.request", "render.done"):
            (self.package / name).write_text("{}", encoding="utf-8")
        (self.package / "voice").mkdir()
        (self.package / "voice" / "sentence-01.wav").write_bytes(b"RIFF")

        self.step.reset(CONTENT_ID)

        for name in ("voice.request", "voice.done", "voice.json", "voice", "render.request", "render.done"):
            self.assertFalse((self.package / name).exists(), name)
        self.assertEqual(self.step.status(CONTENT_ID, token).state, "failed")


def scoped_card(extra, number=7, content_id=CONTENT_ID):
    body = "## Đầu vào\n\n```yaml\n" + brief_yaml(content_id) + extra + "```\n"
    return ContentCard(
        number=number,
        title="Viết kịch bản VN",
        body=body,
        labels=("tt:ready", "nv:copywriter-vn", "kenh:vn", CONTENT_LABEL),
    )


def card_with_line(line, number=7, content_id=CONTENT_ID):
    body = "## Đầu vào\n\n" + line + "\n\n```yaml\n" + brief_yaml(content_id) + "```\n"
    return ContentCard(
        number=number,
        title="Viết kịch bản VN",
        body=body,
        labels=("tt:ready", "nv:copywriter-vn", "kenh:vn", CONTENT_LABEL),
    )


def repo_max_total_seconds():
    from content.text_pipeline import load_repo_tools

    root = pathlib.Path(__file__).resolve().parents[2]
    return load_repo_tools(root).scene_script.max_total_seconds


class ScopeGuardTest(BaseDispatcherTest):
    def run_cards(self, card):
        self.cards.cards = [card]
        dispatcher = self.dispatcher(max_total_seconds=repo_max_total_seconds())
        self.tick(dispatcher)
        return dispatcher

    def run_card(self, extra):
        return self.run_cards(scoped_card(extra))

    def run_body(self, line):
        return self.run_cards(card_with_line(line))

    def assert_stopped_card(self, card, needle):
        self.run_cards(card)
        self.assertEqual(self.text.calls, 0)
        self.assertIsNone(self.store.get(CONTENT_ID))
        self.assertIn("tt:bi-chan", self.updater.statuses())
        comments = self.updater.comments()
        self.assertEqual(len(comments), 1)
        self.assertTrue(comments[0].startswith("🔴"))
        self.assertIn(needle, comments[0])

    def assert_stopped(self, extra, needle):
        self.assert_stopped_card(scoped_card(extra), needle)

    def assert_body_stopped(self, line, needle):
        self.assert_stopped_card(card_with_line(line), needle)

    def test_long_form_format_is_stopped_before_the_text_step(self):
        self.assert_stopped("format: long-form\n", "long-form")

    def test_duration_over_the_shorts_limit_is_stopped_before_the_text_step(self):
        limit = int(repo_max_total_seconds()("short"))
        self.assert_stopped(f"format: short\nduration_seconds: {limit + 60}\n", str(limit))

    def test_minutes_over_the_shorts_limit_are_stopped(self):
        self.assert_stopped("duration_minutes: 5\n", "180")

    def test_other_long_and_landscape_formats_are_stopped(self):
        for declared in ("Landscape", "16:9", "video dài", "HORIZONTAL", "longform"):
            with self.subTest(declared=declared):
                self.setUp()
                self.assert_stopped(f"format: '{declared}'\n", declared)

    def test_short_family_formats_pass(self):
        for declared in ("short-form", "Shorts 9:16", "youtube-short", "vertical"):
            with self.subTest(declared=declared):
                self.setUp()
                self.run_card(f"format: '{declared}'\n")
                self.assertEqual(self.text.calls, 1)

    def test_stopped_card_is_commented_once_across_ticks(self):
        dispatcher = self.run_card("format: long-form\n")
        self.tick(dispatcher, 60)
        self.tick(dispatcher, 120)
        self.assertEqual(len(self.updater.comments()), 1)

    def test_short_card_within_limit_runs_normally(self):
        self.run_card("format: short\nduration_seconds: 90\n")
        self.assertEqual(self.text.calls, 1)
        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)

    def test_card_without_declared_format_runs_normally(self):
        self.run_card("")
        self.assertEqual(self.text.calls, 1)

    def test_card_307_markdown_format_line_is_stopped_before_the_text_step(self):
        self.assert_body_stopped(
            "**Định dạng:** long-form 4–5 phút", "Thẻ khai định dạng"
        )

    def test_markdown_format_line_variants_are_stopped(self):
        lines = (
            "Định dạng: long-form",
            "định dạng: LONG-FORM",
            "**Định dạng:** Long Form",
            "**Định dạng:** video dài",
            "Định dạng: landscape 16:9",
        )
        for line in lines:
            with self.subTest(line=line):
                self.setUp()
                self.assert_body_stopped(line, "Thẻ khai định dạng")

    def test_markdown_shorts_lines_pass(self):
        lines = (
            "**Định dạng:** Shorts 60s",
            "Định dạng: tối đa 3 phút",
            "**Định dạng:** short-form",
        )
        for line in lines:
            with self.subTest(line=line):
                self.setUp()
                self.run_body(line)
                self.assertEqual(self.text.calls, 1)
                self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)

    def test_markdown_shorts_duration_over_the_limit_is_stopped(self):
        self.assert_body_stopped(
            "**Định dạng:** Shorts 4–5 phút", "vượt giới hạn Shorts"
        )

    def test_string_durations_over_the_limit_are_stopped(self):
        values = (
            ("duration_minutes", "4–5 phút"),
            ("duration_seconds", "3-4 phut"),
            ("duration_minutes", "4-5"),
        )
        for key, value in values:
            with self.subTest(value=value):
                self.setUp()
                self.assert_stopped(
                    f"{key}: '{value}'\n", "vượt giới hạn Shorts"
                )

    def test_string_durations_within_the_limit_pass(self):
        values = (
            ("duration_seconds", "90 giây"),
            ("duration_minutes", "2 minutes"),
            ("duration_seconds", "150s"),
        )
        for key, value in values:
            with self.subTest(value=value):
                self.setUp()
                self.run_card(f"{key}: '{value}'\n")
                self.assertEqual(self.text.calls, 1)

    def test_unparseable_string_duration_passes(self):
        self.run_card("duration_minutes: 'một lúc'\n")
        self.assertEqual(self.text.calls, 1)

    def test_yaml_format_is_checked_by_substring(self):
        self.assert_stopped(
            "format: 'Kịch bản long-form 4-5 phút'\n", "Thẻ khai định dạng"
        )


class BlockedAlertTest(BaseDispatcherTest):
    def setUp(self):
        super().setUp()
        self.alerts = []
        self.settings = DispatcherSettings(
            repo="acme/marketing-code",
            interval_seconds=INTERVAL,
            state_db=self.db,
            packages_root=str(self.packages),
            max_step_attempts=2,
        )

    def test_blocked_step_alerts_once(self):
        self.text.fail_times = 100
        dispatcher = self.dispatcher(notifier=self.alerts.append)
        self.tick(dispatcher, 0)
        self.assertEqual(self.alerts, [])
        self.tick(dispatcher, 60)
        self.assertEqual(len(self.alerts), 1)
        self.assertIn(CONTENT_ID, self.alerts[0])
        self.assertIn("cần người xử lý", self.alerts[0])
        # Thẻ bị đánh 🔴 nên rời danh sách Ready (bản giả không tự đổi label).
        self.cards.cards = []
        self.tick(dispatcher, 180)
        self.tick(dispatcher, 300)
        self.assertEqual(len(self.alerts), 1)

    def test_rejected_job_alerts_once(self):
        self.seed(SCRIPT_REVIEW)
        self.approvals.decide("script", CONTENT_ID, "rejected")
        dispatcher = self.dispatcher(notifier=self.alerts.append)
        self.tick(dispatcher)
        self.tick(dispatcher, 60)
        self.assertEqual(self.store.get(CONTENT_ID).state, REJECTED)
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("từ chối", self.alerts[0])

    def test_failed_send_is_retried_next_tick_without_duplicates(self):
        self.text.fail_times = 100
        outcomes = [RuntimeError("telegram lỗi"), None]

        def flaky(text):
            self.alerts.append(text)
            outcome = outcomes.pop(0)
            if outcome:
                raise outcome

        dispatcher = self.dispatcher(notifier=flaky)
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.cards.cards = []
        self.tick(dispatcher, 180)
        self.tick(dispatcher, 300)
        self.assertEqual(len(self.alerts), 2)

    def test_send_failure_stops_further_alerts_in_the_same_tick(self):
        self.seed(REJECTED)
        self.seed(REJECTED, content_id=OTHER_CONTENT_ID, card_number=8)
        calls = []

        def down(text):
            calls.append(text)
            raise RuntimeError("telegram lỗi")

        dispatcher = self.dispatcher(notifier=down)
        self.tick(dispatcher)
        self.tick(dispatcher, 60)
        self.assertEqual(len(calls), 2)  # một lần mỗi nhịp, không phải mỗi job

    def test_no_notifier_keeps_working(self):
        self.text.fail_times = 100
        dispatcher = self.dispatcher()
        self.tick(dispatcher, 0)
        self.tick(dispatcher, 60)
        self.assertIn("cần người xử lý", self.store.get(CONTENT_ID).last_error)


class ParseCardTest(BaseDispatcherTest):
    def test_parse_card_reads_embedded_brief(self):
        parsed = parse_card_brief(card())
        self.assertEqual(parsed.content_id, CONTENT_ID)
        self.assertEqual(parsed.brief.title.startswith("Vì sao"), True)

    def test_parse_card_without_brief_raises(self):
        broken = ContentCard(number=7, title="x", body="không có khối brief")
        with self.assertRaises(StepError):
            parse_card_brief(broken)


class StoreTest(unittest.TestCase):
    OLD_SCHEMA = """
    CREATE TABLE dispatcher_jobs (
        content_id      TEXT PRIMARY KEY,
        card_number     INTEGER NOT NULL UNIQUE,
        state           TEXT NOT NULL,
        reason          TEXT,
        script_hash     TEXT,
        script_summary  TEXT,
        script_request  TEXT,
        render_token    TEXT,
        package_hash    TEXT,
        package_request TEXT,
        last_error      TEXT,
        card_status     TEXT,
        card_comment    TEXT,
        created_at      REAL NOT NULL,
        updated_at      REAL NOT NULL
    );
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DispatcherStore(str(pathlib.Path(self.tmp.name) / "d.db"))
        self.addCleanup(self.store.close)

    def test_opening_an_old_database_adds_the_render_request_time(self):
        db = str(pathlib.Path(self.tmp.name) / "old.db")
        conn = sqlite3.connect(db)
        conn.executescript(self.OLD_SCHEMA)
        conn.execute(
            "INSERT INTO dispatcher_jobs (content_id, card_number, state,"
            " render_token, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (CONTENT_ID, 7, RENDERING, "token-1", NOW, NOW),
        )
        conn.commit()
        conn.close()

        store = DispatcherStore(db)
        self.addCleanup(store.close)

        job = store.get(CONTENT_ID)
        self.assertEqual(job.state, RENDERING)
        self.assertEqual(job.render_token, "token-1")
        self.assertIsNone(job.render_requested_at)
        self.assertTrue(
            store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW + 5,
                render_requested_at=NOW,
            )
        )
        self.assertEqual(store.get(CONTENT_ID).render_requested_at, NOW)

    def test_opening_an_old_database_adds_the_retry_fields(self):
        db = str(pathlib.Path(self.tmp.name) / "old-retry.db")
        conn = sqlite3.connect(db)
        conn.executescript(
            self.OLD_SCHEMA.replace(
                "package_request TEXT,",
                "package_request TEXT, render_requested_at REAL,",
            )
        )
        conn.execute(
            "INSERT INTO dispatcher_jobs (content_id, card_number, state,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (CONTENT_ID, 7, NEW, NOW, NOW),
        )
        conn.commit()
        conn.close()

        store = DispatcherStore(db)
        self.addCleanup(store.close)

        job = store.get(CONTENT_ID)
        self.assertEqual(job.step_attempts, 0)
        self.assertIsNone(job.step_key)
        self.assertIsNone(job.next_attempt_at)
        self.assertIsNone(job.package_fingerprint)
        self.assertIsNone(job.step_comment)
        self.assertIsNone(job.card_title)
        self.assertTrue(
            store.update(
                CONTENT_ID,
                expected_state=NEW,
                now=NOW + 5,
                step_attempts=2,
                step_key=NEW,
                next_attempt_at=NOW + 90,
            )
        )
        job = store.get(CONTENT_ID)
        self.assertEqual(job.step_attempts, 2)
        self.assertEqual(job.step_key, NEW)
        self.assertEqual(job.next_attempt_at, NOW + 90)

    def test_set_card_title_does_not_change_updated_at(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=NOW)
        original = self.store.get(CONTENT_ID).updated_at

        self.assertTrue(self.store.set_card_title(CONTENT_ID, "  Tiêu đề  mới "))

        job = self.store.get(CONTENT_ID)
        self.assertEqual(job.card_title, "Tiêu đề mới")
        self.assertEqual(job.updated_at, original)
        self.assertFalse(self.store.set_card_title(CONTENT_ID, "Tiêu đề mới"))

    def test_create_is_idempotent_per_card_and_content(self):
        first = self.store.create(content_id=CONTENT_ID, card_number=7, now=1.0)
        second = self.store.create(content_id=CONTENT_ID, card_number=7, now=2.0)
        self.assertEqual(first.content_id, second.content_id)
        self.assertEqual(len(self.store.list_jobs()), 1)

    def test_invalid_transition_is_refused(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=1.0)
        with self.assertRaises(ValueError):
            self.store.update(
                CONTENT_ID,
                expected_state=NEW,
                new_state=QUEUED,
                now=2.0,
            )

    def test_update_is_gated_on_expected_state(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=1.0)
        self.store.update(
            CONTENT_ID, expected_state=NEW, new_state=TEXT_DONE, now=2.0
        )
        self.assertFalse(
            self.store.update(
                CONTENT_ID, expected_state=NEW, new_state=TEXT_DONE, now=3.0
            )
        )

    def test_creation_and_each_transition_append_exactly_one_event(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=1.0)
        # Tạo lại cùng thẻ/nội dung không ghi thêm sự kiện.
        self.store.create(content_id=CONTENT_ID, card_number=7, now=2.0)
        chain = (
            (NEW, TEXT_DONE, 3.0),
            (TEXT_DONE, SCRIPT_REVIEW, 4.0),
            (SCRIPT_REVIEW, RENDERING, 5.0),
            (RENDERING, RENDERED, 6.0),
            (RENDERED, PACKAGED, 7.0),
            (PACKAGED, PACKAGE_REVIEW, 8.0),
            (PACKAGE_REVIEW, QUEUED, 9.0),
        )
        for expected, new_state, at in chain:
            self.assertTrue(
                self.store.update(
                    CONTENT_ID,
                    expected_state=expected,
                    new_state=new_state,
                    now=at,
                )
            )
        # Ghi kết quả không đổi trạng thái và lượt cập nhật thất bại không sinh sự kiện.
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=QUEUED,
                new_state=QUEUED,
                now=10.0,
                last_error="ghi chú",
            )
        )
        self.assertFalse(
            self.store.update(
                CONTENT_ID,
                expected_state=NEW,
                new_state=TEXT_DONE,
                now=11.0,
            )
        )

        events = self.store.events(CONTENT_ID)
        self.assertEqual(
            [(event.from_state, event.to_state) for event in events],
            [(None, NEW)] + [(old, new) for old, new, _ in chain],
        )

    def test_events_are_scoped_to_their_content(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=1.0)
        self.store.create(content_id=OTHER_CONTENT_ID, card_number=8, now=2.0)
        self.store.update(
            CONTENT_ID, expected_state=NEW, new_state=TEXT_DONE, now=3.0
        )

        self.assertEqual(
            [(event.from_state, event.to_state) for event in self.store.events(CONTENT_ID)],
            [(None, NEW), (NEW, TEXT_DONE)],
        )
        self.assertEqual(
            [(event.from_state, event.to_state) for event in self.store.events(OTHER_CONTENT_ID)],
            [(None, NEW)],
        )

    def test_opening_a_current_database_adds_the_events_table_without_touching_jobs(self):
        db = str(pathlib.Path(self.tmp.name) / "old-events.db")
        conn = sqlite3.connect(db)
        conn.executescript(self.OLD_SCHEMA)
        conn.execute(
            "INSERT INTO dispatcher_jobs (content_id, card_number, state,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (CONTENT_ID, 7, TEXT_DONE, NOW, NOW),
        )
        conn.commit()
        conn.close()

        store = DispatcherStore(db)
        self.addCleanup(store.close)

        before = store.get(CONTENT_ID)
        self.assertEqual(before.state, TEXT_DONE)
        self.assertEqual(before.created_at, NOW)
        self.assertEqual(before.updated_at, NOW)
        self.assertEqual(store.events(CONTENT_ID), [])
        conn = sqlite3.connect(db)
        try:
            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(job_events)")
            }
        finally:
            conn.close()
        self.assertEqual(
            columns, {"id", "content_id", "at", "from_state", "to_state", "note"}
        )
        # Hàng cũ vẫn nguyên; chuyển trạng thái sau đó mới ghi sự kiện.
        self.assertTrue(
            store.update(
                CONTENT_ID,
                expected_state=TEXT_DONE,
                new_state=SCRIPT_REVIEW,
                now=NOW + 5,
            )
        )
        self.assertEqual(store.get(CONTENT_ID).created_at, NOW)
        self.assertEqual(
            [(event.from_state, event.to_state) for event in store.events(CONTENT_ID)],
            [(TEXT_DONE, SCRIPT_REVIEW)],
        )



import dispatcher  # noqa: E402


class CardScopeInlineFormatTest(unittest.TestCase):
    """Thẻ #307 khai định dạng giữa dòng: ``- **Kênh:** VN · **Định dạng:** long-form``."""

    def _problem(self, body):
        import scene_script
        card = dispatcher.ContentCard(1, "t", body, ("loai:noi-dung",))
        return dispatcher.card_scope_problem(card, scene_script.max_total_seconds)

    def test_inline_long_form_is_blocked(self):
        body = "- **Kênh:** VN · **Định dạng:** long-form 4–5 phút\n\n```yaml\ncontent_id: vn-9999\n```"
        self.assertIsNotNone(self._problem(body))

    def test_inline_shorts_passes(self):
        body = "- **Kênh:** VN · **Định dạng:** Shorts 60s\n\n```yaml\ncontent_id: vn-9999\n```"
        self.assertIsNone(self._problem(body))

if __name__ == "__main__":
    unittest.main()


class AlertMarkerMigrationTest(unittest.TestCase):
    OLD_SCHEMA = """
    CREATE TABLE dispatcher_jobs (
        content_id TEXT PRIMARY KEY,
        card_number INTEGER NOT NULL UNIQUE,
        state TEXT NOT NULL,
        reason TEXT,
        script_hash TEXT, script_summary TEXT, script_request TEXT,
        render_token TEXT, package_hash TEXT, package_request TEXT,
        last_error TEXT, card_status TEXT, card_comment TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    """

    def make_old_db(self, rows):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = str(pathlib.Path(tmp.name) / "old.db")
        conn = sqlite3.connect(db)
        conn.executescript(self.OLD_SCHEMA)
        for number, (cid, state) in enumerate(rows, start=1):
            conn.execute(
                "INSERT INTO dispatcher_jobs"
                " (content_id, card_number, state, created_at, updated_at)"
                " VALUES (?, ?, ?, 1, 1)",
                (cid, number, state),
            )
        conn.commit()
        conn.close()
        return db

    def test_markers_follow_current_condition(self):
        db = self.make_old_db([("a", REJECTED), ("b", SCRIPT_REVIEW)])
        store = DispatcherStore(db)
        self.addCleanup(store.close)
        self.assertEqual(store.get("a").alert_marker, "rejected")
        self.assertIsNone(store.get("b").alert_marker)

    def test_exhausted_step_gets_stopped_marker(self):
        db = self.make_old_db([("c", SCRIPT_REVIEW)])
        conn = sqlite3.connect(db)
        conn.execute("ALTER TABLE dispatcher_jobs ADD COLUMN step_attempts INTEGER NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE dispatcher_jobs ADD COLUMN step_key TEXT")
        conn.execute("UPDATE dispatcher_jobs SET step_attempts = 3, step_key = 'text'")
        conn.commit()
        conn.close()
        store = DispatcherStore(db, max_step_attempts=3)
        self.addCleanup(store.close)
        self.assertEqual(store.get("c").alert_marker, "stopped:text")

    def test_failed_migration_rolls_back_the_new_column(self):
        db = self.make_old_db([("a", REJECTED)])
        with mock.patch.object(
            DispatcherStore, "_backfill_alert_markers", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(RuntimeError):
                DispatcherStore(db)
        conn = sqlite3.connect(db)
        self.addCleanup(conn.close)
        columns = {r[1] for r in conn.execute("PRAGMA table_info(dispatcher_jobs)")}
        self.assertNotIn("alert_marker", columns)


class VoiceSentenceDurationsTest(unittest.TestCase):
    """T070 slice 1: ``sentences`` của ``voice.json`` → thời lượng câu theo cảnh."""

    def test_sentences_keep_the_text_for_the_prompt(self):
        payload = [
            {"scene_id": "s1", "text": "Câu một.", "duration_s": 1.25},
            {"scene_id": "s2", "text": "Câu hai.", "duration_s": 2.0},
            {"scene_id": "s1", "text": "Câu một tiếp.", "duration_s": 0.75},
        ]
        self.assertEqual(
            _voice_sentence_durations(payload),
            {
                "s1": [
                    {"duration_s": 1.25, "text": "Câu một."},
                    {"duration_s": 0.75, "text": "Câu một tiếp."},
                ],
                "s2": [{"duration_s": 2.0, "text": "Câu hai."}],
            },
        )

    def test_missing_or_non_string_text_keeps_the_duration(self):
        payload = [
            {"scene_id": "s1", "duration_s": 1.0},
            {"scene_id": "s1", "duration_s": 2.0, "text": 5},
        ]
        self.assertEqual(
            _voice_sentence_durations(payload),
            {
                "s1": [
                    {"duration_s": 1.0, "text": ""},
                    {"duration_s": 2.0, "text": ""},
                ]
            },
        )

    def test_missing_or_malformed_sentences_become_none(self):
        cases = (
            None,
            [],
            "sentences",
            {"scene_id": "s1"},
            [{"scene_id": "s1"}],
            [{"scene_id": "", "duration_s": 1.0}],
            [{"scene_id": 5, "duration_s": 1.0}],
            [{"scene_id": "s1", "duration_s": "một"}],
            [{"scene_id": "s1", "duration_s": True}],
            [{"scene_id": "s1", "duration_s": 0}],
            [{"scene_id": "s1", "duration_s": -1.5}],
            [{"scene_id": "s1", "duration_s": float("inf")}],
            [{"scene_id": "s1", "duration_s": 1.0}, "x"],
        )
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertIsNone(_voice_sentence_durations(payload))


class ComposeBeatTimingTest(unittest.TestCase):
    """T070 slice 1: ``_compose`` chuyển thời lượng câu vào motion, không bao giờ ném."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.package = self.root / CONTENT_ID
        self.package.mkdir(parents=True)
        (self.package / "script.yaml").write_text(
            json.dumps({"version": 1}), encoding="utf-8"
        )
        self.digest = _script_digest(self.root, CONTENT_ID)
        self.assertIsNotNone(self.digest)
        self.video_factory = (
            pathlib.Path(__file__).resolve().parents[2] / "services" / "video-factory"
        )

    def make_step(self) -> VideoFactoryRenderStep:
        return VideoFactoryRenderStep(
            self.root,
            video_factory_dir=self.video_factory,
            motion_client_factory=lambda **kwargs: object(),
        )

    def write_voice(self, sentences) -> None:
        (self.package / "voice.json").write_text(
            json.dumps(
                {
                    "script_hash": self.digest,
                    "scene_durations": {"s1": 2.0, "s2": 5.0},
                    "sentences": sentences,
                }
            ),
            encoding="utf-8",
        )

    def compose(self) -> dict:
        with mock.patch("content.motion.run_motion") as run_motion:
            self.make_step()._compose(self.package, self.digest)
        return run_motion.call_args.kwargs

    def test_compose_passes_sentence_durations_grouped_by_scene(self):
        self.write_voice(
            [
                {"scene_id": "s1", "text": "Câu một.", "duration_s": 1.0},
                {"scene_id": "s2", "text": "Câu hai.", "duration_s": 5.0},
                {"scene_id": "s1", "text": "Câu ba.", "duration_s": 1.0},
            ]
        )
        kwargs = self.compose()
        self.assertEqual(
            kwargs["sentence_durations"],
            {
                "s1": [
                    {"duration_s": 1.0, "text": "Câu một."},
                    {"duration_s": 1.0, "text": "Câu ba."},
                ],
                "s2": [{"duration_s": 5.0, "text": "Câu hai."}],
            },
        )
        self.assertEqual(kwargs["scene_durations"], {"s1": 2.0, "s2": 5.0})

    def test_compose_tolerates_missing_or_malformed_sentences(self):
        cases = (
            "missing",
            "x",
            [],
            [{"scene_id": "s1"}],
            [{"scene_id": "s1", "duration_s": "một"}],
        )
        for sentences in cases:
            with self.subTest(sentences=sentences):
                if sentences == "missing":
                    payload = {
                        "script_hash": self.digest,
                        "scene_durations": {"s1": 2.0, "s2": 5.0},
                    }
                    (self.package / "voice.json").write_text(
                        json.dumps(payload), encoding="utf-8"
                    )
                else:
                    self.write_voice(sentences)
                kwargs = self.compose()
                self.assertIsNone(kwargs["sentence_durations"])


JPEG_BYTES = b"\xff\xd8\xff\xe0fake-jpeg-body\xff\xd9"


class _FakeDirectorClient:
    def __init__(self, replies, model="deepseek-v4.1-flash"):
        self.model = model
        self.replies = list(replies)
        self.calls = []

    def reply(self, messages, **kwargs):
        self.calls.append(messages)
        item = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeFfmpeg:
    def __init__(self):
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append(list(args))
        target = pathlib.Path(args[-1])
        target.write_bytes(JPEG_BYTES)
        return type("Result", (), {"returncode": 0, "stdout": b"", "stderr": b""})()


class _MissingFfmpeg:
    def __call__(self, args, **kwargs):
        raise FileNotFoundError("ffmpeg")


def _director_reply(beats=None, scene_id="s1"):
    payload = {"scene_id": scene_id, "sequence_ok": True, "issues": []}
    if beats is not None:
        payload["beats"] = beats
    return json.dumps(payload, ensure_ascii=False)


class DirectorSceneRowsTest(unittest.TestCase):
    """T070 slice 3: a scene without a boolean sequence_ok is never stored as an error."""

    def test_rows_without_a_boolean_sequence_ok_are_dropped(self):
        import dispatcher as dispatcher_module

        rows = dispatcher_module._director_scene_rows(
            [
                {"scene_id": "s1", "labels": ["hien_som"], "sequence_ok": False},
                {"scene_id": "s2", "labels": ["lo_cau_sau"]},
                {"scene_id": "s3", "labels": ["khac"], "sequence_ok": "false"},
                {"scene_id": "s4", "labels": [], "sequence_ok": True},
            ]
        )
        self.assertEqual([row["scene_id"] for row in rows], ["s1", "s4"])
        self.assertEqual([row["sequence_ok"] for row in rows], [False, True])


class RenderDirectorStepTest(unittest.TestCase):
    """T070 slice 2: Đạo diễn dựng xem frame của bản dựng thật, đổi beat tối đa một vòng."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.package = self.root / CONTENT_ID
        self.package.mkdir(parents=True)
        (self.package / "script.yaml").write_text(
            json.dumps({"version": 1}), encoding="utf-8"
        )
        self.video_factory = (
            pathlib.Path(__file__).resolve().parents[2] / "services" / "video-factory"
        )
        # T070 slice 3: DB review của T063 nằm trong thư mục tạm của test.
        self.db_path = str(pathlib.Path(self.tmp.name) / "video-reviews.db")
        from content import motion as motion_module

        self.scene_templates = motion_module._load_tool("scene_templates")
        presets = motion_module._load_tool("presets")
        self.client = _FakeDirectorClient([_director_reply()])
        self.runner = _FakeFfmpeg()
        self.step = self.make_step()
        self.token = self.step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        self.request_ns = self._write_render_request(self.token)
        self._write_composition()
        self._mark("render.done", self.request_ns + 1)

    def make_step(self, *, environ=None, client=None, runner=None, factory=None):
        env = {
            "RENDER_DIRECTOR_ENABLED": "1",
            "VIDEO_REVIEW_STATE_DB": self.db_path,
        }
        if environ is not None:
            env.update(environ)
        if factory is None:
            chosen = client or self.client
            factory = lambda max_requests: chosen  # noqa: E731
        return VideoFactoryRenderStep(
            self.root,
            video_factory_dir=self.video_factory,
            environ=env,
            director_client_factory=factory,
            director_runner=self.runner if runner is None else runner,
        )

    def _write_render_request(self, token: str) -> int:
        request = self.package / "render.request"
        payload = {
            "version": 1,
            "script_hash": SCRIPT_DIGEST,
            "voice_digest": "sha256:" + "c" * 64,
            "assets": [],
            "scene_durations": {"s1": 4.0},
            "motion": {"model": "fake", "requests": 1, "beat_scenes": ["s1"]},
            "preset_scenes": [],
        }
        request.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        request_ns = int(token) + 1_000
        os.utime(request, ns=(request_ns, request_ns))
        return request_ns

    def _write_composition(self) -> None:
        entry = {
            "id": "s1",
            "template": "kinetic-quote",
            "variant": "left",
            "slots": {"lines": ["Mở đầu câu chuyện"]},
            "beats": [{"slot": "lines", "sentence": 1, "effect": "fade-up"}],
        }
        section = self.scene_templates.render_scene(
            entry,
            scene_id="s1",
            start_s=0.0,
            duration_s=4.0,
            assets=[],
            sentence_offsets=[0.0, 1.0, 2.0],
        )
        html = self.scene_templates.build_document([section], 4.0)
        (self.package / "composition.html").write_text(html, encoding="utf-8")
        plan = {
            "version": 1,
            "total_s": 4.0,
            "composition_sha256": composition_digest(html),
            "scenes": [
                {
                    **entry,
                    "kind": "template",
                    "start_s": 0.0,
                    "duration_s": 4.0,
                    "sentences": [
                        {"n": 1, "text": "Mở đầu câu chuyện.", "start_s": 0.0, "duration_s": 1.0},
                        {"n": 2, "text": "Rồi sự việc xảy ra.", "start_s": 1.0, "duration_s": 1.0},
                        {"n": 3, "text": "Cả thành phố chú ý.", "start_s": 2.0, "duration_s": 2.0},
                    ],
                }
            ],
        }
        (self.package / "scene_plan.json").write_text(
            json.dumps(plan, ensure_ascii=False), encoding="utf-8"
        )
        report = {
            "video": {"file": "video.mp4"},
            "scenes": [
                {"id": "s1", "start_s": 0.0, "end_s": 4.0, "duration_s": 4.0}
            ],
        }
        (self.package / "report.json").write_text(json.dumps(report), encoding="utf-8")
        (self.package / "video.mp4").write_bytes(b"fake-video")

    def _mark(self, name: str, ns: int, payload: dict | None = None) -> None:
        path = self.package / name
        path.write_text(json.dumps(payload or {}), encoding="utf-8")
        os.utime(path, ns=(ns, ns))

    def _snapshot(self) -> dict:
        return {
            path.name: path.read_bytes()
            for path in sorted(self.package.iterdir())
            if path.is_file()
        }

    def _director(self) -> dict:
        return json.loads(
            (self.package / "director.json").read_text(encoding="utf-8")
        )

    def test_switch_off_returns_done_without_touching_the_package(self):
        step = self.make_step(environ={"RENDER_DIRECTOR_ENABLED": "0"})
        before = self._snapshot()
        status = step.status(CONTENT_ID, self.token)
        self.assertEqual(status.state, "done")
        self.assertEqual(self._snapshot(), before)
        self.assertFalse((self.package / "director.json").exists())

    def test_an_ok_review_records_and_keeps_the_render(self):
        status = self.step.status(CONTENT_ID, self.token)
        self.assertEqual(status.state, "done")
        record = self._director()
        self.assertEqual(record["status"], "ok")
        self.assertEqual(record["scenes_reviewed"], 1)
        self.assertEqual(record["scenes_changed"], 0)
        self.assertEqual(record["prompt_version"], "render-director-v2")
        self.assertEqual(len(self.client.calls), 1)
        request = json.loads((self.package / "render.request").read_text(encoding="utf-8"))
        self.assertNotIn("director", request)

    def test_a_composition_with_crlf_still_matches_its_plan_digest(self):
        # Text-mode reads turn CRLF into LF; the digest is over the written bytes, so a
        # CR in the composition (e.g. from a custom scene) must not make it plan_stale.
        composition = self.package / "composition.html"
        html = composition.read_bytes().decode("utf-8").replace("\n", "\r\n", 1)
        self.assertIn("\r\n", html)
        composition.write_bytes(html.encode("utf-8"))
        plan_path = self.package / "scene_plan.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["composition_sha256"] = composition_digest(html)
        plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        changed = [{"slot": "lines", "sentence": 2, "effect": "line-reveal"}]
        step = self.make_step(client=_FakeDirectorClient([_director_reply(changed)]))

        status = step.status(CONTENT_ID, self.token)

        self.assertEqual(self._director()["status"], "changed")
        self.assertEqual(status.state, "pending")

    def test_a_second_status_call_does_not_review_again(self):
        self.step.status(CONTENT_ID, self.token)
        self.step.status(CONTENT_ID, self.token)
        self.assertEqual(len(self.client.calls), 1)

    def test_changed_beats_write_one_new_request_and_stop_after_the_rerender(self):
        changed = [{"slot": "lines", "sentence": 2, "effect": "line-reveal"}]
        client = _FakeDirectorClient([_director_reply(changed)])
        step = self.make_step(client=client)
        before = (self.package / "composition.html").read_text(encoding="utf-8")

        status = step.status(CONTENT_ID, self.token)

        self.assertEqual(status.state, "pending")
        record = self._director()
        self.assertEqual(record["status"], "changed")
        self.assertEqual(record["scenes_changed"], 1)
        request = json.loads((self.package / "render.request").read_text(encoding="utf-8"))
        self.assertEqual(request["director"]["model"], "deepseek-v4.1-flash")
        self.assertEqual(request["director"]["scenes_changed"], 1)
        self.assertEqual(request["motion"], {"model": "fake", "requests": 1, "beat_scenes": ["s1"]})
        self.assertNotIn("--beat: 1.000s", before)
        after = (self.package / "composition.html").read_text(encoding="utf-8")
        self.assertIn("--beat", after)
        plan = json.loads((self.package / "scene_plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["scenes"][0]["beats"], changed)

        # Worker dựng lại yêu cầu mới rồi ghi render.done mới hơn.
        request_ns = (self.package / "render.request").stat().st_mtime_ns
        self._mark("render.done", request_ns + 1_000)
        self.assertEqual(step.status(CONTENT_ID, self.token).state, "done")
        self.assertEqual(len(client.calls), 1)

    def test_broken_json_twice_is_skipped_and_done(self):
        step = self.make_step(client=_FakeDirectorClient(["bad", "bad"]))
        status = step.status(CONTENT_ID, self.token)
        self.assertEqual(status.state, "done")
        record = self._director()
        self.assertEqual(record["status"], "skipped")
        self.assertEqual(record["reason"], "format")

    def test_missing_config_is_skipped_and_done(self):
        def factory(max_requests):
            raise ModelConfigError("thiếu OPENCODE_API_KEY")

        step = self.make_step(factory=factory)
        self.assertEqual(step.status(CONTENT_ID, self.token).state, "done")
        record = self._director()
        self.assertEqual(record["status"], "skipped")
        self.assertEqual(record["reason"], "config")

    def test_missing_ffmpeg_is_skipped_and_done(self):
        step = self.make_step(runner=_MissingFfmpeg())
        self.assertEqual(step.status(CONTENT_ID, self.token).state, "done")
        record = self._director()
        self.assertEqual(record["reason"], "extract")

    def test_a_request_with_director_is_not_reviewed_again(self):
        payload = json.loads((self.package / "render.request").read_text(encoding="utf-8"))
        payload["director"] = {"model": "deepseek-v4.1-flash"}
        request = self.package / "render.request"
        request.write_text(json.dumps(payload), encoding="utf-8")
        request_ns = request.stat().st_mtime_ns
        self._mark("render.done", request_ns + 10)

        self.assertEqual(self.step.status(CONTENT_ID, self.token).state, "done")
        self.assertFalse((self.package / "director.json").exists())
        self.assertEqual(self.client.calls, [])

    def test_a_missing_scene_plan_is_skipped_and_done(self):
        (self.package / "scene_plan.json").unlink()
        self.assertEqual(self.step.status(CONTENT_ID, self.token).state, "done")
        record = self._director()
        self.assertEqual(record["status"], "skipped")
        self.assertEqual(record["reason"], "no_plan")
        self.assertEqual(self.runner.calls, [])

    # -- F1/F2: lượt dựng lại sau Đạo diễn lỗi được trả về bản cũ một lần ----

    BACKUP_NAMES = (
        "composition.pre-director.html",
        "scene_plan.pre-director.json",
        "render.request.pre-director",
    )
    CHANGED_BEATS = [{"slot": "lines", "sentence": 2, "effect": "line-reveal"}]

    def _payload(self) -> dict:
        return json.loads((self.package / "render.request").read_text(encoding="utf-8"))

    def _run_changed_round(self, step=None) -> VideoFactoryRenderStep:
        if step is None:
            self.changed_client = _FakeDirectorClient(
                [_director_reply(self.CHANGED_BEATS)]
            )
            step = self.make_step(client=self.changed_client)
        self.assertEqual(step.status(CONTENT_ID, self.token).state, "pending")
        return step

    def _fail_after(self, path: str, reason: str = "static_check") -> int:
        request_ns = (self.package / path).stat().st_mtime_ns
        self._mark("render.failed", request_ns + 1_000, {"reason": reason})
        return request_ns + 1_000

    def test_a_changed_round_writes_the_pre_director_backups(self):
        before_composition = (self.package / "composition.html").read_bytes()
        before_plan = (self.package / "scene_plan.json").read_bytes()
        before_request = (self.package / "render.request").read_bytes()

        self._run_changed_round()

        self.assertEqual(
            (self.package / "composition.pre-director.html").read_bytes(),
            before_composition,
        )
        self.assertEqual(
            (self.package / "scene_plan.pre-director.json").read_bytes(), before_plan
        )
        self.assertEqual(
            (self.package / "render.request.pre-director").read_bytes(), before_request
        )

    def test_a_changed_round_drops_the_stale_render_done(self):
        # Mốc done cũ còn sống qua lô ghi thì status có thể báo done cho composition chưa dựng.
        old_done_ns = self.request_ns + 1
        self._run_changed_round()

        self.assertFalse((self.package / "render.done").exists())
        self.assertFalse((self.package / "render.failed").exists())
        # Yêu cầu đổi beat được ghi cuối nên mtime của nó mới hơn mọi mốc cũ.
        self.assertGreater(
            (self.package / "render.request").stat().st_mtime_ns, old_done_ns
        )

        # Ép yêu cầu mới cũ hơn mốc done cũ: vẫn pending vì marker đã bị xoá trước khi ghi.
        request = self.package / "render.request"
        older = self.request_ns - 1
        os.utime(request, ns=(older, older))
        self.assertEqual(self.step.status(CONTENT_ID, self.token).state, "pending")

    def test_a_failed_rerender_restores_the_pre_director_render_once(self):
        before_composition = (self.package / "composition.html").read_bytes()
        before_plan = (self.package / "scene_plan.json").read_bytes()
        before_motion = self._payload()["motion"]
        step = self._run_changed_round()
        failed_ns = self._fail_after("render.request")

        status = step.status(CONTENT_ID, self.token)

        self.assertEqual(status.state, "pending")
        self.assertEqual(
            (self.package / "composition.html").read_bytes(), before_composition
        )
        self.assertEqual((self.package / "scene_plan.json").read_bytes(), before_plan)
        request = self._payload()
        self.assertNotIn("director", request)
        self.assertEqual(request["director_reverted"]["reason"], "static_check")
        self.assertEqual(request["motion"], before_motion)
        self.assertGreater((self.package / "render.request").stat().st_mtime_ns, failed_ns)
        record = self._director()
        self.assertEqual(record["status"], "reverted")
        self.assertEqual(record["reason"], "static_check")
        self.assertFalse((self.package / "render.failed").exists())
        self.assertFalse((self.package / "render.done").exists())
        for name in self.BACKUP_NAMES:
            self.assertFalse((self.package / name).exists(), name)

        # Worker dựng lại bản cũ rồi ghi render.done: xong, không có vòng Đạo diễn thứ hai.
        self._mark(
            "render.done",
            (self.package / "render.request").stat().st_mtime_ns + 1_000,
        )
        self.assertEqual(step.status(CONTENT_ID, self.token).state, "done")
        self.assertEqual(len(self.changed_client.calls), 1)

    def test_a_reverted_render_that_fails_again_stays_failed(self):
        step = self._run_changed_round()
        self._fail_after("render.request")
        self.assertEqual(step.status(CONTENT_ID, self.token).state, "pending")
        restored = (self.package / "composition.html").read_bytes()

        self._fail_after("render.request")

        status = step.status(CONTENT_ID, self.token)
        self.assertEqual(status.state, "failed")
        self.assertEqual(status.reason, "static_check")
        self.assertEqual((self.package / "composition.html").read_bytes(), restored)
        self.assertNotIn("director", self._payload())
        for name in self.BACKUP_NAMES:
            self.assertFalse((self.package / name).exists(), name)
        self.assertEqual(len(self.changed_client.calls), 1)

    def test_a_failed_render_without_a_director_block_stays_failed(self):
        (self.package / "render.done").unlink()
        self._mark("render.failed", self.request_ns + 1_000, {"reason": "static_check"})

        status = self.step.status(CONTENT_ID, self.token)

        self.assertEqual(status.state, "failed")
        self.assertEqual(status.reason, "static_check")

    def test_a_failed_rerender_without_backups_stays_failed(self):
        step = self._run_changed_round()
        (self.package / "render.request.pre-director").unlink()
        self._fail_after("render.request")

        status = step.status(CONTENT_ID, self.token)

        self.assertEqual(status.state, "failed")
        self.assertEqual(status.reason, "static_check")
        self.assertNotIn("director_reverted", self._payload())

    # -- F3/F4/F6: hạn cứng một vòng và lỗi trước khi Đạo diễn chạy ------------

    def test_a_failed_director_record_does_not_rerun_the_round(self):
        (self.package / "director.json").symlink_to(self.package / "composition.html")

        self.assertEqual(self.step.status(CONTENT_ID, self.token).state, "done")
        self.assertEqual(len(self.client.calls), 1)

        (self.package / "director.json").unlink()
        self.assertEqual(self.step.status(CONTENT_ID, self.token).state, "done")
        self.assertEqual(len(self.client.calls), 1)
        self.assertFalse((self.package / "director.json").exists())

    def test_reset_clears_the_director_round_and_its_artifacts(self):
        step = self._run_changed_round()
        for name in self.BACKUP_NAMES:
            self.assertTrue((self.package / name).exists(), name)

        step.reset(CONTENT_ID)

        for name in ("director.json", "scene_plan.json", *self.BACKUP_NAMES):
            self.assertFalse((self.package / name).exists(), name)

        # Cùng cặp (kịch bản, giọng) được chạy Đạo diễn lại sau reset.
        self.token = step.start(CONTENT_ID, SCRIPT_DIGEST, NOW)
        self.request_ns = self._write_render_request(self.token)
        self._write_composition()
        self._mark("render.done", self.request_ns + 1)
        step.status(CONTENT_ID, self.token)
        self.assertEqual(len(self.changed_client.calls), 2)

    def test_a_broken_director_import_keeps_the_render_done(self):
        import content as content_package
        import content.render_director  # noqa: F401 — nạp thuộc tính trước khi xoá

        saved = content_package.render_director
        del content_package.render_director
        try:
            with mock.patch.dict(sys.modules, {"content.render_director": None}):
                status = self.step.status(CONTENT_ID, self.token)
        finally:
            content_package.render_director = saved

        self.assertEqual(status.state, "done")
        self.assertFalse((self.package / "director.json").exists())

    def test_a_switch_off_with_a_broken_import_stays_done(self):
        import content as content_package
        import content.render_director  # noqa: F401 — nạp thuộc tính trước khi xoá

        step = self.make_step(environ={"RENDER_DIRECTOR_ENABLED": "0"})
        saved = content_package.render_director
        del content_package.render_director
        try:
            with mock.patch.dict(sys.modules, {"content.render_director": None}):
                status = step.status(CONTENT_ID, self.token)
        finally:
            content_package.render_director = saved

        self.assertEqual(status.state, "done")

    # -- T070 slice 3: quan sát của Đạo diễn đi vào DB review của T063 ----------

    def director_rows(self):
        """Đọc thẳng DB review; trả ``(reviews, scenes)`` dạng dict theo thứ tự ghi."""
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            reviews = [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM video_director_reviews ORDER BY id"
                )
            ]
            scenes = [
                dict(row)
                for row in conn.execute("SELECT * FROM video_director_scenes ORDER BY id")
            ]
        return reviews, scenes

    def test_an_ok_round_is_saved_once_with_its_scenes(self):
        self.assertEqual(self.step.status(CONTENT_ID, self.token).state, "done")

        reviews, scenes = self.director_rows()
        self.assertEqual(len(reviews), 1)
        row = reviews[0]
        self.assertEqual((row["content_id"], row["channel"]), (CONTENT_ID, "vn"))
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["model"], "deepseek-v4.1-flash")
        self.assertEqual(row["prompt_version"], "render-director-v2")
        self.assertIsNone(row["reason"])
        self.assertEqual(
            (row["requests"], row["scenes_reviewed"], row["scenes_changed"]),
            (1, 1, 0),
        )
        self.assertEqual(len(scenes), 1)
        self.assertEqual(
            (
                scenes[0]["review_id"],
                scenes[0]["scene_id"],
                scenes[0]["sequence_ok"],
                scenes[0]["issues"],
                scenes[0]["beats_changed"],
            ),
            (row["id"], "s1", 1, "[]", 0),
        )

        # Lượt status thứ hai không ghi thêm hàng (hạn một vòng).
        self.step.status(CONTENT_ID, self.token)
        self.assertEqual(len(self.director_rows()[0]), 1)

    def test_a_changed_round_is_saved_with_the_labels_and_changed_scene(self):
        reply = json.dumps(
            {
                "scene_id": "s1",
                "sequence_ok": False,
                "issues": ["hien_som", "lo_cau_sau"],
                "beats": self.CHANGED_BEATS,
            }
        )
        step = self.make_step(client=_FakeDirectorClient([reply]))

        self.assertEqual(step.status(CONTENT_ID, self.token).state, "pending")

        reviews, scenes = self.director_rows()
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["status"], "changed")
        self.assertEqual(
            (reviews[0]["scenes_reviewed"], reviews[0]["scenes_changed"]), (1, 1)
        )
        self.assertEqual(
            (scenes[0]["sequence_ok"], scenes[0]["issues"], scenes[0]["beats_changed"]),
            (0, '["hien_som", "lo_cau_sau"]', 1),
        )

    def test_a_skipped_round_is_saved_with_its_reason(self):
        (self.package / "scene_plan.json").unlink()

        self.assertEqual(self.step.status(CONTENT_ID, self.token).state, "done")

        reviews, scenes = self.director_rows()
        self.assertEqual(len(reviews), 1)
        self.assertEqual((reviews[0]["status"], reviews[0]["reason"]), ("skipped", "no_plan"))
        self.assertEqual(scenes, [])

    def test_a_reverted_round_adds_one_reverted_row_without_scenes(self):
        step = self._run_changed_round()
        self._fail_after("render.request")

        self.assertEqual(step.status(CONTENT_ID, self.token).state, "pending")

        reviews, scenes = self.director_rows()
        self.assertEqual([row["status"] for row in reviews], ["changed", "reverted"])
        self.assertEqual(reviews[1]["reason"], "static_check")
        # Chỉ hàng ``changed`` mang cảnh; hàng ``reverted`` không nhân đôi nhãn lỗi.
        self.assertEqual(len(scenes), 1)
        # Hàng ``reverted`` không chép số liệu của vòng ``changed`` (cộng tổng không đếm hai lần).
        self.assertEqual(
            (reviews[1]["requests"], reviews[1]["scenes_reviewed"], reviews[1]["scenes_changed"]),
            (0, 0, 0),
        )

    def test_a_database_failure_keeps_an_ok_render_done_and_warns(self):
        blocked = pathlib.Path(self.tmp.name) / "blocked.db"
        blocked.mkdir()
        step = self.make_step(environ={"VIDEO_REVIEW_STATE_DB": str(blocked)})

        with self.assertLogs(level="WARNING") as logs:
            status = step.status(CONTENT_ID, self.token)

        self.assertEqual(status.state, "done")
        self.assertEqual(self._director()["status"], "ok")
        self.assertTrue(
            any("không ghi được nhận xét" in line for line in logs.output), logs.output
        )

    def test_a_database_failure_keeps_a_changed_round_pending(self):
        blocked = pathlib.Path(self.tmp.name) / "blocked.db"
        blocked.mkdir()
        step = self.make_step(
            environ={"VIDEO_REVIEW_STATE_DB": str(blocked)},
            client=_FakeDirectorClient([_director_reply(self.CHANGED_BEATS)]),
        )

        with self.assertLogs(level="WARNING"):
            status = step.status(CONTENT_ID, self.token)

        self.assertEqual(status.state, "pending")
        self.assertIn(
            "--beat", (self.package / "composition.html").read_text(encoding="utf-8")
        )
        self.assertEqual(self._director()["status"], "changed")

    def test_switch_off_creates_no_database_file(self):
        step = self.make_step(environ={"RENDER_DIRECTOR_ENABLED": "0"})

        self.assertEqual(step.status(CONTENT_ID, self.token).state, "done")

        self.assertFalse(pathlib.Path(self.db_path).exists())


# ---------------------------------------------------------------------------
# T078: bước con (job_step_events), cổng và bằng chứng trong feed Pipeline.
# ---------------------------------------------------------------------------


class StepEventStoreTest(unittest.TestCase):
    """Bảng ``job_step_events``: tạo idempotent, cấu trúc, chống trùng, làm sạch."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.db = str(self.root / "dispatcher.db")
        self.clock = NOW
        self.store = DispatcherStore(self.db, clock=lambda: self.clock)
        self.addCleanup(self.store.close)
        self.store.create(content_id=CONTENT_ID, card_number=7, now=NOW)

    def steps(self, **kwargs):
        return self.store.step_events(CONTENT_ID, **kwargs)

    def test_opening_an_old_database_creates_the_step_table_without_losing_jobs(self):
        self.store.close()
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("DROP TABLE job_step_events")
            conn.commit()
        finally:
            conn.close()

        store = DispatcherStore(self.db)
        self.addCleanup(store.close)

        self.assertIsNotNone(store.get(CONTENT_ID))
        self.assertTrue(
            store.record_step_event(
                CONTENT_ID, step="voice", outcome="started", ref="m1"
            )
        )
        self.assertEqual(len(store.step_events(CONTENT_ID)), 1)

    def test_record_step_event_stores_the_structured_fields(self):
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID,
                step="voice",
                outcome="ok",
                detail="3 scenes",
                ref="m1",
            )
        )

        event = self.steps()[0]
        self.assertEqual(event.content_id, CONTENT_ID)
        self.assertEqual(event.state, NEW)
        self.assertEqual(event.step, "voice")
        self.assertEqual(event.outcome, "ok")
        self.assertEqual(event.attempt, 1)
        self.assertEqual(event.detail, "3 scenes")
        self.assertEqual(event.ref, "m1")
        self.assertEqual(event.at, NOW)
        self.assertGreater(event.id, 0)

    def test_attempt_follows_the_dispatcher_retry_counter(self):
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID, step="render", outcome="failed", detail="boom", ref="m1"
            )
        )
        # Dispatcher._hold tăng bộ đếm của bước sau mỗi lần lỗi.
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=NEW,
                now=NOW,
                step_attempts=1,
                step_key="render",
            )
        )
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID, step="render", outcome="failed", detail="boom", ref="m1"
            )
        )

        self.assertEqual([event.attempt for event in self.steps()], [1, 2])

    def test_five_identical_failures_on_retries_show_five_attempts(self):
        for attempt in range(5):
            self.assertTrue(
                self.store.update(
                    CONTENT_ID,
                    expected_state=NEW,
                    now=NOW,
                    step_attempts=attempt,
                    step_key="render",
                )
            )
            self.assertTrue(
                self.store.record_step_event(
                    CONTENT_ID,
                    step="render",
                    outcome="failed",
                    detail="cùng một lỗi",
                    ref="m1",
                )
            )

        self.assertEqual([event.attempt for event in self.steps()], [1, 2, 3, 4, 5])

    def test_identical_observation_is_not_recorded_twice(self):
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID, step="render", outcome="failed", detail="boom", ref="m1"
            )
        )
        self.assertFalse(
            self.store.record_step_event(
                CONTENT_ID, step="render", outcome="failed", detail="boom", ref="m1"
            )
        )

        self.assertEqual(len(self.steps()), 1)

    def test_a_new_reference_or_outcome_is_a_new_observation(self):
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID, step="render", outcome="failed", ref="m1"
            )
        )
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID, step="render", outcome="failed", ref="m2"
            )
        )
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID, step="render", outcome="ok", ref="m2"
            )
        )

        self.assertEqual(len(self.steps()), 3)

    def test_unknown_step_or_outcome_is_refused(self):
        with self.assertRaises(ValueError):
            self.store.record_step_event(CONTENT_ID, step="deploy", outcome="ok")
        with self.assertRaises(ValueError):
            self.store.record_step_event(CONTENT_ID, step="voice", outcome="maybe")
        self.assertEqual(self.steps(), [])

    def test_missing_job_records_nothing(self):
        self.assertFalse(
            self.store.record_step_event(
                "vn-9999", step="voice", outcome="ok", ref="m1"
            )
        )
        self.assertEqual(self.steps(), [])

    def test_detail_is_sanitized_and_truncated(self):
        self.assertTrue(
            self.store.record_step_event(
                CONTENT_ID,
                step="package_qa",
                outcome="failed",
                detail=(
                    "gọi https://api.example.test/x lỗi tại /srv/ops/secret.db"
                    " chat -1001234567890 user 1234567890"
                    " token=abcdefghijklmnopqrstuvwxyz0123456789 " + "x" * 400
                ),
            )
        )

        detail = self.steps()[0].detail
        self.assertIn("[url]", detail)
        self.assertIn("[path]", detail)
        self.assertIn("[chat]", detail)
        self.assertIn("[token]", detail)
        self.assertNotIn("https://", detail)
        self.assertNotIn("/srv", detail)
        self.assertNotIn("-1001234567890", detail)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", detail)
        self.assertLessEqual(len(detail), 200)

    def test_step_events_are_bounded_and_chronological(self):
        for index in range(5):
            self.assertTrue(
                self.store.record_step_event(
                    CONTENT_ID,
                    step="motion",
                    outcome="ok",
                    detail=f"pass {index}",
                    ref=f"r{index}",
                )
            )

        events = self.steps(limit=2)

        self.assertEqual([event.detail for event in events], ["pass 3", "pass 4"])

    def test_latest_step_events_returns_one_row_per_step(self):
        for step, outcome, ref in (
            ("voice", "started", "a"),
            ("voice", "ok", "b"),
            ("motion", "ok", "c"),
        ):
            self.assertTrue(
                self.store.record_step_event(
                    CONTENT_ID, step=step, outcome=outcome, ref=ref
                )
            )

        latest = self.store.latest_step_events(CONTENT_ID)

        self.assertEqual(
            [(event.step, event.outcome, event.ref) for event in latest],
            [("voice", "ok", "b"), ("motion", "ok", "c")],
        )


class StepRecordingTest(BaseDispatcherTest):
    """Dispatcher ghi bước con từ kết quả/lỗi nó đã có; lỗi ghi không đổi bước chính."""

    def factcheck_steps(self):
        return [
            event
            for event in self.store.step_events(CONTENT_ID)
            if event.step == "factcheck"
        ]

    def test_text_step_records_a_passed_factcheck_gate(self):
        self.tick(self.dispatcher())

        steps = self.factcheck_steps()
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].outcome, "ok")
        self.assertEqual(steps[0].detail, "1/1 claims with two independent sources")
        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)

    def test_text_step_records_a_failed_factcheck_gate_without_blocking(self):
        body = brief_yaml().replace(
            "https://www.britannica.com/biography/Albert-Einstein",
            "https://en.wikipedia.org/wiki/1879",
        )
        self.cards.cards = [
            ContentCard(
                number=7,
                title="Viết kịch bản VN",
                body="## Đầu vào\n\n```yaml\n" + body + "\n```\n",
                labels=("tt:ready", "nv:copywriter-vn", "kenh:vn", CONTENT_LABEL),
            )
        ]

        self.tick(self.dispatcher())

        steps = self.factcheck_steps()
        self.assertEqual([event.outcome for event in steps], ["failed"])
        self.assertEqual(steps[0].detail, "0/1 claims with two independent sources")
        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)

    def test_render_start_records_the_render_step(self):
        self.seed(RENDERING)
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=RENDERING,
                now=NOW,
                render_token=None,
                render_requested_at=None,
            )
        )
        job = self.store.get(CONTENT_ID)
        dispatcher = self.dispatcher(
            script_digest_of=lambda content_id: job.script_hash
        )

        dispatcher._step_start_render(job, NOW, [])

        steps = [
            event
            for event in self.store.step_events(CONTENT_ID)
            if event.step == "render"
        ]
        self.assertEqual([event.outcome for event in steps], ["started"])
        self.assertEqual(steps[0].ref, "token-1")
        self.assertEqual(self.store.get(CONTENT_ID).render_token, "token-1")

    def test_package_step_records_qa_and_frame_review(self):
        class RichPackage(FakePackageStep):
            def run(self, content_id, now):
                self.calls += 1
                return PackageResult(
                    package_hash=self.package_hash,
                    qa={
                        "ok": True,
                        "rules": ["a", "b"],
                        "findings": [
                            {"level": "warning", "code": "w", "message": "m"}
                        ],
                    },
                    frame_review={
                        "status": "reviewed",
                        "frames_reviewed": 6,
                        "scenes_covered": 3,
                        "scenes_total": 3,
                        "avg_score": 4.5,
                    },
                )

        self.package_step = RichPackage()
        self.seed(RENDERED)
        job = self.store.get(CONTENT_ID)

        self.dispatcher()._step_package(job, NOW, [])

        steps = {event.step: event for event in self.store.step_events(CONTENT_ID)}
        self.assertEqual(steps["package_qa"].outcome, "ok")
        self.assertIn("2 rules", steps["package_qa"].detail)
        self.assertIn("1 warnings", steps["package_qa"].detail)
        self.assertEqual(steps["frame_review"].outcome, "ok")
        self.assertIn("6 frames", steps["frame_review"].detail)
        self.assertIn("3/3 scenes", steps["frame_review"].detail)
        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGED)

    def test_failed_package_step_records_a_failed_qa_gate(self):
        self.package_step = FakePackageStep()
        self.package_step.fail_times = 1
        self.seed(RENDERED)
        job = self.store.get(CONTENT_ID)

        with self.assertRaises(StepError):
            self.dispatcher()._step_package(job, NOW, [])

        steps = [
            event
            for event in self.store.step_events(CONTENT_ID)
            if event.step == "package_qa"
        ]
        self.assertEqual([event.outcome for event in steps], ["failed"])
        self.assertIn("QA trượt", steps[0].detail)

    def test_a_broken_step_logger_never_breaks_the_main_step(self):
        with mock.patch.object(
            self.store, "record_step_event", side_effect=RuntimeError("boom")
        ):
            with self.assertLogs(level="WARNING"):
                self.tick(self.dispatcher())

        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)

    def test_a_malformed_package_gate_never_fails_the_step(self):
        class BrokenMapping(dict):
            def get(self, key, default=None):
                raise RuntimeError("boom")

        class BrokenPackage(FakePackageStep):
            def run(self, content_id, now):
                self.calls += 1
                return PackageResult(
                    package_hash=self.package_hash,
                    qa=BrokenMapping(),
                    frame_review=BrokenMapping(),
                )

        self.package_step = BrokenPackage()
        self.seed(RENDERED)
        job = self.store.get(CONTENT_ID)

        with self.assertLogs(level="WARNING"):
            self.dispatcher()._step_package(job, NOW, [])

        self.assertEqual(self.store.get(CONTENT_ID).state, PACKAGED)

    def test_a_factcheck_failure_logs_a_warning_and_keeps_the_step(self):
        with mock.patch(
            "dispatcher._factcheck_observation", side_effect=RuntimeError("boom")
        ):
            with self.assertLogs(level="WARNING"):
                self.tick(self.dispatcher())

        self.assertEqual(self.store.get(CONTENT_ID).state, TEXT_DONE)
        self.assertEqual(self.factcheck_steps(), [])


class ActivityFeedGatesTest(BaseDispatcherTest):
    """Feed giữ version 1, thêm cổng/bước/hash/actor/bằng chứng (T078)."""

    def feed(self, **kwargs):
        return build_activity_feed(
            self.store, NOW, packages_root=str(self.packages), **kwargs
        )

    def test_feed_is_version_two_and_keeps_the_version_one_fields(self):
        self.seed(SCRIPT_REVIEW)
        write_package(self.packages, state="packaged")
        self.store.record_step_event(
            CONTENT_ID,
            step="factcheck",
            outcome="ok",
            detail="1/1 claims with two independent sources",
            ref="brief-1",
        )

        feed = self.feed()

        self.assertEqual(feed["version"], ACTIVITY_FEED_VERSION)
        self.assertEqual(feed["version"], 2)
        job = feed["jobs"][0]
        # Bản 1: các trường cũ vẫn giữ nguyên tên và nghĩa sau khi lên bản 2.
        self.assertEqual(
            {
                "content_id",
                "card_number",
                "title",
                "state",
                "active",
                "stopped",
                "step_attempts",
                "last_error",
                "state_since",
                "created_at",
                "updated_at",
                "brand_guard",
                "approvals",
                "publish_link",
                "events",
            }
            - set(job),
            set(),
        )
        self.assertEqual(job["script_hash"], "sha256:" + "a" * 64)
        self.assertIsNone(job["package_hash"])
        self.assertEqual(job["actor"], "director")
        self.assertEqual(
            set(job["gates"]),
            {
                "fact_check",
                "brand_guard",
                "frame_review",
                "package_qa",
                "script_approval",
                "package_approval",
            },
        )
        self.assertEqual(job["gates"]["fact_check"]["outcome"], "passed")
        self.assertEqual(job["gates"]["fact_check"]["actor"], "ops")
        self.assertEqual(
            job["gates"]["fact_check"]["detail"],
            "1/1 claims with two independent sources",
        )
        self.assertEqual(job["gates"]["brand_guard"]["outcome"], "passed")
        self.assertEqual(job["gates"]["brand_guard"]["score"], 4)
        self.assertFalse(job["gates"]["frame_review"]["recorded"])
        self.assertEqual(
            [step["step"] for step in job["steps"]], ["factcheck"]
        )
        self.assertIn("videoId", job)
        self.assertIn("publishAt", job)

    def test_events_stay_transitions_only_with_unchanged_seconds(self):
        self.store.create(content_id=CONTENT_ID, card_number=7, now=NOW)
        self.clock = NOW + 10
        self.store.update(
            CONTENT_ID, expected_state=NEW, new_state=TEXT_DONE, now=NOW + 10
        )
        self.store.record_step_event(
            CONTENT_ID, step="factcheck", outcome="ok", ref="brief-1"
        )
        self.clock = NOW + 25
        self.store.update(
            CONTENT_ID,
            expected_state=TEXT_DONE,
            new_state=SCRIPT_REVIEW,
            now=NOW + 25,
        )

        job = self.feed()["jobs"][0]

        self.assertEqual(
            [event["to"] for event in job["events"]],
            [NEW, TEXT_DONE, SCRIPT_REVIEW],
        )
        self.assertEqual(job["events"][1]["seconds"], 10)
        self.assertEqual(job["events"][2]["seconds"], 15)
        self.assertEqual(
            [event["actor"] for event in job["events"]],
            ["hermes", "copywriter", "ops"],
        )
        self.assertNotIn("factcheck", [event["to"] for event in job["events"]])

    def test_gates_are_not_recorded_without_observations(self):
        self.seed(PACKAGED)

        gates = self.feed()["jobs"][0]["gates"]

        for key in ("fact_check", "frame_review", "package_qa", "brand_guard"):
            self.assertFalse(gates[key]["recorded"], key)
            self.assertIsNone(gates[key]["outcome"], key)
        self.assertFalse(gates["script_approval"]["recorded"])
        self.assertFalse(gates["package_approval"]["recorded"])

    def test_approval_gates_carry_the_director_actor(self):
        self.seed(SCRIPT_REVIEW)

        def approval_reader(kind, content_id):
            if kind != "script":
                return None
            return {
                "state": "approved",
                "sent_at": NOW - 120,
                "decided_at": NOW - 20,
            }

        gates = self.feed(approval_reader=approval_reader)["jobs"][0]["gates"]

        script = gates["script_approval"]
        self.assertTrue(script["recorded"])
        self.assertEqual(script["outcome"], "approved")
        self.assertEqual(script["actor"], "director")
        self.assertEqual(script["wait_seconds"], 100)
        self.assertEqual(script["at"], NOW - 20)
        self.assertFalse(gates["package_approval"]["recorded"])

    def test_publish_mapping_adds_video_id_and_publish_at(self):
        self.seed(QUEUED)

        job = self.feed(
            publish_reader=lambda content_id: {
                "link": "https://youtu.be/abc123",
                "video_id": "abc123",
                "published_at": NOW - 60,
                "account": "youtube-main",
            }
        )["jobs"][0]

        self.assertEqual(job["videoId"], "abc123")
        self.assertEqual(job["publishAt"], NOW - 60)
        self.assertEqual(job["publish_link"], "https://youtu.be/abc123")

    def test_publish_mapping_remote_id_keeps_the_legacy_publish_link(self):
        self.seed(QUEUED)

        job = self.feed(
            publish_reader=lambda content_id: {
                "remote_id": "abc123",
                "video_id": "abc123",
                "published_at": NOW + 60,
                "account": "youtube-main",
            }
        )["jobs"][0]

        self.assertEqual(job["publish_link"], "abc123")
        self.assertEqual(job["videoId"], "abc123")
        self.assertEqual(job["publishAt"], NOW + 60)
        self.assertEqual(job["publish_account"], "youtube-main")

    def test_publish_mapping_prefers_the_http_link_over_remote_id(self):
        self.seed(QUEUED)

        job = self.feed(
            publish_reader=lambda content_id: {
                "link": "https://youtu.be/abc123",
                "remote_id": "abc123",
            }
        )["jobs"][0]

        self.assertEqual(job["publish_link"], "https://youtu.be/abc123")

    def test_publish_string_id_becomes_video_id_only(self):
        self.seed(QUEUED)

        job = self.feed(publish_reader=lambda content_id: "abc123")["jobs"][0]

        self.assertEqual(job["videoId"], "abc123")
        self.assertIsNone(job["publishAt"])
        self.assertEqual(job["publish_link"], "abc123")

    def test_every_content_observed_step_reaches_the_feed(self):
        # Các bước con chỉ thấy được bên trong content/ (T072 đã merge) phải có mặt
        # trong feed với đúng tên, vai và evidence ref.
        self.seed(RENDERING)
        observed = (
            ("voice", "video-factory"),
            ("motion", "video-factory"),
            ("frame_review", "ops"),
            ("render_director", "video-factory"),
            ("render", "video-factory"),
            ("factcheck", "ops"),
            ("package_qa", "ops"),
        )
        for index, (step, _) in enumerate(observed, start=1):
            self.store.record_step_event(
                CONTENT_ID,
                step=step,
                outcome="ok",
                detail=f"{step} done",
                ref=f"ref-{index}",
            )

        steps = self.feed()["jobs"][0]["steps"]

        self.assertEqual([item["step"] for item in steps], [step for step, _ in observed])
        self.assertEqual(
            [item["actor"] for item in steps], [actor for _, actor in observed]
        )
        self.assertEqual(
            [item["detail"] for item in steps],
            [f"{step} done" for step, _ in observed],
        )

    def test_steps_are_capped_and_marked_truncated(self):
        self.seed(NEW)
        for index in range(5):
            self.store.record_step_event(
                CONTENT_ID,
                step="motion",
                outcome="ok",
                detail=f"pass {index}",
                ref=f"r{index}",
            )

        job = self.feed(max_steps=2)["jobs"][0]

        self.assertTrue(job["steps_truncated"])
        self.assertEqual(
            [step["detail"] for step in job["steps"]], ["pass 3", "pass 4"]
        )

    def test_gates_use_the_latest_observation_even_when_steps_are_capped(self):
        self.seed(NEW)
        self.store.record_step_event(
            CONTENT_ID, step="factcheck", outcome="ok", ref="brief-1"
        )
        for index in range(5):
            self.store.record_step_event(
                CONTENT_ID, step="motion", outcome="ok", ref=f"r{index}"
            )

        job = self.feed(max_steps=2)["jobs"][0]

        self.assertEqual(len(job["steps"]), 2)
        self.assertEqual(job["gates"]["fact_check"]["outcome"], "passed")

    def test_feed_details_are_sanitized(self):
        self.seed(NEW)
        self.store.record_step_event(
            CONTENT_ID,
            step="package_qa",
            outcome="failed",
            detail=(
                "QA https://x.test/a tại /srv/ops/secret.db"
                " -1001234567890 token=abcdefghijklmnopqrstuvwxyz0123456789"
            ),
        )

        rendered = json.dumps(self.feed(), ensure_ascii=False)

        self.assertNotIn("https://x.test", rendered)
        self.assertNotIn("/srv/ops", rendered)
        self.assertNotIn("-1001234567890", rendered)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", rendered)

    def test_mapping_link_accepts_only_http_urls(self):
        self.seed(QUEUED)

        unsafe = self.feed(
            publish_reader=lambda content_id: {
                "link": "javascript:alert(1)",
                "video_id": "abc123",
            }
        )["jobs"][0]
        self.assertIsNone(unsafe["publish_link"])
        self.assertEqual(unsafe["videoId"], "abc123")

        safe = self.feed(
            publish_reader=lambda content_id: {"link": "https://youtu.be/abc123"}
        )["jobs"][0]
        self.assertEqual(safe["publish_link"], "https://youtu.be/abc123")

    def test_steps_carry_the_attempt_number(self):
        self.seed(NEW)
        self.store.record_step_event(CONTENT_ID, step="render", outcome="failed")
        self.assertTrue(
            self.store.update(
                CONTENT_ID,
                expected_state=NEW,
                now=NOW,
                step_attempts=1,
                step_key="render",
            )
        )
        self.store.record_step_event(CONTENT_ID, step="render", outcome="failed")

        steps = self.feed()["jobs"][0]["steps"]

        self.assertEqual([step["attempt"] for step in steps], [1, 2])

    def feed_bytes(self, feed):
        return len(json.dumps(feed, ensure_ascii=False, sort_keys=True).encode("utf-8"))

    def test_feed_is_trimmed_to_the_byte_budget_oldest_steps_first(self):
        for content_id, number in ((CONTENT_ID, 7), (OTHER_CONTENT_ID, 8)):
            self.store.create(
                content_id=content_id, card_number=number, now=NOW + number
            )
            for index in range(5):
                self.store.record_step_event(
                    content_id,
                    step="motion",
                    outcome="ok",
                    detail="x" * 120,
                    ref=f"{content_id}-{index}",
                )
        full = build_activity_feed(self.store, NOW + 100)
        budget = self.feed_bytes(full) - 1

        trimmed = build_activity_feed(self.store, NOW + 100, max_bytes=budget)

        self.assertLessEqual(self.feed_bytes(trimmed), budget)
        jobs = {job["content_id"]: job for job in trimmed["jobs"]}
        self.assertEqual(trimmed["jobs"][0]["content_id"], OTHER_CONTENT_ID)
        self.assertEqual(jobs[CONTENT_ID]["steps"], [])
        self.assertTrue(jobs[CONTENT_ID]["steps_truncated"])
        self.assertGreater(len(jobs[OTHER_CONTENT_ID]["steps"]), 0)

    def test_feed_trims_events_when_steps_are_not_enough(self):
        for content_id, number in ((CONTENT_ID, 7), (OTHER_CONTENT_ID, 8)):
            self.store.create(
                content_id=content_id, card_number=number, now=NOW + number
            )
            self.clock = NOW + number + 1
            self.store.update(
                content_id,
                expected_state=NEW,
                new_state=TEXT_DONE,
                now=NOW + number + 1,
            )
            self.store.update(
                content_id,
                expected_state=TEXT_DONE,
                new_state=SCRIPT_REVIEW,
                now=NOW + number + 2,
                script_request="script-1",
            )
        full = build_activity_feed(self.store, NOW + 100)
        budget = self.feed_bytes(full) - 1

        trimmed = build_activity_feed(self.store, NOW + 100, max_bytes=budget)

        self.assertLessEqual(self.feed_bytes(trimmed), budget)
        jobs = {job["content_id"]: job for job in trimmed["jobs"]}
        self.assertEqual(jobs[CONTENT_ID]["events"], [])
        self.assertTrue(jobs[CONTENT_ID]["events_truncated"])
        self.assertGreater(len(jobs[OTHER_CONTENT_ID]["events"]), 0)

    def test_feed_drops_the_oldest_jobs_when_the_budget_is_tiny(self):
        self.seed(NEW)

        feed = build_activity_feed(self.store, NOW, max_bytes=300)

        self.assertLessEqual(self.feed_bytes(feed), 300)
        self.assertEqual(feed["jobs"], [])
        self.assertTrue(feed["truncated"])


class ActivityFeedDirectorTest(BaseDispatcherTest):
    """Khối ``director`` của feed (T084): trường đã lọc, thiếu/hỏng thì không có khối."""

    def write_director(self, payload, *, content_id=CONTENT_ID):
        directory = self.packages / content_id
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "director.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def feed(self, **kwargs):
        return build_activity_feed(
            self.store, NOW, packages_root=str(self.packages), **kwargs
        )

    def feed_bytes(self, feed):
        return len(json.dumps(feed, ensure_ascii=False, sort_keys=True).encode("utf-8"))

    def test_present_director_record_becomes_a_bounded_block(self):
        self.seed(SCRIPT_REVIEW)
        self.write_director(director_record())

        feed = self.feed()
        director = feed["jobs"][0]["director"]

        self.assertEqual(feed["version"], ACTIVITY_FEED_VERSION)
        self.assertEqual(director["status"], "changed")
        self.assertEqual(director["model"], "deepseek-v4.1-flash")
        self.assertEqual(director["prompt_version"], "render-director-v2")
        self.assertEqual(director["requests"], 5)
        self.assertEqual(director["scenes_reviewed"], 5)
        self.assertEqual(director["scenes_changed"], 2)
        self.assertEqual(
            director["issues"],
            [
                {"label": "hien_som", "count": 2},
                {"label": "khac", "count": 1},
            ],
        )
        self.assertIsNone(director["reason"])
        self.assertEqual(
            director["checked_at"],
            datetime(2026, 11, 20, 8, 15, 30, tzinfo=timezone.utc).timestamp(),
        )
        rendered = json.dumps(director, ensure_ascii=False)
        self.assertNotIn("scene-1", rendered)
        self.assertNotIn("d" * 64, rendered)
        self.assertNotIn(SCRIPT_DIGEST, rendered)
        self.assertNotIn("scenes", director)
        self.assertNotIn("render_request_sha256", director)

    def test_missing_director_file_leaves_the_block_empty(self):
        self.seed(SCRIPT_REVIEW)

        self.assertIsNone(self.feed()["jobs"][0]["director"])
        # Không có packages_root cũng không được ném: feed vẫn dựng như trước.
        without_root = build_activity_feed(self.store, NOW)
        self.assertIsNone(without_root["jobs"][0]["director"])

    def test_corrupt_director_file_never_breaks_the_feed(self):
        self.seed(SCRIPT_REVIEW)
        directory = self.packages / CONTENT_ID
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "director.json"

        for raw in (b"{not json", b'["a", "b"]', b"{}", b'"text"'):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                job = self.feed()["jobs"][0]
                self.assertIsNone(job["director"])
                self.assertEqual(job["content_id"], CONTENT_ID)

    def test_oversize_director_file_is_ignored_with_one_warning(self):
        self.seed(SCRIPT_REVIEW)
        directory = self.packages / CONTENT_ID
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "director.json").write_bytes(
            b"x" * (DIRECTOR_FILE_MAX_BYTES + 1)
        )

        with self.assertLogs("dispatcher", level="WARNING") as logs:
            job = self.feed()["jobs"][0]

        self.assertIsNone(job["director"])
        self.assertIn("quá lớn", "\n".join(logs.output))

    def test_symlinked_director_file_is_ignored(self):
        self.seed(SCRIPT_REVIEW)
        outside = self.root / "outside-director.json"
        outside.write_text(json.dumps(director_record()), encoding="utf-8")
        directory = self.packages / CONTENT_ID
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "director.json").symlink_to(outside)

        self.assertIsNone(self.feed()["jobs"][0]["director"])

    def test_unknown_status_omits_the_whole_block(self):
        self.seed(SCRIPT_REVIEW)
        self.write_director(director_record(status="exploded"))

        self.assertIsNone(self.feed()["jobs"][0]["director"])

    def test_only_closed_issue_labels_are_aggregated(self):
        self.seed(SCRIPT_REVIEW)
        self.write_director(
            director_record(
                issues=[
                    {
                        "scene_id": "scene-1",
                        "labels": ["hien_som", "khong_ton_tai", "khac"],
                        "sequence_ok": False,
                    },
                    {"scene_id": "scene-2", "labels": "hien_som"},
                    {"scene_id": "scene-3", "labels": ["canh_dung_yen"]},
                    "not-a-row",
                ]
            )
        )

        director = self.feed()["jobs"][0]["director"]

        self.assertEqual(
            director["issues"],
            [
                {"label": "canh_dung_yen", "count": 1},
                {"label": "hien_som", "count": 1},
                {"label": "khac", "count": 1},
            ],
        )

    def test_bad_counts_and_unknown_fields_are_dropped_or_nulled(self):
        self.seed(SCRIPT_REVIEW)
        self.write_director(
            director_record(
                requests=True,
                scenes_reviewed=-1,
                scenes_changed=10**9,
                model="https://x.test/model tại /srv/ops/secret.db",
                prompt_version="",
                reason=(
                    "bỏ qua https://x.test/a tại /srv/ops/secret.db"
                    " -1001234567890 " + "dài " * 60
                ),
                checked_at="không-phải-thời-điểm",
            )
        )

        director = self.feed()["jobs"][0]["director"]

        self.assertIsNone(director["requests"])
        self.assertIsNone(director["scenes_reviewed"])
        self.assertIsNone(director["scenes_changed"])
        self.assertIsNone(director["prompt_version"])
        self.assertIsNone(director["checked_at"])
        self.assertIn("[url]", director["model"])
        self.assertIn("[path]", director["model"])
        self.assertNotIn("https://", director["reason"])
        self.assertNotIn("/srv", director["reason"])
        self.assertNotIn("-1001234567890", director["reason"])
        self.assertLessEqual(len(director["reason"]), 120)

    def test_reverted_and_skipped_statuses_are_kept(self):
        self.seed(SCRIPT_REVIEW)
        self.write_director(
            director_record(status="reverted", reason="render_failed", scenes_changed=0)
        )

        reverted = self.feed()["jobs"][0]["director"]
        self.assertEqual(reverted["status"], "reverted")
        self.assertEqual(reverted["reason"], "render_failed")

        self.write_director(director_record(status="skipped", reason="budget"))
        self.assertEqual(self.feed()["jobs"][0]["director"]["status"], "skipped")

    def test_budget_trim_drops_director_blocks_with_the_oldest_steps(self):
        for content_id, number in ((CONTENT_ID, 7), (OTHER_CONTENT_ID, 8)):
            self.store.create(
                content_id=content_id, card_number=number, now=NOW + number
            )
            self.write_director(director_record(), content_id=content_id)
            for index in range(5):
                self.store.record_step_event(
                    content_id,
                    step="motion",
                    outcome="ok",
                    detail="x" * 120,
                    ref=f"{content_id}-{index}",
                )
        full = self.feed()
        budget = self.feed_bytes(full) - 1

        trimmed = self.feed(max_bytes=budget)

        self.assertLessEqual(self.feed_bytes(trimmed), budget)
        jobs = {job["content_id"]: job for job in trimmed["jobs"]}
        self.assertEqual(jobs[CONTENT_ID]["steps"], [])
        self.assertIsNone(jobs[CONTENT_ID]["director"])
        self.assertGreater(len(jobs[OTHER_CONTENT_ID]["steps"]), 0)
        self.assertIsNotNone(jobs[OTHER_CONTENT_ID]["director"])

    def test_budget_trim_drops_a_lone_director_block(self):
        for content_id, number in ((CONTENT_ID, 7), (OTHER_CONTENT_ID, 8)):
            self.store.create(
                content_id=content_id, card_number=number, now=NOW + number
            )
            self.write_director(director_record(), content_id=content_id)
        full = self.feed()
        budget = self.feed_bytes(full) - 1

        trimmed = self.feed(max_bytes=budget)

        self.assertLessEqual(self.feed_bytes(trimmed), budget)
        jobs = {job["content_id"]: job for job in trimmed["jobs"]}
        self.assertIsNone(jobs[CONTENT_ID]["director"])
        self.assertIsNotNone(jobs[OTHER_CONTENT_ID]["director"])

    def test_closed_label_set_matches_the_render_director(self):
        from content import render_director

        self.assertEqual(
            set(DIRECTOR_ISSUE_LABELS), set(render_director.ISSUE_LABELS)
        )


class RenderStepObservationTest(unittest.TestCase):
    """VideoFactoryRenderStep ghi bước con voice/motion/director/render khi có store."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.package = self.root / CONTENT_ID
        self.package.mkdir(parents=True)
        (self.package / "script.yaml").write_text("version: 1\n", encoding="utf-8")
        self.digest = _script_digest(self.root, CONTENT_ID)
        self.assertIsNotNone(self.digest)
        self.video_factory = (
            pathlib.Path(__file__).resolve().parents[2] / "services" / "video-factory"
        )
        self.db = str(pathlib.Path(self.tmp.name) / "dispatcher.db")
        self.clock = NOW
        self.store = DispatcherStore(self.db, clock=lambda: self.clock)
        self.addCleanup(self.store.close)
        self.store.create(content_id=CONTENT_ID, card_number=7, now=NOW)
        self.store.update(
            CONTENT_ID,
            expected_state=NEW,
            new_state=TEXT_DONE,
            now=NOW,
            script_hash=self.digest,
        )
        self.step = VideoFactoryRenderStep(
            self.root,
            video_factory_dir=self.video_factory,
            store=self.store,
            motion_client_factory=lambda **kwargs: object(),
        )

    def steps(self):
        return self.store.step_events(CONTENT_ID)

    def write_voice(self):
        (self.package / "voice.json").write_text(
            json.dumps(
                {"script_hash": self.digest, "scene_durations": {"s1": 2.0}}
            ),
            encoding="utf-8",
        )

    def write_request(self, token, *, voice_digest=None):
        request = self.package / "render.request"
        payload = {"version": 1, "script_hash": self.digest}
        if voice_digest is not None:
            payload["voice_digest"] = voice_digest
        request.write_text(json.dumps(payload), encoding="utf-8")
        request_ns = int(token) + 1_000
        os.utime(request, ns=(request_ns, request_ns))
        return request_ns

    def mark(self, name, ns, payload=None):
        path = self.package / name
        path.write_text(json.dumps(payload or {}), encoding="utf-8")
        os.utime(path, ns=(ns, ns))

    def test_start_records_a_started_voice_step(self):
        token = self.step.start(CONTENT_ID, self.digest, NOW)
        self.step.start(CONTENT_ID, self.digest, NOW + 1)

        steps = [event for event in self.steps() if event.step == "voice"]
        self.assertEqual([event.outcome for event in steps], ["started"])
        self.assertEqual(steps[0].ref, token)

    def test_voice_done_records_voice_ok_then_motion(self):
        token = self.step.start(CONTENT_ID, self.digest, NOW)
        self.mark("voice.done", int(token) + 1)
        self.write_voice()

        with mock.patch("content.motion.run_motion"):
            self.assertEqual(self.step.status(CONTENT_ID, token).state, "pending")

        steps = [(event.step, event.outcome) for event in self.steps()]
        self.assertEqual(steps[0], ("voice", "started"))
        self.assertIn(("voice", "ok"), steps)
        self.assertIn(("motion", "ok"), steps)
        self.assertLess(
            steps.index(("voice", "ok")), steps.index(("motion", "ok"))
        )

    def test_motion_fallback_is_recorded_as_skipped(self):
        token = self.step.start(CONTENT_ID, self.digest, NOW)
        self.mark("voice.done", int(token) + 1)
        self.write_voice()

        with mock.patch(
            "content.motion.run_motion", side_effect=RuntimeError("model lỗi")
        ), mock.patch("content.motion.run_preset"):
            self.step.status(CONTENT_ID, token)

        motion = [event for event in self.steps() if event.step == "motion"]
        self.assertEqual([event.outcome for event in motion], ["skipped"])
        self.assertIn("motion lỗi", motion[0].detail)

    def test_voice_failed_records_the_voice_step(self):
        token = self.step.start(CONTENT_ID, self.digest, NOW)
        self.mark(
            "voice.failed",
            int(token) + 1,
            {"status": "failed", "reason": "too_long"},
        )

        self.assertEqual(self.step.status(CONTENT_ID, token).state, "failed")

        voice = [event for event in self.steps() if event.step == "voice"]
        self.assertEqual([event.outcome for event in voice], ["started", "failed"])

    def test_render_failed_records_the_render_step(self):
        token = self.step.start(CONTENT_ID, self.digest, NOW)
        self.mark("voice.done", int(token) + 1)
        self.write_voice()
        request_ns = self.write_request(token)
        self.mark(
            "render.failed",
            request_ns + 1,
            {"status": "failed", "reason": "render_error"},
        )

        status = self.step.status(CONTENT_ID, token)

        self.assertEqual(status.state, "failed")
        render = [event for event in self.steps() if event.step == "render"]
        self.assertEqual([event.outcome for event in render], ["failed"])
        self.assertIn("render_error", render[0].detail)

    def test_render_done_records_the_render_step(self):
        token = self.step.start(CONTENT_ID, self.digest, NOW)
        self.mark("voice.done", int(token) + 1)
        self.write_voice()
        request_ns = self.write_request(token)
        self.mark("render.done", request_ns + 1)

        self.assertEqual(self.step.status(CONTENT_ID, token).state, "done")

        steps = [(event.step, event.outcome) for event in self.steps()]
        self.assertIn(("render", "ok"), steps)

    def test_director_off_is_recorded_as_skipped_once(self):
        token = self.step.start(CONTENT_ID, self.digest, NOW)
        self.mark("voice.done", int(token) + 1)
        self.write_voice()
        request_ns = self.write_request(token)
        self.mark("render.done", request_ns + 1)

        self.assertEqual(self.step.status(CONTENT_ID, token).state, "done")
        self.assertEqual(self.step.status(CONTENT_ID, token).state, "done")

        director = [
            event for event in self.steps() if event.step == "render_director"
        ]
        self.assertEqual([event.outcome for event in director], ["skipped"])
        self.assertEqual(director[0].detail, "disabled")


class PackagePipelineStepTest(unittest.TestCase):
    """Bước đóng gói thật với runner giả: đọc QA/frame review, lỗi QA có tên luật."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.root.mkdir()

    def make_step(self):
        return PackagePipelineStep(
            out_root=str(self.root), repo_root=str(self.root), environ={}
        )

    def test_qa_failure_reports_the_failed_rules_not_raw_json(self):
        def fake_main(argv, *, environ, transport, out, err):
            print(
                json.dumps(
                    {
                        "content_id": CONTENT_ID,
                        "ok": False,
                        "rules": ["caption", "labels"],
                        "video": None,
                        "findings": [
                            {
                                "rule": "caption",
                                "code": "caption_missing",
                                "level": "error",
                                "message": "Thiếu caption YouTube",
                            },
                            {
                                "rule": "labels",
                                "code": "ai_label",
                                "level": "error",
                                "message": "Thiếu nhãn AI",
                            },
                            {
                                "rule": "caption",
                                "code": "caption_long",
                                "level": "warning",
                                "message": "Caption dài",
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                file=out,
            )
            return 1

        with mock.patch("content.run_package.main", side_effect=fake_main):
            with self.assertRaises(StepError) as raised:
                self.make_step().run(CONTENT_ID, NOW)

        message = str(raised.exception)
        self.assertIn("[caption_missing] Thiếu caption YouTube", message)
        self.assertIn("[ai_label] Thiếu nhãn AI", message)
        self.assertNotIn("caption_long", message)
        self.assertNotIn("{", message)
        self.assertNotIn('"findings"', message)

    def test_qa_failure_falls_back_to_the_output_tail(self):
        def fake_main(argv, *, environ, transport, out, err):
            print("❌ Lỗi model: hết hạn mức", file=err)
            return 3

        with mock.patch("content.run_package.main", side_effect=fake_main):
            with self.assertRaises(StepError) as raised:
                self.make_step().run(CONTENT_ID, NOW)

        self.assertIn("hết hạn mức", str(raised.exception))

    def test_packaged_run_returns_qa_and_frame_review(self):
        def fake_main(argv, *, environ, transport, out, err):
            write_package(self.root, state="packaged")
            print("⚠️  [caption] Caption dài", file=out)
            print(
                json.dumps(
                    {
                        "content_id": CONTENT_ID,
                        "state": "packaged",
                        "package_hash": "sha256:" + "b" * 64,
                        "qa": {
                            "ok": True,
                            "rules": ["a", "b"],
                            "findings": [
                                {"level": "warning", "code": "w", "message": "m"}
                            ],
                        },
                        "frame_review": {
                            "status": "reviewed",
                            "frames_reviewed": 4,
                            "scenes_covered": 2,
                            "scenes_total": 2,
                            "avg_score": 4.5,
                        },
                    },
                    ensure_ascii=False,
                ),
                file=out,
            )
            return 0

        with mock.patch("content.run_package.main", side_effect=fake_main):
            result = self.make_step().run(CONTENT_ID, NOW)

        self.assertEqual(result.qa["ok"], True)
        self.assertEqual(result.qa["rules"], ["a", "b"])
        self.assertEqual(result.frame_review["status"], "reviewed")
        self.assertEqual(
            result.package_hash,
            package.read_manifest(self.root, CONTENT_ID)["package_hash"],
        )

    def test_a_missing_frame_review_is_marked_disabled(self):
        def fake_main(argv, *, environ, transport, out, err):
            write_package(self.root, state="packaged")
            print(json.dumps({"qa": {"ok": True, "rules": []}}), file=out)
            return 0

        with mock.patch("content.run_package.main", side_effect=fake_main):
            result = self.make_step().run(CONTENT_ID, NOW)

        self.assertEqual(
            result.frame_review, {"status": "review_skipped", "reason": "disabled"}
        )

    def test_json_object_parser_skips_warning_lines(self):
        from dispatcher import _json_object_from_output

        self.assertEqual(
            _json_object_from_output('⚠️  [w] cảnh báo\n{"qa": {"ok": true}}\n'),
            {"qa": {"ok": True}},
        )
        self.assertIsNone(_json_object_from_output(""))
        self.assertIsNone(_json_object_from_output("⚠️  chỉ có cảnh báo"))
        self.assertIsNone(_json_object_from_output("{not json"))
        self.assertIsNone(_json_object_from_output("[1, 2]"))


class TransitionActorsTest(unittest.TestCase):
    """Mỗi cặp chuyển trạng thái hợp lệ có đúng một vai thực hiện, không rơi về mặc định."""

    def test_every_allowed_transition_has_an_explicit_actor(self):
        import dispatcher

        roles = {
            "hermes",
            "copywriter",
            "ops",
            "director",
            "video-factory",
            "publisher",
        }
        self.assertIn((None, dispatcher.NEW), dispatcher._TRANSITION_ACTORS)
        for source, targets in dispatcher.ALLOWED_TRANSITIONS.items():
            for target in targets:
                with self.subTest(source=source, target=target):
                    self.assertIn(
                        (source, target), dispatcher._TRANSITION_ACTORS
                    )
                    self.assertIn(
                        dispatcher._TRANSITION_ACTORS[(source, target)], roles
                    )
        self.assertTrue(set(dispatcher._TRANSITION_ACTORS.values()) <= roles)

    def test_rejections_name_the_director_only_from_a_review_step(self):
        import dispatcher

        self.assertEqual(
            dispatcher._TRANSITION_ACTORS[
                (dispatcher.SCRIPT_REVIEW, dispatcher.REJECTED)
            ],
            "director",
        )
        self.assertEqual(
            dispatcher._TRANSITION_ACTORS[
                (dispatcher.PACKAGE_REVIEW, dispatcher.REJECTED)
            ],
            "director",
        )
        self.assertEqual(
            dispatcher._TRANSITION_ACTORS[(dispatcher.NEW, dispatcher.REJECTED)],
            "ops",
        )
