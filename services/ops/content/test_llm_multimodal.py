"""Test phần multimodal của ChatClient và vai trò ``frame-review`` (T063).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Transport giả nên không có lời gọi mạng nào; key chỉ là chuỗi giả.
"""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.http import MAX_RESPONSE_BYTES  # noqa: E402
from content.llm import (  # noqa: E402
    DEFAULT_ROLE_MAX_REQUESTS,
    ENV_FRAME_REVIEW_PROVIDER,
    MAX_FRAME_REVIEW_REQUESTS,
    ROLE_MODEL_ENVS,
    ChatClient,
    ModelConfigError,
    ModelError,
    role_client_from_env,
)
from content.test_support import FakeTransport, openrouter_envelope  # noqa: E402

OPENCODE_URL = "https://opencode.ai/inference/go/openai/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
API_KEY = "test-key-not-real"
MODEL = "deepseek-v4.1-flash"
DATA_URI = "data:image/jpeg;base64," + "/9j/4AAQSkZJRgABAQ=="


def payload(messages, status=200, content="ok"):
    transport = FakeTransport()
    transport.add(OPENCODE_URL, status=status, body=openrouter_envelope(content))
    transport.add(OPENROUTER_URL, status=status, body=openrouter_envelope(content))
    client = ChatClient(
        transport,
        api_key=API_KEY,
        model=MODEL,
        provider="opencode-go",
    )
    return transport, client


def sent_messages(transport):
    return json.loads(transport.calls[0]["body"].decode("utf-8"))["messages"]


class MultimodalTest(unittest.TestCase):
    def test_string_content_payload_is_unchanged(self):
        messages = [
            {"role": "system", "content": "Hệ thống"},
            {"role": "user", "content": "Nội dung chữ"},
        ]
        transport, client = payload(messages)
        self.assertEqual(client.reply(messages, max_tokens=10), "ok")
        self.assertEqual(sent_messages(transport), messages)

    def test_image_and_text_parts_are_sent_as_openai_content_parts(self):
        messages = [
            {"role": "system", "content": "Soát hình"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Khung hình của cảnh s1"},
                    {"type": "image_url", "image_url": {"url": DATA_URI}},
                ],
            },
        ]
        transport, client = payload(messages)
        self.assertEqual(client.reply(messages), "ok")
        sent = sent_messages(transport)
        self.assertEqual(sent, messages)
        self.assertIsInstance(sent[1]["content"], list)
        self.assertEqual(sent[1]["content"][1]["image_url"]["url"], DATA_URI)
        body = transport.calls[0]["body"]
        self.assertGreater(len(body), len(DATA_URI))
        # Ảnh không bao giờ vào repr/thông điệp lỗi của client.
        self.assertNotIn("base64", repr(client))
        self.assertNotIn(DATA_URI, str(client))

    def test_parts_are_copied_and_extra_keys_are_dropped(self):
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "a", "extra": "bỏ"},
                    {
                        "type": "image_url",
                        "image_url": {"url": DATA_URI, "detail": "low"},
                        "extra": 1,
                    },
                ],
            }
        ]
        transport, client = payload(messages)
        client.reply(messages)
        sent = sent_messages(transport)
        self.assertEqual(
            sent[0]["content"],
            [
                {"type": "text", "text": "a"},
                {
                    "type": "image_url",
                    "image_url": {"url": DATA_URI, "detail": "low"},
                },
            ],
        )

    def test_invalid_parts_are_refused_without_echoing_content(self):
        cases = [
            [{"role": "user", "content": [{"type": "audio", "text": "x"}]}],
            [{"role": "user", "content": [{"type": "text", "text": 3}]}],
            [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://example.com/x.jpg"},
                        }
                    ],
                }
            ],
            [{"role": "user", "content": [{"type": "image_url", "image_url": {}}]}],
            [{"role": "user", "content": []}],
            [{"role": "user", "content": 5}],
            ["không phải mapping"],
        ]
        for messages in cases:
            with self.subTest(messages=messages):
                transport, client = payload(messages)
                with self.assertRaises(ValueError) as caught:
                    client.reply(messages)
                text = str(caught.exception)
                self.assertNotIn("example.com", text)
                self.assertNotIn("base64", text)
                self.assertEqual(transport.calls, [])

    def test_network_error_does_not_leak_image_or_key(self):
        def exploding(method, url, headers, data, timeout, max_bytes):
            raise RuntimeError(DATA_URI + " " + API_KEY)

        client = ChatClient(
            exploding,
            api_key=API_KEY,
            model=MODEL,
            provider="opencode-go",
        )
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "x"},
                    {"type": "image_url", "image_url": {"url": DATA_URI}},
                ],
            }
        ]
        with self.assertRaises(ModelError) as caught:
            client.reply(messages)
        text = str(caught.exception)
        self.assertNotIn("base64", text)
        self.assertNotIn(API_KEY, text)


