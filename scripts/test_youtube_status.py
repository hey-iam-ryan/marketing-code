"""Kiểm thử Server check ``youtube`` (chỉ đọc trạng thái kênh) với transport giả.

Không gọi mạng, không cần Docker hay token thật. Chạy:

    python3 -m unittest discover -s scripts -p 'test_*.py'
"""
from __future__ import annotations

import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

SCRIPTS = pathlib.Path(__file__).resolve().parent
OPS = SCRIPTS.parent / "services" / "ops"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(OPS))

import youtube_status as ys  # noqa: E402

CLIENT_ID = "client-id.apps.googleusercontent.test"
CLIENT_SECRET = "client-secret-value-do-not-print"
REFRESH_TOKEN = "1//refresh-token-value-do-not-print"
ACCESS_TOKEN = "ya29.access-token-value-do-not-print"
CHANNEL_ID = "UCtestchannelid0000000000"
CHANNEL_TITLE = "Kênh thử nghiệm"

BASE_ENV = {
    ys.YOUTUBE_CLIENT_ID_ENV: CLIENT_ID,
    ys.YOUTUBE_CLIENT_SECRET_ENV: CLIENT_SECRET,
    ys.YOUTUBE_REFRESH_TOKEN_ENV: REFRESH_TOKEN,
}


def token_body(expires_in=3600, token=ACCESS_TOKEN):
    return json.dumps({"access_token": token, "expires_in": expires_in}).encode("utf-8")


def channel_body(
    title=CHANNEL_TITLE,
    channel_id=CHANNEL_ID,
    status=None,
):
    payload = {
        "kind": "youtube#channelListResponse",
        "items": [
            {
                "kind": "youtube#channel",
                "id": channel_id,
                "snippet": {"title": title},
                "status": status
                if status is not None
                else {
                    "privacyStatus": "public",
                    "isLinked": True,
                    "longUploadsStatus": "eligible",
                    "madeForKids": False,
                },
            }
        ],
    }
    return json.dumps(payload).encode("utf-8")


def api_error_body(status, message, reasons):
    return json.dumps(
        {
            "error": {
                "code": status,
                "message": message,
                "errors": [
                    {"message": message, "domain": "youtube.upload", "reason": reason}
                    for reason in reasons
                ],
            }
        }
    ).encode("utf-8")


class FakeTransport:
    """Transport giả ghi lại lời gọi và trả phản hồi định trước."""

    def __init__(self, status=200, body=b"", headers=None, raises=None):
        self.status = status
        self.body = body
        self.headers = dict(headers or {})
        self.raises = raises
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": body,
                "timeout": timeout,
            }
        )
        if self.raises is not None:
            raise self.raises
        return self.status, self.headers, self.body


def empty_queue(_env, _now):
    return {"queues": {"youtube-main": {"present": False, "paused": False, "counts": {}}}}


def probe(env=None, token=None, api=None, queue=None, now=1_800_000_000.0):
    return ys.run_probe(
        BASE_ENV if env is None else env,
        refresh_transport=token or FakeTransport(200, token_body()),
        api_transport=api or FakeTransport(200, channel_body()),
        queue_collector=queue or empty_queue,
        now=now,
    )


def output_of(report):
    """Toàn bộ chữ mà check in ra: JSON của probe + báo cáo Markdown."""
    return json.dumps(report, ensure_ascii=False) + "\n" + ys.format_report(report)


