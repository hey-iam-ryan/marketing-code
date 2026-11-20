"""Test CLI ``python3 -m content.run_text`` với client giả: mã thoát, gói và thông báo."""
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import package  # noqa: E402
from content.run_text import (  # noqa: E402
    EXIT_CONFIG,
    EXIT_NEEDS_DIRECTOR,
    EXIT_OK,
    EXIT_QUOTA,
    EXIT_SCRIPT,
    _out_root,
    main,
)
from content.test_text_pipeline import (  # noqa: E402
    ANGLE_MODEL,
    CONTENT_ID,
    REPO_ROOT,
    REVIEWER_MODEL,
    SAMPLE_BRIEF,
    WRITER_MODEL,
    FakeRole,
    angle_response,
    guard_response,
    script_text,
)
from content.llm import QuotaExhausted  # noqa: E402


def clients(writer_responses, reviewer_responses):
    return {
        "writer-vn": FakeRole(WRITER_MODEL, writer_responses, "writer-vn"),
        "reviewer": FakeRole(REVIEWER_MODEL, reviewer_responses, "reviewer"),
    }


class RunTextCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "packages"
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, role_clients, *extra, environ=None):
        argv = [
            "--card",
            str(SAMPLE_BRIEF),
            "--out",
            str(self.root),
            "--content-id",
            CONTENT_ID,
            *extra,
        ]
        return main(
            argv,
            clients=role_clients,
            environ=environ or {},
            out=self.out,
            err=self.err,
        )

    def test_cli_creates_valid_script_with_fake_client(self):
        role_clients = clients([script_text()], [guard_response(4)])
        code = self.run_cli(role_clients)

        self.assertEqual(code, EXIT_OK)
        directory = self.root / CONTENT_ID
        self.assertTrue((directory / "script.yaml").is_file())
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["state"], "draft")
        self.assertTrue(manifest["brand_guard"]["passed"])
        output = self.out.getvalue()
        self.assertIn("writer-vn=1", output)
        self.assertIn("reviewer=1", output)
        self.assertIn("Brand Guard: 4/5", output)
        self.assertIn("1.4 (chính thức)", output)
        self.assertNotIn("OPENROUTER_API_KEY", output + self.err.getvalue())

    def test_cli_reports_request_counts_as_json(self):
        role_clients = clients([script_text()], [guard_response(5)])
        code = self.run_cli(role_clients, "--json")
        self.assertEqual(code, EXIT_OK)
        payload = json.loads(self.out.getvalue())
        self.assertEqual(payload["requests"], {"writer-vn": 1, "reviewer": 1})
        self.assertEqual(payload["brand_guard"]["score"], 5)

    def test_cli_runs_the_injected_angle_step_and_reports_it(self):
        role_clients = clients([script_text()], [guard_response(4)])
        role_clients["angle"] = FakeRole(ANGLE_MODEL, [angle_response(selected=1)], "angle")

        code = self.run_cli(role_clients, "--json")

        self.assertEqual(code, EXIT_OK)
        payload = json.loads(self.out.getvalue())
        self.assertEqual(payload["requests"]["angle"], 1)
        self.assertIn("angle", payload)
        script = (self.root / CONTENT_ID / "script.yaml").read_text(encoding="utf-8")
        self.assertIn("angle:", script)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["angle"]["hook_pattern"], "con-so")

    def test_cli_below_threshold_returns_needs_director(self):
        role_clients = clients(
            [script_text(hook="Gốc"), script_text(hook="Sửa")],
            [guard_response(3), guard_response(3)],
        )
        code = self.run_cli(role_clients)
        self.assertEqual(code, EXIT_NEEDS_DIRECTOR)
        manifest = package.read_manifest(self.root, CONTENT_ID)
        self.assertEqual(manifest["state"], "draft")
        self.assertFalse(manifest["brand_guard"]["passed"])
        self.assertIn("CHƯA đạt", self.out.getvalue())

    def test_cli_quota_returns_distinct_code_and_keeps_package(self):
        role_clients = clients([QuotaExhausted("hết hạn mức free")], [guard_response(4)])
        code = self.run_cli(role_clients)

        self.assertEqual(code, EXIT_QUOTA)
        self.assertFalse((self.root / CONTENT_ID).exists())
        err = self.err.getvalue()
        self.assertIn("hết hạn mức", err)
        self.assertIn("writer-vn=1", err)
        self.assertIn("reviewer=0", err)

    def test_cli_same_vendor_is_config_error(self):
        role_clients = {
            "writer-vn": FakeRole("acme/writer:free", [script_text()], "writer-vn"),
            "reviewer": FakeRole("acme/reviewer:free", [guard_response(4)], "reviewer"),
        }
        code = self.run_cli(role_clients)
        self.assertEqual(code, EXIT_CONFIG)
        self.assertIn("khác hãng", self.err.getvalue())
        self.assertEqual(role_clients["writer-vn"].requests_used, 0)

    def test_cli_script_failure_returns_script_code(self):
        role_clients = clients([script_text(unique=False)], [guard_response(4)])
        code = self.run_cli(role_clients)
        self.assertEqual(code, EXIT_SCRIPT)
        self.assertFalse((self.root / CONTENT_ID).exists())
        self.assertEqual(role_clients["reviewer"].requests_used, 0)

    def test_cli_missing_env_names_key_without_value(self):
        code = main(
            ["--card", str(SAMPLE_BRIEF), "--out", str(self.root)],
            environ={},
            out=self.out,
            err=self.err,
        )
        self.assertEqual(code, EXIT_CONFIG)
        self.assertIn("OPENROUTER_API_KEY", self.err.getvalue())

    def test_cli_unknown_provider_is_config_error(self):
        code = main(
            ["--card", str(SAMPLE_BRIEF), "--out", str(self.root)],
            environ={"TEXT_LLM_PROVIDER": "unknown"},
            out=self.out,
            err=self.err,
        )
        self.assertEqual(code, EXIT_CONFIG)
        self.assertIn("TEXT_LLM_PROVIDER", self.err.getvalue())

    def test_cli_custom_bible_is_recorded(self):
        bible = pathlib.Path(self.tmp.name) / "bible.md"
        bible.write_text(
            "# Channel Bible thử\n\n| Phiên bản | 9.9 |\n\nNội dung chính thức.\n",
            encoding="utf-8",
        )
        role_clients = clients([script_text()], [guard_response(4)])
        code = self.run_cli(role_clients, "--bible", str(bible))
        self.assertEqual(code, EXIT_OK)
        report = json.loads(
            (self.root / CONTENT_ID / "report.json").read_text(encoding="utf-8")
        )
        self.assertEqual(report["bible"]["version"], "9.9")
        self.assertFalse(report["bible"]["draft"])
        self.assertEqual(report["bible"]["path"], str(bible))

    def test_cli_uses_packages_root_env_when_out_is_omitted(self):
        env_root = pathlib.Path(self.tmp.name) / "env-packages"
        role_clients = clients([script_text()], [guard_response(4)])
        code = main(
            ["--card", str(SAMPLE_BRIEF), "--content-id", CONTENT_ID],
            clients=role_clients,
            environ={"PACKAGES_ROOT": str(env_root)},
            out=self.out,
            err=self.err,
        )
        self.assertEqual(code, EXIT_OK)
        self.assertTrue((env_root / CONTENT_ID / "manifest.json").is_file())

    def test_out_root_uses_only_injected_environ(self):
        with mock.patch.dict(os.environ, {"PACKAGES_ROOT": "/real-env-root"}):
            self.assertEqual(_out_root(None, {}), package.DEFAULT_PACKAGES_ROOT)
            self.assertEqual(
                _out_root(None, {"PACKAGES_ROOT": "/injected-root"}),
                pathlib.Path("/injected-root"),
            )

    def test_repo_root_default_points_at_scripts(self):
        self.assertTrue((REPO_ROOT / "scripts" / "scene_script.py").is_file())

    def test_module_invocation_shows_help(self):
        services_ops = pathlib.Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "-m", "content.run_text", "--help"],
            cwd=services_ops,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage: python3 -m content.run_text", result.stdout)


if __name__ == "__main__":
    unittest.main()