class FrameReviewRoleTest(unittest.TestCase):
    def env(self, **overrides):
        values = {
            "MODEL_FRAME_REVIEW": MODEL,
            "OPENCODE_API_KEY": API_KEY,
            ENV_FRAME_REVIEW_PROVIDER: "",
        }
        values.update(overrides)
        return values

    def test_role_is_registered(self):
        self.assertEqual(ROLE_MODEL_ENVS["frame-review"], "MODEL_FRAME_REVIEW")
        self.assertGreaterEqual(DEFAULT_ROLE_MAX_REQUESTS["frame-review"], 3)

    def test_default_provider_is_opencode_go(self):
        transport = FakeTransport()
        transport.add(OPENCODE_URL, body=openrouter_envelope("ok"))
        client = role_client_from_env(
            "frame-review", transport, environ=self.env()
        )
        self.assertEqual(client.model, MODEL)
        self.assertEqual(client.reply([{"role": "user", "content": "x"}]), "ok")
        call = transport.calls[0]
        self.assertTrue(call["url"].startswith(OPENCODE_URL))
        self.assertIn("x-opencode-session", call["headers"])
        self.assertEqual(call["headers"]["Authorization"], f"Bearer {API_KEY}")

    def test_openrouter_can_be_selected_explicitly(self):
        transport = FakeTransport()
        transport.add(OPENROUTER_URL, body=openrouter_envelope("ok"))
        client = role_client_from_env(
            "frame-review",
            transport,
            environ=self.env(
                **{
                    ENV_FRAME_REVIEW_PROVIDER: "openrouter",
                    "MODEL_FRAME_REVIEW": "acme/vision:free",
                    "OPENROUTER_API_KEY": API_KEY,
                }
            ),
        )
        self.assertEqual(client.reply([{"role": "user", "content": "x"}]), "ok")
        self.assertTrue(transport.calls[0]["url"].startswith(OPENROUTER_URL))

    def test_invalid_provider_and_missing_model_are_config_errors(self):
        with self.assertRaises(ModelConfigError) as caught:
            role_client_from_env(
                "frame-review",
                FakeTransport(),
                environ=self.env(**{ENV_FRAME_REVIEW_PROVIDER: "acme"}),
            )
        self.assertIn(ENV_FRAME_REVIEW_PROVIDER, str(caught.exception))
        with self.assertRaises(ModelConfigError) as caught:
            role_client_from_env(
                "frame-review", FakeTransport(), environ=self.env(MODEL_FRAME_REVIEW="")
            )
        self.assertIn("MODEL_FRAME_REVIEW", str(caught.exception))

    def test_model_allow_list_is_enforced_for_opencode_go(self):
        with self.assertRaises(ModelConfigError):
            role_client_from_env(
                "frame-review",
                FakeTransport(),
                environ=self.env(MODEL_FRAME_REVIEW="unlisted-model"),
            )

    def test_request_cap_is_configurable_and_bounded(self):
        client = role_client_from_env(
            "frame-review",
            FakeTransport(),
            environ=self.env(FRAME_REVIEW_MAX_REQUESTS="5"),
        )
        self.assertEqual(client.remaining_requests, 5)
        with self.assertRaises(ModelConfigError):
            role_client_from_env(
                "frame-review",
                FakeTransport(),
                environ=self.env(
                    FRAME_REVIEW_MAX_REQUESTS=str(MAX_FRAME_REVIEW_REQUESTS + 1)
                ),
            )
        with self.assertRaises(ModelConfigError):
            role_client_from_env(
                "frame-review",
                FakeTransport(),
                environ=self.env(FRAME_REVIEW_MAX_REQUESTS="0"),
            )


if __name__ == "__main__":
    unittest.main()
