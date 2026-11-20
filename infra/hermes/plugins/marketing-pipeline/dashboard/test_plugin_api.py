"""Test cho API chỉ đọc của plugin Pipeline (TDD).

Phần nạp tệp thuần Python chạy được khi máy không cài FastAPI; test route
được bỏ qua rõ ràng bằng ``unittest.skipUnless`` trong trường hợp đó.

Chạy:
    python3 -m unittest discover -s infra/hermes/plugins/marketing-pipeline/dashboard -p 'test_*.py'
"""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest
from unittest import mock

import plugin_api

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover - chỉ máy không cài FastAPI
    FastAPI = None
    TestClient = None

DASHBOARD_DIR = pathlib.Path(__file__).resolve().parent
CONTENT_ID = "abc-123"


def status_document() -> dict:
    return {
        "version": 1,
        "generated_at": 1700000000.0,
        "counts": {"rendering": 1},
        "jobs": [
            {
                "content_id": CONTENT_ID,
                "card_number": 42,
                "state": "rendering",
                "active": True,
                "minutes_in_state": 7,
                "step_attempts": 1,
                "stopped": False,
                "last_error": None,
                "updated_at": 1700000000.0,
            }
        ],
    }


def activity_document() -> dict:
    return {
        "version": 2,
        "generated_at": 1700000000.0,
        "window_seconds": 604800.0,
        "truncated": False,
        "jobs": [
            {
                "content_id": CONTENT_ID,
                "card_number": 42,
                "title": "Video mẫu",
                "state": "rendering",
                "active": True,
                "stopped": False,
                "step_attempts": 1,
                "last_error": None,
                "state_since": 1699999000.0,
                "created_at": 1699990000.0,
                "updated_at": 1700000000.0,
                "brand_guard": {"score": 4, "threshold": 3, "passed": True},
                "approvals": [],
                "publish_link": None,
                "events": [],
                "events_truncated": False,
            }
        ],
    }


