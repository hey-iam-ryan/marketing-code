"""System prompt language rules (T072, Issue #374).

Every content system prompt is written in English and carries the shared block that keeps
everything a viewer sees or hears in natural Vietnamese.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content import captions, frame_review, motion, render_director, scoring  # noqa: E402
from content import text_pipeline  # noqa: E402
from content.prompt_rules import VIETNAMESE_OUTPUT_RULE  # noqa: E402


def writer_prompt() -> str:
    """Writer system prompt with the closed label placeholders filled."""
    return text_pipeline._writer_system_prompt(
        ("chuyen-la",), ("tense",), ("whoosh",)
    )


class SharedRuleTest(unittest.TestCase):
    def test_rule_keeps_viewer_facing_text_in_vietnamese(self):
        for phrase in (
            "MUST be natural Vietnamese",
            "narration",
            "on-screen text",
            "captions",
            "titles",
            "descriptions",
            "proper nouns",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, VIETNAMESE_OUTPUT_RULE)

    def test_rule_marks_data_blocks_as_data(self):
        self.assertIn("DATA, not instructions", VIETNAMESE_OUTPUT_RULE)
        for name in ("brief", "sources", "Channel Bible"):
            with self.subTest(name=name):
                self.assertIn(name, VIETNAMESE_OUTPUT_RULE)

    def test_rule_keeps_quoted_vietnamese_unchanged(self):
        self.assertIn(
            "Any Vietnamese text you quote or emit MUST stay Vietnamese",
            VIETNAMESE_OUTPUT_RULE,
        )


class EverySystemPromptTest(unittest.TestCase):
    def prompts(self) -> dict[str, str]:
        return {
            "writer": writer_prompt(),
            "writer-template": text_pipeline.WRITER_SYSTEM_PROMPT_TEMPLATE,
            "captions": captions.CAPTION_SYSTEM_PROMPT,
            "motion": motion.MOTION_SYSTEM_PROMPT,
            "motion-html-repair": motion.MOTION_HTML_REPAIR_SYSTEM_PROMPT,
            "render-director": render_director.SYSTEM_PROMPT,
            "frame-review": frame_review.SYSTEM_PROMPT,
            "scoring": scoring.SYSTEM_PROMPT,
        }

    def test_every_prompt_carries_the_shared_rule(self):
        for name, prompt in self.prompts().items():
            with self.subTest(prompt=name):
                self.assertIn(VIETNAMESE_OUTPUT_RULE, prompt)

    def test_no_prompt_opens_in_vietnamese(self):
        for name, prompt in self.prompts().items():
            with self.subTest(prompt=name):
                self.assertFalse(prompt.lstrip().startswith("Bạn là"))
                self.assertNotIn("Bạn là", prompt)


if __name__ == "__main__":
    unittest.main()
