"""Kiểm thử scripts/hermes_policy.py: allowlist toolset Telegram/CLI, tắt toàn cục,
chính sách Kanban và giới hạn context của phiên.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import hermes_policy  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "infra" / "hermes" / "config.example.yaml"

GOOD = """\
skills:
  external_dirs: [/opt/skills]
platform_toolsets:
  cli: [skills, todo, mcp-github]
  telegram: [skills, todo, mcp-github, mcp-ops]
mcp_servers:
  github:
    url: https://example.invalid/mcp/
compression:
  threshold_tokens: 64000
  idle_compact_after_seconds: 21600
  proactive_prune_tokens: 48000
kanban:
  dispatch_in_gateway: false
  review_dispatch: false
  auto_decompose: false
  dispatch_profiles: []
agent:
  disabled_toolsets: [terminal, file, code_execution]
"""

KANBAN_DISPATCH_LABEL = "Kanban tắt dispatcher (gateway và review)"
KANBAN_ORCHESTRATION_LABEL = "Kanban không tự decompose và không nhận thẻ"
COMPRESSION_THRESHOLD_LABEL = "Compression có trần token tuyệt đối"
COMPRESSION_IDLE_LABEL = "Compression nén phiên im lâu khi quay lại"
COMPRESSION_PRUNE_LABEL = "Compression dọn tool result cũ sớm"
COMPRESSION_LABELS = (
    COMPRESSION_THRESHOLD_LABEL,
    COMPRESSION_IDLE_LABEL,
    COMPRESSION_PRUNE_LABEL,
)
COMPRESSION_BLOCK = (
    "compression:\n"
    "  threshold_tokens: 64000\n"
    "  idle_compact_after_seconds: 21600\n"
    "  proactive_prune_tokens: 48000\n"
)


class HermesPolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / "config.yaml"

    def check(self, text):
        self.path.write_text(text, encoding="utf-8")
        return hermes_policy.check_config(self.path)

    def failed(self, results):
        return [label for status, label, _ in results if status == "FAIL"]

    def test_repo_config_is_safe(self):
        results = hermes_policy.check_config(EXAMPLE)
        self.assertEqual([], self.failed(results))
        self.assertEqual(8, len(results))

    def test_good_minimal_config(self):
        results = self.check(GOOD)
        self.assertEqual([], self.failed(results))

    def test_telegram_terminal_rejected(self):
        results = self.check(GOOD.replace("telegram: [skills, todo, mcp-github, mcp-ops]",
                                          "telegram: [skills, todo, terminal]"))
        self.assertIn("Toolset Telegram chỉ gồm allowlist an toàn", self.failed(results))

    def test_cli_preset_rejected(self):
        results = self.check(GOOD.replace("cli: [skills, todo, mcp-github]", "cli: [hermes-cli]"))
        self.assertIn("Toolset CLI chỉ gồm allowlist an toàn", self.failed(results))

    def test_block_list_is_parsed(self):
        text = GOOD.replace("  telegram: [skills, todo, mcp-github, mcp-ops]",
                            "  telegram:\n    - skills\n    - todo\n    - mcp-github")
        results = self.check(text)
        self.assertEqual([], self.failed(results))

    def test_block_list_with_bad_tool_rejected(self):
        text = GOOD.replace("  telegram: [skills, todo, mcp-github, mcp-ops]",
                            "  telegram:\n    - skills\n    - file")
        results = self.check(text)
        self.assertIn("Toolset Telegram chỉ gồm allowlist an toàn", self.failed(results))

    def test_missing_cli_rejected(self):
        text = GOOD.replace("  cli: [skills, todo, mcp-github]\n", "")
        results = self.check(text)
        self.assertIn("Toolset CLI chỉ gồm allowlist an toàn", self.failed(results))

    def test_missing_global_disable_rejected(self):
        text = GOOD.replace("agent:\n  disabled_toolsets: [terminal, file, code_execution]\n", "")
        results = self.check(text)
        self.assertIn("Agent tắt terminal/file/execute_code toàn cục", self.failed(results))

    def test_partial_global_disable_rejected(self):
        text = GOOD.replace("disabled_toolsets: [terminal, file, code_execution]",
                            "disabled_toolsets: [terminal, file]")
        results = self.check(text)
        self.assertIn("Agent tắt terminal/file/execute_code toàn cục", self.failed(results))

    def test_empty_lists_rejected(self):
        results = self.check(GOOD.replace("cli: [skills, todo, mcp-github]", "cli: []"))
        self.assertIn("Toolset CLI chỉ gồm allowlist an toàn", self.failed(results))

    def test_duplicate_top_level_agent_rejected(self):
        results = self.check(GOOD + "agent:\n  max_turns: 5\n")
        self.assertEqual(8, len(self.failed(results)))

    def test_duplicate_top_level_platform_toolsets_rejected(self):
        results = self.check(GOOD + "platform_toolsets:\n  cli: [skills]\n")
        self.assertEqual(8, len(self.failed(results)))

    def test_kanban_dispatch_enabled_rejected(self):
        results = self.check(GOOD.replace("dispatch_in_gateway: false", "dispatch_in_gateway: true"))
        self.assertIn(KANBAN_DISPATCH_LABEL, self.failed(results))

    def test_kanban_quoted_false_rejected(self):
        # Hermes reads a quoted "false" as a non-empty string, which is truthy.
        for quoted in ('"false"', "'false'", '"0"', "no", "0", "~"):
            with self.subTest(value=quoted):
                results = self.check(
                    GOOD.replace("dispatch_in_gateway: false", "dispatch_in_gateway: " + quoted)
                )
                self.assertIn(KANBAN_DISPATCH_LABEL, self.failed(results))

    def test_kanban_dispatch_missing_rejected(self):
        text = GOOD.replace("  dispatch_in_gateway: false\n", "")
        results = self.check(text)
        self.assertIn(KANBAN_DISPATCH_LABEL, self.failed(results))

    def test_kanban_section_missing_rejected(self):
        text = GOOD.replace(
            "kanban:\n"
            "  dispatch_in_gateway: false\n"
            "  review_dispatch: false\n"
            "  auto_decompose: false\n"
            "  dispatch_profiles: []\n",
            "",
        )
        results = self.check(text)
        self.assertEqual([KANBAN_DISPATCH_LABEL, KANBAN_ORCHESTRATION_LABEL], self.failed(results))

    def test_kanban_review_dispatch_enabled_rejected(self):
        results = self.check(GOOD.replace("review_dispatch: false", "review_dispatch: true"))
        self.assertIn(KANBAN_DISPATCH_LABEL, self.failed(results))

    def test_kanban_auto_decompose_enabled_rejected(self):
        results = self.check(GOOD.replace("auto_decompose: false", "auto_decompose: true"))
        self.assertIn(KANBAN_ORCHESTRATION_LABEL, self.failed(results))

    def test_kanban_auto_decompose_missing_rejected(self):
        text = GOOD.replace("  auto_decompose: false\n", "")
        results = self.check(text)
        self.assertIn(KANBAN_ORCHESTRATION_LABEL, self.failed(results))

    def test_kanban_dispatch_profiles_non_empty_rejected(self):
        results = self.check(GOOD.replace("dispatch_profiles: []", "dispatch_profiles: [default]"))
        self.assertIn(KANBAN_ORCHESTRATION_LABEL, self.failed(results))

    def test_kanban_dispatch_profiles_missing_rejected(self):
        text = GOOD.replace("  dispatch_profiles: []\n", "")
        results = self.check(text)
        self.assertIn(KANBAN_ORCHESTRATION_LABEL, self.failed(results))

    def test_kanban_dispatch_profiles_block_list_rejected(self):
        text = GOOD.replace("  dispatch_profiles: []", "  dispatch_profiles:\n    - default")
        results = self.check(text)
        self.assertIn(KANBAN_ORCHESTRATION_LABEL, self.failed(results))

    def test_compression_section_missing_rejected(self):
        results = self.check(GOOD.replace(COMPRESSION_BLOCK, ""))
        self.assertEqual(list(COMPRESSION_LABELS), self.failed(results))

    def test_compression_threshold_missing_rejected(self):
        text = GOOD.replace("  threshold_tokens: 64000\n", "")
        results = self.check(text)
        self.assertIn(COMPRESSION_THRESHOLD_LABEL, self.failed(results))

    def test_compression_threshold_invalid_rejected(self):
        for value in ("null", '"64000"', "64_000", "1.5", "0", "-1", "200001", "64k"):
            with self.subTest(value=value):
                text = GOOD.replace("  threshold_tokens: 64000", f"  threshold_tokens: {value}")
                results = self.check(text)
                self.assertIn(COMPRESSION_THRESHOLD_LABEL, self.failed(results))

    def test_compression_threshold_at_safe_max_accepted(self):
        text = GOOD.replace("  threshold_tokens: 64000", "  threshold_tokens: 200000")
        self.assertEqual([], self.failed(self.check(text)))

    def test_compression_idle_missing_rejected(self):
        text = GOOD.replace("  idle_compact_after_seconds: 21600\n", "")
        results = self.check(text)
        self.assertIn(COMPRESSION_IDLE_LABEL, self.failed(results))

    def test_compression_idle_invalid_rejected(self):
        for value in ("null", '"21600"', "0", "-1", "86401", "6h"):
            with self.subTest(value=value):
                text = GOOD.replace(
                    "  idle_compact_after_seconds: 21600",
                    f"  idle_compact_after_seconds: {value}",
                )
                results = self.check(text)
                self.assertIn(COMPRESSION_IDLE_LABEL, self.failed(results))

    def test_compression_idle_at_safe_max_accepted(self):
        text = GOOD.replace("  idle_compact_after_seconds: 21600",
                            "  idle_compact_after_seconds: 86400")
        self.assertEqual([], self.failed(self.check(text)))

    def test_compression_prune_missing_rejected(self):
        text = GOOD.replace("  proactive_prune_tokens: 48000\n", "")
        results = self.check(text)
        self.assertIn(COMPRESSION_PRUNE_LABEL, self.failed(results))

    def test_compression_prune_invalid_rejected(self):
        for value in ("null", '"48000"', "0", "-1", "100001", "48k"):
            with self.subTest(value=value):
                text = GOOD.replace(
                    "  proactive_prune_tokens: 48000",
                    f"  proactive_prune_tokens: {value}",
                )
                results = self.check(text)
                self.assertIn(COMPRESSION_PRUNE_LABEL, self.failed(results))

    def test_compression_prune_not_before_threshold_rejected(self):
        text = GOOD.replace("  threshold_tokens: 64000", "  threshold_tokens: 48000")
        results = self.check(text)
        self.assertIn(COMPRESSION_PRUNE_LABEL, self.failed(results))


if __name__ == "__main__":
    unittest.main()
