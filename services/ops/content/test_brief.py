"""Test chuẩn hóa brief: thẻ JSON/YAML, đầu ra pipeline và dữ liệu sai."""
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from content.brief import (  # noqa: E402
    BriefError,
    brief_json,
    load_brief,
    load_package_brief,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = REPO_ROOT / "templates" / "brief.example.yaml"

CARD = {
    "content_id": "vn-0001",
    "title": "Một chuyện có thật",
    "description": "Mô tả ngắn",
    "suggested_frame": "chuyen-la",
    "targets": ["youtube-main"],
    "claims": [
        {"text": "Tình tiết một", "sources": ["https://a.example/x", "https://b.example/y"]}
    ],
}

STORY_RUN = {
    "candidates_seen": 3,
    "warnings": [],
    "stories": [
        {
            "rank": 1,
            "id": "c2",
            "title": "Chuyện đã chấm",
            "summary": "Tóm tắt đã chấm",
            "url": "https://news.example/story",
            "publisher": "News",
            "score": 4,
            "reason": "Có twist",
            "facts": [
                {
                    "text": "Tình tiết",
                    "sources": ["https://news.example/a", "https://other.example/b"],
                }
            ],
        }
    ],
}


class LoadBriefTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_yaml_card(self):
        import yaml

        brief = load_brief(self.write("card.yaml", yaml.safe_dump(CARD, allow_unicode=True)))
        self.assertEqual(brief.content_id, "vn-0001")
        self.assertEqual(brief.frame, "chuyen-la")
        self.assertEqual(brief.targets, ("youtube-main",))
        self.assertEqual(len(brief.claims), 1)
        self.assertEqual(brief.source, {"kind": "card"})
        self.assertEqual(json.loads(brief_json(brief))["claims"][0]["text"], "Tình tiết một")

    def test_json_card(self):
        brief = load_brief(self.write("card.json", json.dumps(CARD)))
        self.assertEqual(brief.title, CARD["title"])

    def test_cli_content_id_and_frame_override(self):
        brief = load_brief(
            self.write("card.json", json.dumps(CARD)),
            content_id="vn-0042",
            frame="su-that-dang-sau",
        )
        self.assertEqual(brief.content_id, "vn-0042")
        self.assertEqual(brief.frame, "su-that-dang-sau")

    def test_pipeline_story_output_uses_top_story(self):
        brief = load_brief(
            self.write("stories.json", json.dumps(STORY_RUN)),
            content_id="vn-0002",
            frame="doi-doi",
        )
        self.assertEqual(brief.title, "Chuyện đã chấm")
        self.assertEqual(brief.description, "Tóm tắt đã chấm")
        self.assertEqual(brief.frame, "doi-doi")
        self.assertEqual(brief.claims[0].text, "Tình tiết")
        self.assertEqual(brief.source["kind"], "story")
        self.assertEqual(brief.source["publisher"], "News")

    def test_single_story_object_is_accepted(self):
        story = STORY_RUN["stories"][0]
        brief = load_brief(
            self.write("story.json", json.dumps(story)), content_id="vn-0003"
        )
        self.assertEqual(brief.frame, "chuyen-la")
        self.assertEqual(len(brief.claims), 1)

    def test_sample_brief_is_valid(self):
        brief = load_brief(SAMPLE)
        self.assertEqual(brief.content_id, "vn-9001")
        self.assertGreaterEqual(len(brief.claims), 2)
        for claim in brief.claims:
            self.assertGreaterEqual(len(set(claim.sources)), 2)

    def test_package_brief_round_trips_and_checks_content_id(self):
        brief = load_brief(SAMPLE)
        directory = self.dir / brief.content_id
        directory.mkdir()
        (directory / "brief.json").write_text(brief_json(brief), encoding="utf-8")

        loaded = load_package_brief(directory, content_id=brief.content_id)

        self.assertEqual(loaded.as_dict(), brief.as_dict())
        with self.assertRaises(BriefError):
            load_package_brief(directory, content_id="vn-0002")

    def test_missing_content_id_is_rejected(self):
        data = dict(CARD)
        data.pop("content_id")
        with self.assertRaises(BriefError) as ctx:
            load_brief(self.write("bad.json", json.dumps(data)))
        self.assertIn("content_id", str(ctx.exception))

    def test_bad_content_id_is_rejected(self):
        data = dict(CARD, content_id="khong-hop-le")
        with self.assertRaises(Exception) as ctx:
            load_brief(self.write("bad.json", json.dumps(data)))
        self.assertIn("content_id", str(ctx.exception))

    def test_missing_title_is_rejected(self):
        data = {key: value for key, value in CARD.items() if key != "title"}
        with self.assertRaises(BriefError):
            load_brief(self.write("bad.json", json.dumps(data)))

    def test_missing_claims_is_rejected(self):
        data = {key: value for key, value in CARD.items() if key != "claims"}
        with self.assertRaises(BriefError):
            load_brief(self.write("bad.json", json.dumps(data)))

    def test_claim_without_sources_is_rejected(self):
        data = json.loads(json.dumps(CARD))
        data["claims"][0]["sources"] = []
        with self.assertRaises(BriefError):
            load_brief(self.write("bad.json", json.dumps(data)))

    def test_long_story_url_is_rejected(self):
        story = json.loads(json.dumps(STORY_RUN["stories"][0]))
        story["url"] = "https://news.example/" + "a" * 3000
        with self.assertRaises(BriefError) as ctx:
            load_brief(
                self.write("story.json", json.dumps(story)), content_id="vn-0003"
            )
        self.assertIn("url", str(ctx.exception))

    def test_long_story_publisher_is_rejected(self):
        story = json.loads(json.dumps(STORY_RUN["stories"][0]))
        story["publisher"] = "p" * 500
        with self.assertRaises(BriefError) as ctx:
            load_brief(
                self.write("story.json", json.dumps(story)), content_id="vn-0003"
            )
        self.assertIn("publisher", str(ctx.exception))

    def test_long_suggested_frame_is_rejected(self):
        data = dict(CARD, suggested_frame="f" * 200)
        with self.assertRaises(BriefError) as ctx:
            load_brief(self.write("bad.json", json.dumps(data)))
        self.assertIn("suggested_frame", str(ctx.exception))

    def test_invalid_yaml_is_rejected_without_dumping_content(self):
        path = self.write("bad.yaml", "title: [không đóng")
        with self.assertRaises(BriefError) as ctx:
            load_brief(path)
        self.assertIn("YAML", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