class SuccessTest(unittest.TestCase):
    def test_success_reports_channel_fields_and_ok_verdict(self):
        token = FakeTransport(200, token_body(expires_in=3600))
        api = FakeTransport(200, channel_body())
        report = probe(token=token, api=api)

        self.assertTrue(report["configured"])
        self.assertTrue(report["token"]["ok"])
        self.assertEqual(report["token"]["expires_in"], 3600)
        self.assertEqual(len(token.calls), 1)
        self.assertIn("oauth2.googleapis.com/token", token.calls[0]["url"])

        self.assertEqual(len(api.calls), 1)
        self.assertEqual(api.calls[0]["method"], "GET")
        self.assertEqual(
            api.calls[0]["url"],
            "https://www.googleapis.com/youtube/v3/channels"
            "?part=status,snippet&mine=true",
        )
        self.assertEqual(api.calls[0]["headers"]["Authorization"], f"Bearer {ACCESS_TOKEN}")

        channel = report["channel"]
        self.assertEqual(channel["http_status"], 200)
        self.assertEqual(channel["id"], CHANNEL_ID)
        self.assertEqual(channel["title"], CHANNEL_TITLE)
        self.assertEqual(channel["status"]["privacyStatus"], "public")
        self.assertEqual(channel["status"]["isLinked"], True)
        self.assertEqual(channel["status"]["longUploadsStatus"], "eligible")
        self.assertEqual(channel["status"]["madeForKids"], False)

        verdict = ys.verdict(report)
        self.assertTrue(verdict.startswith("✅"), verdict)
        self.assertIn("upload", verdict)

    def test_no_token_or_secret_appears_in_output(self):
        report = probe()
        text = output_of(report)
        for secret in (REFRESH_TOKEN, CLIENT_SECRET, ACCESS_TOKEN):
            self.assertNotIn(secret, text)
        self.assertNotIn("Bearer", text)

    def test_missing_optional_status_fields_are_omitted(self):
        report = probe(api=FakeTransport(200, channel_body(status={"privacyStatus": "public"})))
        self.assertEqual(report["channel"]["status"], {"privacyStatus": "public"})

    def test_queue_counts_are_reported(self):
        def queue(_env, _now):
            return {
                "queues": {
                    "youtube-main": {
                        "present": True,
                        "paused": False,
                        "counts": {"failed": 2, "sent": 5, "queued": 1},
                    }
                }
            }

        report = probe(queue=queue)
        self.assertEqual(report["queue"]["target"], "youtube-main")
        self.assertEqual(report["queue"]["counts"], {"failed": 2, "sent": 5})
        body = ys.format_report(report)
        self.assertIn("failed=2", body)
        self.assertIn("sent=5", body)


class ApiErrorTest(unittest.TestCase):
    def test_403_suspended_is_suspended_verdict(self):
        api = FakeTransport(
            403,
            api_error_body(
                403,
                "The YouTube account of the authenticated user is suspended.",
                ["forbidden"],
            ),
        )
        report = probe(api=api)
        channel = report["channel"]
        self.assertEqual(channel["http_status"], 403)
        self.assertIn("forbidden", channel["reasons"])
        self.assertIn("suspended", channel["message"])
        verdict = ys.verdict(report)
        self.assertTrue(verdict.startswith("❌"), verdict)
        self.assertIn("đình chỉ", verdict)
        self.assertIn("forbidden", ys.format_report(report))

    def test_403_quota_exceeded_is_unknown_not_suspended(self):
        api = FakeTransport(
            403,
            api_error_body(
                403,
                "The request cannot be completed because you have exceeded your quota.",
                ["quotaExceeded"],
            ),
        )
        report = probe(api=api)
        self.assertIn("quotaExceeded", report["channel"]["reasons"])
        verdict = ys.verdict(report)
        self.assertTrue(verdict.startswith("⚠️"), verdict)
        self.assertIn("hạn mức", verdict)
        self.assertNotIn("đình chỉ", verdict)
        self.assertNotIn("❌", verdict)

    def test_401_is_token_invalid_verdict(self):
        report = probe(
            api=FakeTransport(
                401,
                api_error_body(401, "Invalid Credentials", ["authError"]),
            )
        )
        verdict = ys.verdict(report)
        self.assertTrue(verdict.startswith("❌"), verdict)
        self.assertIn("token", verdict)

    def test_network_error_is_unknown_and_prints_no_raw_message(self):
        api = FakeTransport(raises=OSError("mạng hỏng ya29." + "x" * 20))
        report = probe(api=api)
        verdict = ys.verdict(report)
        self.assertTrue(verdict.startswith("⚠️"), verdict)
        self.assertNotIn("ya29.", output_of(report))