class TempFilesTest(unittest.TestCase):
    """Tạo tệp mẫu trong thư mục tạm ngay trong worktree, không ghi ra /tmp."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(dir=str(DASHBOARD_DIR))
        self.addCleanup(self._tmp.cleanup)
        self.tmp = pathlib.Path(self._tmp.name)

    def write_json(self, name: str, payload: object) -> str:
        path = self.tmp / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return str(path)

    def write_bytes(self, name: str, raw: bytes) -> str:
        path = self.tmp / name
        path.write_bytes(raw)
        return str(path)


class ReadSnapshotTest(TempFilesTest):
    def test_missing_file_reports_missing(self) -> None:
        payload, problem = plugin_api.read_snapshot(
            str(self.tmp / "absent.json"), "status"
        )
        self.assertIsNone(payload)
        self.assertEqual(problem, {"source": "status", "reason": "missing"})

    def test_oversize_file_reports_too_large(self) -> None:
        path = self.write_bytes("big.json", b" " * (plugin_api.MAX_FILE_BYTES + 1))
        payload, problem = plugin_api.read_snapshot(path, "activity")
        self.assertIsNone(payload)
        self.assertEqual(problem, {"source": "activity", "reason": "too_large"})

    def test_file_at_size_limit_is_accepted(self) -> None:
        raw = json.dumps({"version": 1, "jobs": []}).encode("utf-8")
        raw += b" " * (plugin_api.MAX_FILE_BYTES - len(raw))
        path = self.write_bytes("limit.json", raw)
        payload, problem = plugin_api.read_snapshot(path, "status")
        self.assertIsNone(problem)
        assert payload is not None
        self.assertEqual(payload["jobs"], [])

    def test_unreadable_path_reports_unreadable(self) -> None:
        payload, problem = plugin_api.read_snapshot(str(self.tmp), "status")
        self.assertIsNone(payload)
        self.assertEqual(problem, {"source": "status", "reason": "unreadable"})

    def test_invalid_json_reports_invalid_json(self) -> None:
        for raw in (b"{not json", b"[1, 2, 3]", b"", b"true"):
            with self.subTest(raw=raw):
                path = self.write_bytes("broken.json", raw)
                payload, problem = plugin_api.read_snapshot(path, "status")
                self.assertIsNone(payload)
                self.assertEqual(
                    problem, {"source": "status", "reason": "invalid_json"}
                )

    def test_jobs_must_be_a_list(self) -> None:
        path = self.write_json("shape.json", {"version": 1, "jobs": {}})
        payload, problem = plugin_api.read_snapshot(path, "status")
        self.assertIsNone(payload)
        self.assertEqual(problem, {"source": "status", "reason": "invalid_json"})

    def test_bad_version_is_rejected(self) -> None:
        for version in (0, -1, "1", 1.0, True):
            with self.subTest(version=repr(version)):
                path = self.write_json(
                    "version.json", {"version": version, "jobs": []}
                )
                payload, problem = plugin_api.read_snapshot(path, "activity")
                self.assertIsNone(payload)
                self.assertEqual(
                    problem, {"source": "activity", "reason": "bad_version"}
                )

    def test_newer_version_is_accepted(self) -> None:
        # Ops may add fields and bump the version; this reader ignores unknown fields.
        document = dict(status_document(), version=2, extra_field={"x": 1})
        path = self.write_json("status.json", document)
        payload, problem = plugin_api.read_snapshot(path, "status")
        self.assertIsNone(problem)
        self.assertEqual(payload, document)

    def test_activity_version_two_document_is_accepted(self) -> None:
        # Ops writes version 2 since T078; an older version 1 feed must still load.
        for version in (1, 2):
            with self.subTest(version=version):
                document = dict(activity_document(), version=version)
                path = self.write_json("activity.json", document)

                payload, problem = plugin_api.read_snapshot(path, "activity")

                self.assertIsNone(problem)
                self.assertEqual(payload, document)

    def test_feed_with_pipeline_gates_and_steps_is_accepted(self) -> None:
        # T078: the activity feed is version 2 and adds gates/steps/hashes
        # additively. The reader must pass those fields through unchanged.
        job = dict(
            activity_document()["jobs"][0],
            script_hash="sha256:" + "a" * 64,
            package_hash="sha256:" + "b" * 64,
            actor="ops",
            videoId="abc123",
            publishAt=1700000000.0,
            gates={
                "fact_check": {"recorded": True, "outcome": "passed"},
                "package_qa": {"recorded": True, "outcome": "failed"},
            },
            steps=[{"step": "voice", "outcome": "ok", "attempt": 1}],
            steps_truncated=False,
        )
        document = dict(activity_document(), jobs=[job])
        path = self.write_json("activity.json", document)

        payload, problem = plugin_api.read_snapshot(path, "activity")

        self.assertIsNone(problem)
        assert payload is not None
        self.assertEqual(payload["version"], 2)
        stored = payload["jobs"][0]
        self.assertEqual(stored["script_hash"], "sha256:" + "a" * 64)
        self.assertEqual(stored["gates"]["package_qa"]["outcome"], "failed")
        self.assertEqual(stored["steps"][0]["step"], "voice")
        self.assertEqual(stored["videoId"], "abc123")
        self.assertEqual(stored["publishAt"], 1700000000.0)

    def test_feed_with_director_block_is_accepted_unchanged(self) -> None:
        # T084: the Render Director summary is another additive field in version 2.
        # This reader has no job-field whitelist (it passes the snapshot through),
        # so the test pins that the block reaches the dashboard untouched and a job
        # without one stays valid.
        director = {
            "status": "changed",
            "model": "deepseek-v4.1-flash",
            "prompt_version": "render-director-v2",
            "requests": 5,
            "scenes_reviewed": 5,
            "scenes_changed": 2,
            "issues": [{"label": "hien_som", "count": 2}],
            "reason": None,
            "checked_at": 1700000000.0,
        }
        with_director = dict(activity_document()["jobs"][0], director=director)
        without_director = dict(
            activity_document()["jobs"][0], content_id="no-director"
        )
        document = dict(
            activity_document(), jobs=[with_director, without_director]
        )
        path = self.write_json("activity.json", document)

        payload, problem = plugin_api.read_snapshot(path, "activity")

        self.assertIsNone(problem)
        assert payload is not None
        self.assertEqual(payload["version"], 2)
        self.assertEqual(payload["jobs"][0]["director"], director)
        self.assertNotIn("director", payload["jobs"][1])

    def test_valid_file_is_returned_unchanged(self) -> None:
        document = status_document()
        path = self.write_json("status.json", document)
        payload, problem = plugin_api.read_snapshot(path, "status")
        self.assertIsNone(problem)
        self.assertEqual(payload, document)


class JobsPayloadTest(TempFilesTest):
    def test_both_sources_ok(self) -> None:
        status_path = self.write_json("status.json", status_document())
        activity_path = self.write_json("activity.json", activity_document())
        payload = plugin_api.build_jobs_payload(status_path, activity_path)
        self.assertEqual(payload["version"], 1)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["problems"], [])
        self.assertEqual(payload["status"], status_document())
        self.assertEqual(payload["activity"], activity_document())

    def test_one_source_ok(self) -> None:
        status_path = self.write_json("status.json", status_document())
        payload = plugin_api.build_jobs_payload(
            status_path, str(self.tmp / "missing.json")
        )
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["status"], status_document())
        self.assertIsNone(payload["activity"])
        self.assertEqual(
            payload["problems"], [{"source": "activity", "reason": "missing"}]
        )

    def test_no_source_ok(self) -> None:
        payload = plugin_api.build_jobs_payload(
            str(self.tmp / "no-status.json"), str(self.tmp / "no-activity.json")
        )
        self.assertFalse(payload["ok"])
        self.assertIsNone(payload["status"])
        self.assertIsNone(payload["activity"])
        self.assertEqual(
            payload["problems"],
            [
                {"source": "status", "reason": "missing"},
                {"source": "activity", "reason": "missing"},
            ],
        )


class JobPayloadTest(TempFilesTest):
    def test_found_in_activity_with_status_match(self) -> None:
        status_path = self.write_json("status.json", status_document())
        activity_path = self.write_json("activity.json", activity_document())
        payload = plugin_api.build_job_payload(CONTENT_ID, status_path, activity_path)
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["job"], activity_document()["jobs"][0])
        self.assertEqual(payload["status"], status_document()["jobs"][0])

    def test_found_in_activity_without_status_match(self) -> None:
        status_path = self.write_json("status.json", status_document())
        activity = activity_document()
        other = dict(activity["jobs"][0], content_id="other-id")
        activity["jobs"].append(other)
        activity_path = self.write_json("activity.json", activity)
        payload = plugin_api.build_job_payload("other-id", status_path, activity_path)
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["job"]["content_id"], "other-id")
        self.assertIsNone(payload["status"])

    def test_not_found_returns_none(self) -> None:
        status_path = self.write_json("status.json", status_document())
        activity_path = self.write_json("activity.json", activity_document())
        self.assertIsNone(
            plugin_api.build_job_payload("missing-id", status_path, activity_path)
        )

    def test_status_only_job_is_returned(self) -> None:
        # A job that failed long ago can drop out of the 7-day activity window but
        # still be listed in the status snapshot.
        status_path = self.write_json("status.json", status_document())
        payload = plugin_api.build_job_payload(
            CONTENT_ID, status_path, str(self.tmp / "gone.json")
        )
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertIsNone(payload["job"])
        self.assertEqual(payload["status"], status_document()["jobs"][0])


class ContentIdTest(unittest.TestCase):
    def test_valid_ids(self) -> None:
        for value in ("a", "abc-123", "A1_b-2", "0x", "z" * 64):
            with self.subTest(value=value):
                self.assertTrue(plugin_api.is_valid_content_id(value))

    def test_invalid_ids(self) -> None:
        for value in (
            "",
            "-abc",
            "_abc",
            "abc def",
            "a/b",
            "z" * 65,
            "abc.json",
            "abc$",
        ):
            with self.subTest(value=value):
                self.assertFalse(plugin_api.is_valid_content_id(value))


@unittest.skipUnless(
    TestClient is not None and FastAPI is not None and plugin_api.router is not None,
    "FastAPI/TestClient chưa cài nên bỏ qua test route",
)
class RouteTest(TempFilesTest):
    def setUp(self) -> None:
        super().setUp()
        self.status_path = self.write_json("status.json", status_document())
        self.activity_path = self.write_json("activity.json", activity_document())
        self.env = mock.patch.dict(
            "os.environ",
            {
                "PIPELINE_STATUS_FILE": self.status_path,
                "PIPELINE_ACTIVITY_FILE": self.activity_path,
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        app = FastAPI()
        app.include_router(plugin_api.router)
        self.client = TestClient(app)

    def test_jobs_returns_both_sources(self) -> None:
        response = self.client.get("/jobs")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["version"], 1)
        self.assertEqual(body["problems"], [])
        self.assertNotIn(str(self.tmp), response.text)

    def test_job_returns_activity_and_status(self) -> None:
        response = self.client.get(f"/jobs/{CONTENT_ID}")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["job"]["content_id"], CONTENT_ID)
        self.assertEqual(body["status"]["content_id"], CONTENT_ID)
        self.assertNotIn(str(self.tmp), response.text)

    def test_unknown_job_is_404(self) -> None:
        response = self.client.get("/jobs/missing-id")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "not found"})

    def test_invalid_content_id_is_400(self) -> None:
        response = self.client.get("/jobs/-bad")
        self.assertEqual(response.status_code, 400)

    def test_router_has_no_write_routes(self) -> None:
        methods = set()
        for route in plugin_api.router.routes:
            methods.update(getattr(route, "methods", set()))
        self.assertLessEqual(methods, {"GET", "HEAD"})
        self.assertEqual(self.client.post("/jobs").status_code, 405)

    def test_missing_files_do_not_fail_the_route(self) -> None:
        with mock.patch.dict(
            "os.environ",
            {
                "PIPELINE_STATUS_FILE": str(self.tmp / "no-status.json"),
                "PIPELINE_ACTIVITY_FILE": str(self.tmp / "no-activity.json"),
            },
        ):
            response = self.client.get("/jobs")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["ok"])
        self.assertEqual(len(response.json()["problems"]), 2)


if __name__ == "__main__":
    unittest.main()
