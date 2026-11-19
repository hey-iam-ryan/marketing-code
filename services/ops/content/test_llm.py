"""Test client LLM dùng chung: model :free, trần request, hạn mức và khác hãng."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.http import MAX_RESPONSE_BYTES  # noqa: E402
from content.llm import (  # noqa: E402
    DEFAULT_ROLE_MAX_REQUESTS,
    ENV_API_KEY,
    ENV_MOTION_PROVIDER,
    ENV_TEXT_PROVIDER,
    ENV_TEXT_MAX_REQUESTS,
    LLM_TIMEOUT_SECONDS,
    ROLE_MODEL_ENVS,
    BudgetExceeded,
    ChatClient,
    ModelConfigError,
    ModelError,
    QuotaExhausted,
    build_text_clients,
    ensure_distinct_vendors,
    model_vendor,
    role_client_from_env,
)
from content.test_support import FakeTransport, json_body, openrouter_envelope  # noqa: E402

API_URL = "https://openrouter.ai/api/v1/chat/completions"
API_KEY = "test-key-not-real"
WRITER = "meta-llama/llama-test:free"
REVIEWER = "qwen/qwen-test:free"


def make_client(transport, *, model=WRITER, max_requests=2):
    return ChatClient(
        transport, api_key=API_KEY, model=model, max_requests=max_requests, role="test"
    )


class VendorTest(unittest.TestCase):
    def test_vendor_is_first_path_segment_without_free_suffix(self):
        self.assertEqual(model_vendor("meta-llama/llama-3.3-70b-instruct:free"), "meta-llama")
        self.assertEqual(model_vendor("Qwen/Qwen-Test:free"), "qwen")
        self.assertEqual(model_vendor("openrouter/foo:free"), "openrouter")
        self.assertEqual(model_vendor("no-slash:free"), "")

    def test_same_vendor_is_refused(self):
        with self.assertRaises(ModelConfigError) as ctx:
            ensure_distinct_vendors("acme/writer:free", "acme/reviewer:free")
        self.assertIn("khác hãng", str(ctx.exception))

    def test_different_vendors_pass(self):
        ensure_distinct_vendors(WRITER, REVIEWER)

    def test_opencode_models_use_initial_letters_for_vendor(self):
        self.assertEqual(model_vendor("deepseek-v4.1-flash"), "deepseek")
        self.assertEqual(model_vendor("qwen3.8-max"), "qwen")
        ensure_distinct_vendors("deepseek-v4.1-flash", "glm-5.3-flash")
        with self.assertRaises(ModelConfigError):
            ensure_distinct_vendors("deepseek-v4.1-flash", "deepseek-v4-pro")

    def test_missing_vendor_is_refused(self):
        with self.assertRaises(ModelConfigError):
            ensure_distinct_vendors("writer:free", REVIEWER)


class QuotaTest(unittest.TestCase):
    def test_429_raises_quota_and_calls_once(self):
        transport = FakeTransport().add(API_URL, 429, b'{"error": "rate limited"}')
        client = make_client(transport)
        with self.assertRaises(QuotaExhausted):
            client.complete("system", "user")
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(client.requests_used, 1)

    def test_402_is_quota(self):
        transport = FakeTransport().add(API_URL, 402, b'{"error": "payment required"}')
        with self.assertRaises(QuotaExhausted):
            make_client(transport).complete("system", "user")

    def test_free_quota_error_in_envelope_is_quota(self):
        payload = {"error": {"code": 429, "message": "free-models-per-day limit"}}
        transport = FakeTransport().add(API_URL, 200, payload)
        with self.assertRaises(QuotaExhausted):
            make_client(transport).complete("system", "user")

    def test_http_403_with_quota_body_is_quota(self):
        payload = {"error": {"message": "free quota exhausted for today"}}
        transport = FakeTransport().add(API_URL, 403, payload)
        with self.assertRaises(QuotaExhausted):
            make_client(transport).complete("system", "user")
        self.assertEqual(len(transport.calls), 1)

    def test_other_envelope_error_is_model_error(self):
        transport = FakeTransport().add(API_URL, 200, {"error": {"code": 400}})
        with self.assertRaises(ModelError):
            make_client(transport).complete("system", "user")

    def test_request_cap_is_quota_and_never_calls_again(self):
        transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
        client = make_client(transport, max_requests=1)
        self.assertEqual(client.complete("system", "user"), "ok")
        with self.assertRaises(BudgetExceeded) as ctx:
            client.complete("system", "user")
        self.assertIsInstance(ctx.exception, QuotaExhausted)
        self.assertEqual(len(transport.calls), 1)


class KeyTest(unittest.TestCase):
    def test_role_timeouts_match_output_size(self):
        for role, model, timeout in (("writer-vn", WRITER, 600), ("motion", WRITER, 600), ("reviewer", REVIEWER, 180)):
            with self.subTest(role=role):
                transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
                client = role_client_from_env(role, transport, environ={ENV_API_KEY: API_KEY, ROLE_MODEL_ENVS[role]: model})
                client.reply([{"role": "user", "content": "hello"}])
                self.assertEqual(transport.calls[0]["timeout"], timeout)

    def test_text_roles_do_not_request_json_mode(self):
        for role, model in (("writer-vn", WRITER), ("reviewer", REVIEWER)):
            with self.subTest(role=role):
                transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
                client = role_client_from_env(role, transport, environ={ENV_API_KEY: API_KEY, ROLE_MODEL_ENVS[role]: model})
                client.reply([{"role": "user", "content": "hello"}])
                body = json.loads(transport.calls[0]["body"])
                self.assertNotIn("response_format", body)
                self.assertNotIn("provider", body)

    def test_ordinary_404_keeps_original_error(self):
        transport = FakeTransport().add(API_URL, 404, b"")
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        self.assertNotIn("response_format", str(ctx.exception))

    def test_key_only_in_authorization_header_and_never_in_errors(self):
        transport = FakeTransport().add(API_URL, 401, b'{"error": "bad key"}')
        client = make_client(transport)
        with self.assertRaises(ModelError) as ctx:
            client.complete("system", "user")
        self.assertNotIn(API_KEY, str(ctx.exception))
        self.assertNotIn(API_KEY, repr(client))
        call = transport.calls[0]
        self.assertEqual(call["headers"]["Authorization"], f"Bearer {API_KEY}")
        self.assertNotIn(API_KEY, call["body"].decode("utf-8"))
        self.assertNotIn(API_KEY, call["url"])
        self.assertEqual(call["max_bytes"], MAX_RESPONSE_BYTES)

    def test_prompt_messages_are_sent_unchanged_and_response_returned(self):
        transport = FakeTransport().add(API_URL, 200, openrouter_envelope("nội dung"))
        client = make_client(transport)
        self.assertEqual(client.complete("hệ thống", "người dùng"), "nội dung")
        body = json.loads(transport.calls[0]["body"])
        self.assertEqual(body["messages"][0]["content"], "hệ thống")
        self.assertEqual(body["messages"][1]["content"], "người dùng")
        self.assertTrue(body["model"].endswith(":free"))


class OutputTokenBudgetTest(unittest.TestCase):
    def test_none_omits_max_tokens_and_explicit_value_is_preserved(self):
        for value in (None, 1234):
            with self.subTest(value=value):
                transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
                make_client(transport).reply([{"role": "user", "content": "hello"}], max_tokens=value)
                body = json.loads(transport.calls[0]["body"])
                if value is None:
                    self.assertNotIn("max_tokens", body)
                else:
                    self.assertEqual(body["max_tokens"], value)


class ReasoningTest(unittest.TestCase):
    def test_reasoning_effort_is_sent_or_omitted(self):
        for effort in ("low", "medium", "high", None):
            with self.subTest(effort=effort):
                transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
                kwargs = {} if effort == "low" else {"reasoning_effort": effort}
                client = ChatClient(transport, api_key=API_KEY, model=WRITER, **kwargs)
                self.assertEqual(client.complete("system", "user"), "ok")
                body = json.loads(transport.calls[0]["body"])
                if effort is None:
                    self.assertNotIn("reasoning", body)
                else:
                    self.assertEqual(body["reasoning"], {"effort": effort, "exclude": True})

    def test_invalid_effort_is_rejected(self):
        for effort in ("none", "LOW", "", 1, []):
            with self.subTest(effort=effort), self.assertRaises(ModelConfigError):
                ChatClient(FakeTransport(), api_key=API_KEY, model=WRITER, reasoning_effort=effort)

    def test_empty_length_response_reports_budget_without_reasoning_content(self):
        for content in (None, "", "  "):
            for details in (
                {"reasoning_tokens": 4001}, {}, {"reasoning_tokens": "private reasoning"}
            ):
                with self.subTest(content=content, details=details):
                    payload = {
                        "choices": [{
                            "message": {"content": content, "reasoning": "private reasoning"},
                            "finish_reason": "length",
                        }],
                        "usage": {"completion_tokens_details": details},
                    }
                    transport = FakeTransport().add(API_URL, 200, payload)
                    with self.assertRaises(ModelError) as ctx:
                        make_client(transport).complete("system", "user")
                    message = str(ctx.exception)
                    self.assertIn("max_tokens", message)
                    self.assertNotIn("private reasoning", message)
                    if details.get("reasoning_tokens") == 4001:
                        self.assertIn("4001", message)
                    else:
                        self.assertNotIn("reasoning_tokens", message)

    def test_empty_length_without_token_limit_reports_provider_limit(self):
        payload = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
        transport = FakeTransport().add(API_URL, 200, payload)
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).reply([{"role": "user", "content": "hello"}], max_tokens=None)
        self.assertIn("provider", str(ctx.exception))
        self.assertNotIn("tăng ngân sách", str(ctx.exception))

    def test_null_without_length_keeps_original_error(self):
        payload = {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}
        transport = FakeTransport().add(API_URL, 200, payload)
        with self.assertRaisesRegex(ModelError, "nội dung model không phải chuỗi"):
            make_client(transport).complete("system", "user")

    def test_nonempty_length_response_is_returned(self):
        payload = {"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}]}
        transport = FakeTransport().add(API_URL, 200, payload)
        self.assertEqual(make_client(transport).complete("system", "user"), "partial")


class RoleConfigTest(unittest.TestCase):
    def test_role_env_names(self):
        self.assertEqual(ROLE_MODEL_ENVS["writer-vn"], "MODEL_WRITER_VN")
        self.assertEqual(ROLE_MODEL_ENVS["reviewer"], "MODEL_REVIEWER")
        self.assertEqual(ROLE_MODEL_ENVS["cheap"], "MODEL_CHEAP")

    def test_builds_roles_from_named_env_only(self):
        env = {
            ENV_API_KEY: API_KEY,
            "MODEL_WRITER_VN": WRITER,
            "MODEL_REVIEWER": REVIEWER,
            ENV_TEXT_MAX_REQUESTS: "2",
            "UNRELATED": "ignored",
        }
        clients = build_text_clients(
            FakeTransport().add(API_URL, 200, openrouter_envelope("ok")), environ=env
        )
        self.assertEqual(set(clients), {"writer-vn", "reviewer"})
        self.assertEqual(clients["writer-vn"].model, WRITER)
        self.assertEqual(clients["reviewer"].model, REVIEWER)
        self.assertEqual(clients["writer-vn"].remaining_requests, 2)
        self.assertEqual(clients["reviewer"].remaining_requests, 2)
        self.assertNotIn(API_KEY, repr(clients["writer-vn"]))

    def test_default_caps_allow_writer_retries(self):
        env = {
            ENV_API_KEY: API_KEY,
            "MODEL_WRITER_VN": WRITER,
            "MODEL_REVIEWER": REVIEWER,
        }
        clients = build_text_clients(FakeTransport(), environ=env)
        self.assertEqual(
            clients["writer-vn"].remaining_requests,
            DEFAULT_ROLE_MAX_REQUESTS["writer-vn"],
        )
        self.assertGreaterEqual(clients["writer-vn"].remaining_requests, 4)

    def test_missing_key_names_variable_only(self):
        with self.assertRaises(ModelConfigError) as ctx:
            role_client_from_env("writer-vn", FakeTransport(), environ={})
        self.assertIn(ENV_API_KEY, str(ctx.exception))
        self.assertNotIn(API_KEY, str(ctx.exception))

    def test_missing_model_names_variable(self):
        with self.assertRaises(ModelConfigError) as ctx:
            role_client_from_env(
                "reviewer", FakeTransport(), environ={ENV_API_KEY: API_KEY}
            )
        self.assertIn("MODEL_REVIEWER", str(ctx.exception))

    def test_paid_model_is_refused(self):
        env = {
            ENV_API_KEY: API_KEY,
            "MODEL_WRITER_VN": "acme/writer",
            "MODEL_REVIEWER": REVIEWER,
        }
        with self.assertRaises(ModelConfigError):
            build_text_clients(FakeTransport(), environ=env)

    def test_same_vendor_env_is_refused(self):
        env = {
            ENV_API_KEY: API_KEY,
            "MODEL_WRITER_VN": "acme/writer:free",
            "MODEL_REVIEWER": "acme/reviewer:free",
        }
        with self.assertRaises(ModelConfigError) as ctx:
            build_text_clients(FakeTransport(), environ=env)
        self.assertIn("acme", str(ctx.exception))

    def test_bad_request_cap_is_refused(self):
        env = {
            ENV_API_KEY: API_KEY,
            "MODEL_WRITER_VN": WRITER,
            "MODEL_REVIEWER": REVIEWER,
            ENV_TEXT_MAX_REQUESTS: "99",
        }
        with self.assertRaises(ModelConfigError):
            build_text_clients(FakeTransport(), environ=env)


class OpenCodeGoTest(unittest.TestCase):
    URL = "https://opencode.ai/inference/go/openai/v1/chat/completions"

    def setUp(self):
        self.env = {
            ENV_TEXT_PROVIDER: "opencode-go",
            "OPENCODE_API_KEY": API_KEY,
            ENV_API_KEY: "wrong-provider-key",
            "MODEL_WRITER_VN": "deepseek-v4.1-flash",
            "MODEL_REVIEWER": "glm-5.3-flash",
        }

    def test_text_clients_send_to_opencode_without_reasoning(self):
        transport = FakeTransport().add(self.URL, 200, openrouter_envelope("ok"))
        clients = build_text_clients(transport, environ=self.env)
        for client in clients.values():
            self.assertEqual(client.complete("system", "user"), "ok")
        for call in transport.calls:
            self.assertEqual(call["url"], self.URL)
            self.assertEqual(call["headers"]["Authorization"], f"Bearer {API_KEY}")
            self.assertTrue(call["headers"]["User-Agent"])
            self.assertTrue(call["headers"]["x-opencode-session"])
            self.assertNotIn("reasoning", json.loads(call["body"]))

    def test_session_header_is_stable_per_client(self):
        transport = FakeTransport().add(self.URL, 200, openrouter_envelope("ok"))
        client = ChatClient(
            transport, api_key=API_KEY, model="deepseek-v4.1-flash",
            provider="opencode-go", max_requests=2,
        )
        client.complete("system", "user")
        client.complete("system", "user")
        sessions = {call["headers"]["x-opencode-session"] for call in transport.calls}
        self.assertEqual(len(sessions), 1)
        self.assertNotIn(API_KEY, sessions.pop())

    def test_llm_calls_use_long_timeout(self):
        transport = FakeTransport().add("https://openrouter.ai/", 200, openrouter_envelope("ok"))
        ChatClient(transport, api_key=API_KEY, model=WRITER).complete("system", "user")
        self.assertGreaterEqual(transport.calls[0]["timeout"], 120)

    def test_a_call_can_only_tighten_the_transport_timeout(self):
        # Ngân sách còn lại của nơi gọi (review frame) siết timeout, không bao giờ nới.
        transport = FakeTransport().add("https://openrouter.ai/", 200, openrouter_envelope("ok"))
        client = ChatClient(transport, api_key=API_KEY, model=WRITER, max_requests=3)
        client.complete("system", "user", timeout=7.5)
        client.complete("system", "user", timeout=9999)
        client.complete("system", "user")
        self.assertEqual(transport.calls[0]["timeout"], 7.5)
        self.assertEqual(transport.calls[1]["timeout"], LLM_TIMEOUT_SECONDS)
        self.assertEqual(transport.calls[2]["timeout"], LLM_TIMEOUT_SECONDS)

    def test_invalid_call_timeout_is_refused(self):
        transport = FakeTransport().add("https://openrouter.ai/", 200, openrouter_envelope("ok"))
        client = ChatClient(transport, api_key=API_KEY, model=WRITER)
        for value in (0, -1, True, "5", float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    client.complete("system", "user", timeout=value)
        self.assertEqual(transport.calls, [])
        self.assertEqual(client.requests_used, 0)

    def test_openrouter_sends_user_agent_without_session_header(self):
        transport = FakeTransport().add("https://openrouter.ai/", 200, openrouter_envelope("ok"))
        ChatClient(transport, api_key=API_KEY, model=WRITER).complete("system", "user")
        headers = transport.calls[0]["headers"]
        self.assertTrue(headers["User-Agent"])
        self.assertNotIn("x-opencode-session", headers)

    def test_allowlist_accepts_only_named_models(self):
        models = (
            "deepseek-v4.1-flash", "deepseek-v4-pro", "glm-5.3-flash", "glm-5.3",
            "glm-5.2", "kimi-k3.1-pro", "kimi-k3", "kimi-k2.7-code", "qwen3.8-max",
            "qwen3.8-flash", "qwen3.7-plus",
        )
        for model in models:
            with self.subTest(model=model):
                client = ChatClient(FakeTransport(), api_key=API_KEY, model=model, provider="opencode-go")
                self.assertEqual(client.model, model)
        for model in ("deepseek-v4-pro:free", "unlisted-model", "openrouter/model:free"):
            with self.subTest(model=model), self.assertRaises(ModelConfigError):
                ChatClient(FakeTransport(), api_key=API_KEY, model=model, provider="opencode-go")

    def test_provider_and_key_errors_are_safe(self):
        for provider in ("invalid", " openrouter-open "):
            with self.subTest(provider=provider), self.assertRaises(ModelConfigError) as ctx:
                build_text_clients(FakeTransport(), environ={**self.env, ENV_TEXT_PROVIDER: provider})
            self.assertIn(ENV_TEXT_PROVIDER, str(ctx.exception))
        env = {**self.env, "OPENCODE_API_KEY": ""}
        with self.assertRaises(ModelConfigError) as ctx:
            build_text_clients(FakeTransport(), environ=env)
        self.assertIn("OPENCODE_API_KEY", str(ctx.exception))
        self.assertNotIn(API_KEY, str(ctx.exception))

    def test_an_empty_provider_env_defaults_to_openrouter(self):
        # ops.env.example giao TEXT_LLM_PROVIDER=/MOTION_LLM_PROVIDER= (rỗng); biến rỗng
        # phải là mặc định openrouter, không phải lỗi cấu hình.
        for provider in ("", "   ", "\t"):
            with self.subTest(provider=provider):
                env = {
                    **self.env,
                    ENV_TEXT_PROVIDER: provider,
                    "MODEL_WRITER_VN": WRITER,
                    "MODEL_REVIEWER": REVIEWER,
                }
                transport = FakeTransport()
                transport.add(API_URL, 200, openrouter_envelope("ok"))
                transport.add(API_URL, 200, openrouter_envelope("ok"))
                clients = build_text_clients(transport, environ=env)
                for client in clients.values():
                    client.complete("system", "user")
                for call in transport.calls[:2]:
                    self.assertEqual(call["url"], API_URL)

    def test_same_vendor_rejected_without_requests(self):
        env = {**self.env, "MODEL_REVIEWER": "deepseek-v4-pro"}
        transport = FakeTransport()
        with self.assertRaises(ModelConfigError):
            build_text_clients(transport, environ=env)
        self.assertEqual(transport.calls, [])

    def test_opencode_errors_do_not_expose_key_and_keep_quota_handling(self):
        for status, error_type in ((401, ModelError), (429, QuotaExhausted)):
            with self.subTest(status=status):
                transport = FakeTransport().add(self.URL, status, b'{}')
                client = role_client_from_env("writer-vn", transport, environ=self.env)
                with self.assertRaises(error_type) as ctx:
                    client.complete("system", "user")
                self.assertIn("OpenCode Go", str(ctx.exception))
                self.assertNotIn(API_KEY, str(ctx.exception))
                self.assertEqual(client.requests_used, 1)

    def test_other_roles_keep_openrouter(self):
        env = {**self.env, "MODEL_CHEAP": WRITER}
        transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
        client = role_client_from_env("cheap", transport, environ=env)
        self.assertEqual(client.complete("system", "user"), "ok")
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer wrong-provider-key")


class HttpErrorDiagnosticsTest(unittest.TestCase):
    """T059: lỗi HTTP phải nêu provider, model và thông điệp của provider (đã làm sạch)."""

    def test_http_error_includes_provider_model_and_provider_message(self):
        transport = FakeTransport().add(
            API_URL,
            400,
            {"error": {"code": 40001, "message": "No endpoints found for this model"}},
        )
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        message = str(ctx.exception)
        self.assertIn("OpenRouter", message)
        self.assertIn(WRITER, message)
        self.assertIn("No endpoints found for this model", message)
        self.assertNotIn("40001", message)

    def test_provider_message_is_sanitized_and_capped(self):
        noisy = "line one\nline two\t\t" + "x" * 300 + "\x00" + "after"
        transport = FakeTransport().add(API_URL, 500, {"error": {"message": noisy}})
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        message = str(ctx.exception)
        self.assertNotRegex(message, r"[\x00-\x08\x0b-\x1f\x7f]")
        self.assertIn("line one line two", message)
        self.assertNotIn("x" * 201, message)
        self.assertNotIn("after", message)

    def test_only_error_message_is_echoed(self):
        payload = {
            "error": {
                "message": "model not found",
                "metadata": {"request": "SECRET-REQUEST-BODY"},
            },
            "request": {"messages": [{"content": "SECRET-PROMPT"}]},
        }
        transport = FakeTransport().add(API_URL, 404, payload)
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        message = str(ctx.exception)
        self.assertIn("model not found", message)
        self.assertNotIn("SECRET", message)

    def test_string_error_is_not_echoed(self):
        transport = FakeTransport().add(API_URL, 401, {"error": API_KEY})
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        self.assertNotIn(API_KEY, str(ctx.exception))

    def test_key_echoed_in_provider_message_is_redacted(self):
        payload = {"error": {"message": f"invalid key {API_KEY} for this route"}}
        transport = FakeTransport().add(API_URL, 401, payload)
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        message = str(ctx.exception)
        self.assertNotIn(API_KEY, message)
        self.assertIn("invalid key", message)

    def test_token_like_text_in_provider_message_is_redacted(self):
        token = "sk-or-v1-" + "a1B2c3D4" * 6
        payload = {"error": {"message": f"bad credential {token}"}}
        transport = FakeTransport().add(API_URL, 401, payload)
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        self.assertNotIn(token, str(ctx.exception))

    def test_model_slug_in_provider_message_survives_redaction(self):
        slug = "meta-llama/llama-3.3-70b-instruct:free"
        payload = {"error": {"message": f"No endpoints found for {slug}."}}
        transport = FakeTransport().add(API_URL, 404, payload)
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        self.assertIn(slug, str(ctx.exception))

    def test_non_json_error_body_is_not_echoed(self):
        transport = FakeTransport().add(API_URL, 502, b"<html>SECRET bad gateway</html>")
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        message = str(ctx.exception)
        self.assertIn("HTTP 502", message)
        self.assertIn(WRITER, message)
        self.assertNotIn("SECRET", message)
        self.assertNotIn("html", message)

    def test_json_mode_404_reports_real_error_without_asserting_cause(self):
        transport = FakeTransport().add(
            API_URL, 404, {"error": {"message": "No endpoints found for model"}}
        )
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).reply(
                [{"role": "user", "content": "hello"}],
                response_format={"type": "json_object"},
            )
        message = str(ctx.exception)
        self.assertIn("HTTP 404", message)
        self.assertIn("OpenRouter", message)
        self.assertIn(WRITER, message)
        self.assertIn("No endpoints found for model", message)
        self.assertIn("response_format", message)
        self.assertIn("khả năng", message)

    def test_404_without_json_mode_has_no_json_hint(self):
        transport = FakeTransport().add(API_URL, 404, {"error": {"message": "Not Found"}})
        with self.assertRaises(ModelError) as ctx:
            make_client(transport).complete("system", "user")
        message = str(ctx.exception)
        self.assertIn("Not Found", message)
        self.assertIn(WRITER, message)
        self.assertNotIn("response_format", message)

    def test_opencode_go_error_includes_its_model(self):
        transport = FakeTransport().add(
            OpenCodeGoTest.URL, 400, {"error": {"message": "Unknown model"}}
        )
        client = ChatClient(
            transport, api_key=API_KEY, model="deepseek-v4.1-flash", provider="opencode-go"
        )
        with self.assertRaises(ModelError) as ctx:
            client.complete("system", "user")
        message = str(ctx.exception)
        self.assertIn("OpenCode Go", message)
        self.assertIn("deepseek-v4.1-flash", message)
        self.assertIn("Unknown model", message)


NO_ENDPOINTS_PARAMETERS = "No endpoints found that can handle the requested parameters"


class JsonModeFallbackTest(unittest.TestCase):
    """404 do JSON mode không được endpoint nào hỗ trợ: gửi lại một lần, không JSON mode."""

    def _client(self, transport, *, max_requests=2, role="cheap"):
        return ChatClient(
            transport, api_key=API_KEY, model=WRITER, max_requests=max_requests, role=role
        )

    def _transport(self, *responses):
        transport = FakeTransport()
        pending = [
            (status, raw if isinstance(raw, bytes) else json_body(raw))
            for status, raw in responses
        ]
        transport.add_callable(API_URL, lambda call: pending.pop(0))
        return transport

    def test_fallback_returns_second_reply_and_logs_one_warning(self):
        transport = self._transport(
            (404, {"error": {"message": f"{NO_ENDPOINTS_PARAMETERS}."}}),
            (200, openrouter_envelope("kết quả lần hai")),
        )
        client = self._client(transport)
        with self.assertLogs("content.llm", level="WARNING") as logs:
            content = client.complete(
                "hệ thống", "người dùng", response_format={"type": "json_object"}
            )
        self.assertEqual(content, "kết quả lần hai")
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(client.requests_used, 2)
        self.assertEqual(len(logs.output), 1)
        for secret in ("hệ thống", "người dùng", API_KEY):
            self.assertNotIn(secret, logs.output[0])

    def test_retry_payload_is_the_plain_request_without_json_mode(self):
        transport = self._transport(
            (404, {"error": {"message": f"{NO_ENDPOINTS_PARAMETERS}."}}),
            (200, openrouter_envelope("ok")),
        )
        with self.assertLogs("content.llm", level="WARNING"):
            self._client(transport).complete(
                "system", "user", response_format={"type": "json_object"}
            )
        first = json.loads(transport.calls[0]["body"])
        retry = json.loads(transport.calls[1]["body"])
        self.assertEqual(first["response_format"], {"type": "json_object"})
        self.assertEqual(first["provider"], {"require_parameters": True})
        self.assertNotIn("response_format", retry)
        self.assertNotIn("provider", retry)
        self.assertEqual(retry["messages"], first["messages"])
        self.assertEqual(retry["model"], first["model"])

    def test_cap_exhausted_raises_the_original_error_without_retry(self):
        transport = self._transport(
            (404, {"error": {"message": NO_ENDPOINTS_PARAMETERS}}),
        )
        client = self._client(transport, max_requests=1)
        with self.assertRaises(ModelError) as ctx:
            client.complete("system", "user", response_format={"type": "json_object"})
        self.assertIn("HTTP 404", str(ctx.exception))
        self.assertIn(NO_ENDPOINTS_PARAMETERS, str(ctx.exception))
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(client.requests_used, 1)

    def test_other_404_messages_are_not_retried(self):
        for message in ("No endpoints found for this model", "Not Found"):
            with self.subTest(message=message):
                transport = self._transport((404, {"error": {"message": message}}))
                client = self._client(transport)
                with self.assertRaises(ModelError):
                    client.complete(
                        "system", "user", response_format={"type": "json_object"}
                    )
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(client.requests_used, 1)

    def test_second_failure_keeps_todays_model_error(self):
        transport = self._transport(
            (404, {"error": {"message": NO_ENDPOINTS_PARAMETERS}}),
            (404, {"error": {"message": "still no endpoints"}}),
        )
        client = self._client(transport)
        with self.assertLogs("content.llm", level="WARNING"):
            with self.assertRaises(ModelError) as ctx:
                client.complete(
                    "system", "user", response_format={"type": "json_object"}
                )
        self.assertIn("still no endpoints", str(ctx.exception))
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(client.requests_used, 2)

    def test_json_mode_stays_off_for_the_rest_of_the_client(self):
        transport = self._transport(
            (404, {"error": {"message": NO_ENDPOINTS_PARAMETERS}}),
            (200, openrouter_envelope("lần một")),
            (200, openrouter_envelope("lần hai")),
        )
        client = self._client(transport, max_requests=3)
        with self.assertLogs("content.llm", level="WARNING"):
            client.complete("system", "user", response_format={"type": "json_object"})
        self.assertEqual(
            client.complete("system", "user", response_format={"type": "json_object"}),
            "lần hai",
        )
        self.assertNotIn("response_format", json.loads(transport.calls[2]["body"]))
        self.assertEqual(client.requests_used, 3)

    def test_roles_other_than_cheap_never_take_the_fallback(self):
        for role in ("motion", "frame-review", "render-director", "test"):
            with self.subTest(role=role):
                transport = self._transport(
                    (404, {"error": {"message": NO_ENDPOINTS_PARAMETERS}}),
                )
                client = self._client(transport, role=role)
                with self.assertRaises(ModelError):
                    client.complete(
                        "system", "user", response_format={"type": "json_object"}
                    )
                self.assertEqual(len(transport.calls), 1)

    def test_failed_retry_does_not_blame_json_mode(self):
        transport = self._transport(
            (404, {"error": {"message": NO_ENDPOINTS_PARAMETERS}}),
            (404, {"error": {"message": "still no endpoints"}}),
        )
        with self.assertLogs("content.llm", level="WARNING"):
            with self.assertRaises(ModelError) as ctx:
                self._client(transport).complete(
                    "system", "user", response_format={"type": "json_object"}
                )
        self.assertNotIn("response_format", str(ctx.exception))

    def test_opencode_go_never_takes_the_fallback(self):
        transport = self._transport(
            (404, {"error": {"message": NO_ENDPOINTS_PARAMETERS}}),
        )
        client = ChatClient(
            transport,
            api_key=API_KEY,
            model="deepseek-v4.1-flash",
            provider="opencode-go",
            max_requests=2,
        )
        with self.assertRaises(ModelError) as ctx:
            client.complete("system", "user", response_format={"type": "json_object"})
        self.assertIn("OpenCode Go", str(ctx.exception))
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(client.requests_used, 1)


class MotionProviderTest(unittest.TestCase):
    """T052: vai trò motion chọn provider riêng, không đổi provider của dây chuyền chữ."""

    OPENCODE_URL = OpenCodeGoTest.URL

    def env(self, **overrides):
        env = {ENV_API_KEY: API_KEY, "MODEL_MOTION": "acme/motion:free"}
        env.update(overrides)
        return env

    def test_motion_defaults_to_openrouter_free_model(self):
        transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
        client = role_client_from_env("motion", transport, environ=self.env())
        self.assertEqual(
            client.reply(
                [{"role": "user", "content": "kế hoạch"}],
                response_format={"type": "json_object"},
            ),
            "ok",
        )
        call = transport.calls[0]
        self.assertEqual(call["url"], API_URL)
        self.assertEqual(call["headers"]["Authorization"], f"Bearer {API_KEY}")
        self.assertNotIn("x-opencode-session", call["headers"])
        payload = json.loads(call["body"])
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["provider"], {"require_parameters": True})

    def test_motion_provider_selects_opencode_go(self):
        env = self.env(
            MOTION_LLM_PROVIDER="opencode-go",
            OPENCODE_API_KEY="opencode-key-not-real",
            MODEL_MOTION="deepseek-v4.1-flash",
        )
        transport = FakeTransport().add(self.OPENCODE_URL, 200, openrouter_envelope("ok"))
        client = role_client_from_env("motion", transport, environ=env)
        self.assertEqual(client.model, "deepseek-v4.1-flash")
        self.assertEqual(
            client.reply(
                [{"role": "user", "content": "kế hoạch"}],
                response_format={"type": "json_object"},
            ),
            "ok",
        )
        call = transport.calls[0]
        self.assertEqual(call["url"], self.OPENCODE_URL)
        self.assertEqual(call["headers"]["Authorization"], "Bearer opencode-key-not-real")
        self.assertTrue(call["headers"]["x-opencode-session"])
        payload = json.loads(call["body"])
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertNotIn("reasoning", payload)
        self.assertNotIn("provider", payload)

    def test_motion_provider_does_not_change_the_text_chain(self):
        env = self.env(
            MOTION_LLM_PROVIDER="opencode-go",
            OPENCODE_API_KEY="opencode-key-not-real",
            MODEL_MOTION="deepseek-v4.1-flash",
            MODEL_WRITER_VN=WRITER,
            MODEL_REVIEWER=REVIEWER,
        )
        transport = FakeTransport()
        transport.add(API_URL, 200, openrouter_envelope("ok"))
        transport.add(self.OPENCODE_URL, 200, openrouter_envelope("ok"))
        clients = build_text_clients(transport, environ=env)
        for client in clients.values():
            client.complete("system", "user")
        for call in transport.calls[:2]:
            self.assertEqual(call["url"], API_URL)
            self.assertNotIn("x-opencode-session", call["headers"])
        motion = role_client_from_env("motion", transport, environ=env)
        motion.complete("system", "user", response_format={"type": "json_object"})
        self.assertEqual(transport.calls[-1]["url"], self.OPENCODE_URL)

    def test_invalid_motion_provider_is_refused(self):
        for provider in ("invalid", " OPENCODE-GO "):
            with self.subTest(provider=provider), self.assertRaises(ModelConfigError) as ctx:
                role_client_from_env(
                    "motion",
                    FakeTransport(),
                    environ=self.env(MOTION_LLM_PROVIDER=provider),
                )
            self.assertIn(ENV_MOTION_PROVIDER, str(ctx.exception))

    def test_an_empty_motion_provider_env_defaults_to_openrouter(self):
        # ops.env.example giao MOTION_LLM_PROVIDER= (rỗng) và deploy chép nguyên văn;
        # rỗng là mặc định openrouter như README, không làm hỏng cả lượt motion.
        for provider in ("", "   ", "\t"):
            with self.subTest(provider=provider):
                transport = FakeTransport().add(API_URL, 200, openrouter_envelope("ok"))
                client = role_client_from_env(
                    "motion",
                    transport,
                    environ=self.env(MOTION_LLM_PROVIDER=provider),
                )
                self.assertEqual(
                    client.reply(
                        [{"role": "user", "content": "kế hoạch"}],
                        response_format={"type": "json_object"},
                    ),
                    "ok",
                )
                self.assertEqual(transport.calls[0]["url"], API_URL)
                self.assertNotIn("x-opencode-session", transport.calls[0]["headers"])

    def test_opencode_motion_requires_the_opencode_key(self):
        env = self.env(
            MOTION_LLM_PROVIDER="opencode-go",
            MODEL_MOTION="deepseek-v4.1-flash",
        )
        with self.assertRaises(ModelConfigError) as ctx:
            role_client_from_env("motion", FakeTransport(), environ=env)
        self.assertIn("OPENCODE_API_KEY", str(ctx.exception))
        self.assertNotIn(API_KEY, str(ctx.exception))

    def test_opencode_motion_accepts_only_listed_models(self):
        with self.assertRaises(ModelConfigError):
            role_client_from_env(
                "motion",
                FakeTransport(),
                environ=self.env(
                    MOTION_LLM_PROVIDER="opencode-go",
                    OPENCODE_API_KEY="opencode-key-not-real",
                    MODEL_MOTION="unlisted-model",
                ),
            )
        client = role_client_from_env(
            "motion",
            FakeTransport(),
            environ=self.env(
                MOTION_LLM_PROVIDER="opencode-go",
                OPENCODE_API_KEY="opencode-key-not-real",
                MODEL_MOTION="deepseek-v4-pro",
            ),
        )
        self.assertEqual(client.model, "deepseek-v4-pro")

    def test_motion_still_requires_a_free_model_on_openrouter(self):
        with self.assertRaises(ModelConfigError):
            role_client_from_env(
                "motion",
                FakeTransport(),
                environ=self.env(MODEL_MOTION="acme/motion"),
            )


if __name__ == "__main__":
    unittest.main()