class TokenErrorTest(unittest.TestCase):
    def test_invalid_grant_reports_code_only_and_skips_api(self):
        token = FakeTransport(
            400,
            json.dumps(
                {
                    "error": "invalid_grant",
                    "error_description": "Token has been expired or revoked.",
                    "refresh_token": REFRESH_TOKEN,
                }
            ).encode("utf-8"),
        )
        api = FakeTransport(200, channel_body())
        report = probe(token=token, api=api)

        self.assertFalse(report["token"]["ok"])
        self.assertEqual(report["token"]["error_code"], "invalid_grant")
        self.assertEqual(report["token"]["http_status"], 400)
        self.assertEqual(api.calls, [])
        self.assertFalse(report["channel"]["checked"])
        verdict = ys.verdict(report)
        self.assertTrue(verdict.startswith("❌"), verdict)
        self.assertIn("token", verdict)

        text = output_of(report)
        self.assertIn("invalid_grant", text)
        self.assertNotIn(REFRESH_TOKEN, text)
        self.assertNotIn("expired or revoked", text)

    def test_transient_token_failure_is_unknown(self):
        token = FakeTransport(503, b"<html>backend error</html>")
        api = FakeTransport(200, channel_body())
        report = probe(token=token, api=api)
        self.assertFalse(report["token"]["ok"])
        self.assertEqual(report["token"]["kind"], "transient")
        self.assertEqual(api.calls, [])
        verdict = ys.verdict(report)
        self.assertTrue(verdict.startswith("⚠️"), verdict)
        self.assertNotIn("backend error", output_of(report))


class MissingConfigTest(unittest.TestCase):
    def test_missing_credentials_are_listed_by_name_only(self):
        report = probe(env={})
        self.assertFalse(report["configured"])
        self.assertEqual(
            report["missing"],
            [
                ys.YOUTUBE_CLIENT_ID_ENV,
                ys.YOUTUBE_CLIENT_SECRET_ENV,
                ys.YOUTUBE_REFRESH_TOKEN_ENV,
            ],
        )
        verdict = ys.verdict(report)
        self.assertIn("chưa cấu hình", verdict)
        self.assertIn(ys.YOUTUBE_REFRESH_TOKEN_ENV, ys.format_report(report))

    def test_main_exits_zero_when_credentials_are_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            infra = pathlib.Path(tmp) / "current" / "infra"
            infra.mkdir(parents=True)
            report = probe(env={})
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = ys.main(
                    ["check-9", "120", "0"],
                    env={"DEPLOY_DIR": tmp},
                    run_in_ops=lambda _infra, docker="docker": (report, None),
                )
        self.assertEqual(code, 0)
        text = stdout.getvalue()
        self.assertIn("=====REPORT-BEGIN=====", text)
        self.assertIn("chưa cấu hình", text)
        self.assertIn("=====REPORT-END=====", text)

    def test_main_fails_when_probe_cannot_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            infra = pathlib.Path(tmp) / "current" / "infra"
            infra.mkdir(parents=True)
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = ys.main(
                    [],
                    env={"DEPLOY_DIR": tmp},
                    run_in_ops=lambda _infra, docker="docker": (
                        None,
                        "container ops không chạy",
                    ),
                )
        self.assertEqual(code, 1)
        self.assertIn("❌", stdout.getvalue())


class DockerProbeTest(unittest.TestCase):
    def test_runs_probe_in_ops_with_script_on_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            infra = root / "infra"
            infra.mkdir()
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log = root / "docker.log"
            stub = bin_dir / "docker"
            stub.write_text(
                "#!/usr/bin/env bash\n"
                'printf "%s\\n" "$*" >>"$LOG"\n'
                'if [ "$1 $2" = "compose ps" ]; then echo fake-ops-id; exit 0; fi\n'
                "cat >/dev/null\n"
                "printf 'YOUTUBE_PROBE {\"configured\": false}\\n'\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)
            env_backup = os.environ.get("LOG")
            os.environ["LOG"] = str(log)
            try:
                data, error = ys._run_probe_in_ops(
                    infra, docker=str(stub), source="# probe source\n"
                )
            finally:
                if env_backup is None:
                    os.environ.pop("LOG", None)
                else:
                    os.environ["LOG"] = env_backup
            self.assertIsNone(error)
            self.assertEqual(data, {"configured": False})
            calls = log.read_text(encoding="utf-8").splitlines()
            self.assertIn("compose ps -q --status running ops", calls[0])
            self.assertIn("compose exec -T ops python3 - --probe", calls[1])


class ParseProbeTest(unittest.TestCase):
    def test_reads_the_last_probe_line(self):
        stdout = (
            "cảnh báo\n"
            'YOUTUBE_PROBE {"configured": false}\n'
            'YOUTUBE_PROBE {"configured": true}\n'
        )
        self.assertEqual(ys.parse_probe_output(stdout), {"configured": True})

    def test_ignores_non_json_and_missing_lines(self):
        self.assertIsNone(ys.parse_probe_output("không có gì"))
        self.assertIsNone(ys.parse_probe_output("YOUTUBE_PROBE không-phải-json"))


if __name__ == "__main__":
    unittest.main()
