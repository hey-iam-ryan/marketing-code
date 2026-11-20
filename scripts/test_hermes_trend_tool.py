"""Kiểm thử CI: Hermes luôn gọi `find_trending_stories` khi Giám đốc hỏi chuyện/trend.

Chạy: python3 -m unittest discover -s scripts -p 'test_*.py'

Sự cố 2026-11-20: model dự phòng yếu trả lời "không có web tool" và không gọi tool
`find_trending_stories` của mcp-ops. Test này giữ chỉ dẫn đó trong SOUL và skill.
"""
import pathlib
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent

SOUL = "infra/hermes/SOUL.md"
SKILL = "skills/truong-phong/SKILL.md"
TREND_TOOL = "`find_trending_stories`"


def read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


class HermesTrendToolTest(unittest.TestCase):
    def test_soul_sends_story_ideas_to_the_trend_tool(self):
        soul = " ".join(read(SOUL).split())
        self.assertIn(TREND_TOOL, soul)
        self.assertIn("never say I cannot search trends", soul)
        self.assertIn("Kanban board", soul)
        self.assertIn("GitHub Issues", soul)
        self.assertIn("never mix in another language", soul)

    def test_skill_names_the_tool_in_the_tool_list(self):
        skill = read(SKILL)
        boundaries = skill.split("## Hard boundaries", 1)[1].split("## Current phase", 1)[0]
        self.assertIn(TREND_TOOL, boundaries)

    def test_skill_opens_the_story_section_with_the_trend_rule(self):
        skill = read(SKILL)
        section = skill.split("### Finding a story when the Director has none", 1)[1]
        first_paragraph = " ".join(section.strip().split("\n\n", 1)[0].split())
        self.assertIn("Trend rule", first_paragraph)
        self.assertIn(TREND_TOOL, first_paragraph)
        self.assertIn("never answer that you cannot search trends", first_paragraph)


if __name__ == "__main__":
    unittest.main()
