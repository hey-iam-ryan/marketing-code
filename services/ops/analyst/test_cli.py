"""Kiểm thử CLI ``python3 -m analyst`` bằng transport giả (không có mạng)."""
import io
import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from analyst.__main__ import main  # noqa: E402
from analyst.store import AnalystStore  # noqa: E402
from ops_queue import OpsQueue  # noqa: E402

NOW = 1_800_000_000.0
TOKEN = "ya29.cli-secret-token"


def make_queue(path, published_at):
    queue = OpsQueue(path)
    queue.close()
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO jobs (content_id, account, approved_hash, state, remote_id,"
            " attempts, next_attempt_at, run_at, last_error, updated_at)"
            " VALUES ('c1', 'youtube-main', 'hash', 'sent', 'vid-1', 0, 0, 0, NULL, ?)",
            (published_at,),
        )
        conn.commit()
    finally:
        conn.close()


class FakeTransport:
    def __init__(self, video_status=200, token_response=None):
        self.video_status = video_status
        self.token_response = token_response
        self.requests = []

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append((method, url, dict(headers), body))
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        if path == "/token":
            return self.token_response or (200, {}, json.dumps(
                {"access_token": "refreshed-token"}
            ).encode("utf-8"))
        if path.startswith("/youtube/v3/videos"):
            if self.video_status != 200:
                return self.video_status, {}, json.dumps(
                    {"error": {"errors": [{"reason": "authError"}]}}
                ).encode("utf-8")
            payload = {
                "items": [
                    {
                        "snippet": {"title": "Video CLI"},
                        "statistics": {"viewCount": "10"},
                    }
                ]
            }
        elif path.startswith("/youtube/v3/channels"):
            payload = {"items": [{"statistics": {"subscriberCount": "42"}}]}
        elif path.startswith("/v2/reports"):
            metrics = urllib.parse.parse_qs(parsed.query).get("metrics", [""])[0]
            if "videoThumbnailImpressionsClickRate" in metrics:
                payload = {
                    "columnHeaders": [
                        {"name": "videoThumbnailImpressionsClickRate"}
                    ],
                    "rows": [[4.0]],
                }
            else:
                payload = {
                    "columnHeaders": [
                        {"name": "estimatedMinutesWatched"},
                        {"name": "averageViewPercentage"},
                        {"name": "subscribersGained"},
                    ],
                    "rows": [[30.0, 50.0, 1]],
                }
        else:
            raise AssertionError(path)
        return 200, {}, json.dumps(payload).encode("utf-8")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.db = str(root / "analyst.db")
        self.queue = str(root / "ops.db")
        self.env = {
            "ANALYST_DB": self.db,
            "ANALYST_QUEUES": f"youtube={self.queue}",
            "ANALYST_PROPOSALS_DIR": str(root / "proposals"),
            "REPORT_TIMEZONE": "Asia/Saigon",
        }

    def run_cli(self, argv, transport=None, **env):
        out, err = io.StringIO(), io.StringIO()
        merged = dict(self.env)
        merged.update(env)
        code = main(
            argv,
            env=merged,
            clock=lambda: NOW,
            transport=transport or FakeTransport(),
            stdout=out,
            stderr=err,
        )
        return code, out.getvalue(), err.getvalue()

    def test_collect_dry_run_does_not_need_token_or_write(self):
        make_queue(self.queue, NOW - 4 * 86_400.0)

        code, out, err = self.run_cli(["collect", "--dry-run"])

        self.assertEqual(code, 0)
        self.assertIn("2 checkpoint", out)
        self.assertFalse(pathlib.Path(self.db).exists())
        self.assertEqual(err, "")

    def test_collect_requires_token_name_only(self):
        make_queue(self.queue, NOW - 4 * 86_400.0)

        code, out, err = self.run_cli(["collect"])

        self.assertEqual(code, 2)
        self.assertIn("YOUTUBE_ANALYST_ACCESS_TOKEN", err)
        self.assertNotIn(TOKEN, out + err)

    def test_collect_saves_checkpoints_and_channel(self):
        make_queue(self.queue, NOW - 4 * 86_400.0)

        code, out, err = self.run_cli(["collect"], YOUTUBE_ANALYST_ACCESS_TOKEN=TOKEN)

        self.assertEqual(code, 0, err)
        self.assertIn("2 checkpoint đã lưu", out)
        self.assertNotIn(TOKEN, out + err)
        store = AnalystStore(self.db)
        self.addCleanup(store.close)
        self.assertEqual(
            store.captured_checkpoints("youtube", "vid-1"), {"24h", "72h"}
        )
        self.assertEqual(store.latest_channel_snapshot().subscribers, 42)

    def test_weekly_dry_run_prints_and_writes_nothing(self):
        store = AnalystStore(self.db)
        store.upsert_video("youtube", "vid-1", "youtube-main", NOW - 86_400.0)
        store.save_snapshot(
            "youtube", "vid-1", "72h", NOW, views=100, avg_view_percentage=40.0
        )
        store.close()

        code, out, err = self.run_cli(["weekly", "--dry-run"])

        self.assertEqual(code, 0, err)
        self.assertIn("Phân tích tuần", out)
        self.assertIn("chạy thử", out)
        self.assertFalse(pathlib.Path(self.env["ANALYST_PROPOSALS_DIR"]).exists())

    def test_weekly_missing_db_fails_closed(self):
        code, out, err = self.run_cli(["weekly"])
        self.assertEqual(code, 2)
        self.assertIn("Chưa có DB Analyst", err)

    def test_collect_dry_run_does_not_modify_existing_db(self):
        store = AnalystStore(self.db)
        store.upsert_video("youtube", "vid-1", "youtube-main", NOW - 86_400.0)
        store.save_snapshot(
            "youtube", "vid-1", "72h", NOW, views=10, avg_view_percentage=10.0
        )
        store.close()
        before = pathlib.Path(self.db).read_bytes()
        files_before = sorted(path.name for path in pathlib.Path(self.db).parent.iterdir())

        code, out, err = self.run_cli(["collect", "--dry-run"])

        self.assertEqual(code, 0, err)
        self.assertEqual(pathlib.Path(self.db).read_bytes(), before)
        self.assertEqual(
            sorted(path.name for path in pathlib.Path(self.db).parent.iterdir()),
            files_before,
        )

    def test_collect_records_token_expired_status(self):
        make_queue(self.queue, NOW - 4 * 86_400.0)
        code, out, err = self.run_cli(
            ["collect"],
            transport=FakeTransport(video_status=401),
            YOUTUBE_ANALYST_ACCESS_TOKEN=TOKEN,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("token YouTube hết hạn", out)
        store = AnalystStore(self.db)
        self.addCleanup(store.close)
        self.assertEqual(store.latest_collector_run()["status"], "token_expired")

    def test_collect_uses_refreshed_access_token(self):
        make_queue(self.queue, NOW - 4 * 86_400.0)
        transport = FakeTransport()
        code, out, err = self.run_cli(
            ["collect"],
            transport=transport,
            YOUTUBE_REFRESH_TOKEN="refresh-secret",
            YOUTUBE_CLIENT_ID="client-id",
            YOUTUBE_CLIENT_SECRET="client-secret",
        )
        self.assertEqual(code, 0, err)
        self.assertNotIn("refresh-secret", out + err)
        auth_headers = [
            headers.get("Authorization")
            for method, url, headers, body in transport.requests
            if "Bearer" in headers.get("Authorization", "")
        ]
        self.assertTrue(auth_headers)
        self.assertTrue(all(value == "Bearer refreshed-token" for value in auth_headers))

    def test_weekly_writes_proposal_files_without_llm(self):
        store = AnalystStore(self.db)
        for index in range(1, 4):
            video_id = f"vid-{index}"
            store.upsert_video(
                "youtube", video_id, "youtube-main", NOW - 86_400.0
            )
            store.save_snapshot(
                "youtube",
                video_id,
                "72h",
                NOW,
                views=index * 100,
                avg_view_percentage=index * 10.0,
            )
        store.close()

        code, out, err = self.run_cli(["weekly"])

        self.assertEqual(code, 0, err)
        proposals_dir = pathlib.Path(self.env["ANALYST_PROPOSALS_DIR"])
        files = sorted(path.name for path in proposals_dir.iterdir())
        self.assertEqual(len(files), 2)
        self.assertTrue(any(name.endswith(".json") for name in files))
        self.assertIn("Đề xuất tự học", (proposals_dir / files[0]).read_text(encoding="utf-8") + (proposals_dir / files[1]).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
