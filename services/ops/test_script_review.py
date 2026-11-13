import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from content.test_text_pipeline import script_doc
from script_review import _chunks, format_script_review, send_script_review
from telegram_channel import utf16_length


class ReviewTest(unittest.TestCase):
    def test_fields_and_splitting(self):
        doc = script_doc()
        doc['scenes'][0]['narration'] = '😀' * 3000
        report = {'roles': {'writer-vn': {'model': 'writer'}, 'reviewer': {'model': 'reviewer'}},
                  'brand_guard': {'score': 4, 'threshold': 4, 'reasons': [{'criterion': 'test', 'ok': True, 'note': 'tốt'}]}}
        messages = format_script_review(doc, report)
        joined = '\n'.join(messages)
        self.assertTrue(messages[0].startswith('BẢN NHÁP CHƯA DUYỆT'))
        self.assertTrue(all(utf16_length(m) <= 4096 for m in messages))
        for item in ('Một chuyện có thật', 'writer', 'reviewer', 'Tổng thời lượng', 'test: đạt', 'https://a.example/mot'):
            self.assertIn(item, joined)
        self.assertEqual(''.join(m for m in messages).count('😀'), 3000)

    def test_whole_lines_and_partial_send_failure(self):
        text = 'a' * 3000
        msgs = format_script_review({'video': {'title': text, 'hook': text}}, {})
        self.assertEqual(len(msgs), 2)
        self.assertTrue(msgs[1].startswith('Hook: '))
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root)
            (path / 'script.yaml').write_text('video:\n  title: ' + text + '\n  hook: ' + text, encoding='utf8')
            (path / 'report.json').write_text('{}')
            calls = []
            def send(message):
                calls.append(message)
                if len(calls) == 2:
                    raise ValueError('secret')
            with self.assertRaisesRegex(RuntimeError, 'sau 1 tin') as ctx:
                send_script_review(path, send)
            self.assertNotIn('secret', str(ctx.exception))

    def test_long_line_reconstructs_without_split_unicode(self):
        line = 'a' * 4095 + '😀' + '𝄞' + 'b' * 5000
        chunks = _chunks([line])
        self.assertEqual(''.join(chunks), line)
        for chunk in chunks:
            self.assertLessEqual(utf16_length(chunk), 4096)
            chunk.encode('utf-16-le')

    def test_missing_fields_are_accepted(self):
        self.assertEqual(format_script_review({}, {}), ['BẢN NHÁP CHƯA DUYỆT'])
        self.assertTrue(format_script_review({'scenes': [{}]}, {'brand_guard': {'reasons': [{}]}}))

    def test_blank_line_at_message_boundary_is_kept(self):
        lines = ['x' * 4096, '', 'end']
        chunks = _chunks(lines)
        self.assertEqual('\n'.join(chunks), '\n'.join(lines))
        self.assertEqual(len(chunks), 2)
        for chunk in chunks:
            self.assertTrue(chunk.strip('\n'))
            self.assertLessEqual(utf16_length(chunk), 4096)

    def test_consecutive_blank_lines_at_message_boundary_are_kept(self):
        lines = ['x' * 4096, '', '', 'end']
        chunks = _chunks(lines)
        self.assertEqual('\n'.join(chunks), '\n'.join(lines))
        self.assertEqual(len(chunks), 2)
        for chunk in chunks:
            self.assertTrue(chunk.strip('\n'))
            self.assertLessEqual(utf16_length(chunk), 4096)

    def test_blank_line_and_unicode_at_utf16_boundary(self):
        lines = ['𝄞' * 2048, '', '😀 end']
        chunks = _chunks(lines)
        self.assertEqual('\n'.join(chunks), '\n'.join(lines))
        self.assertEqual(''.join(chunks).count('𝄞'), 2048)
        self.assertEqual(''.join(chunks).count('😀'), 1)
        for chunk in chunks:
            self.assertTrue(chunk.strip('\n'))
            self.assertLessEqual(utf16_length(chunk), 4096)
            chunk.encode('utf-16-le')

    def test_review_keeps_blank_line_that_starts_a_new_message(self):
        header = format_script_review({}, {})[0]
        label = 'Tiêu đề: '
        pad = 4096 - utf16_length(header) - 1 - utf16_length(label)
        title = 'a' * pad + '\n\nend'
        messages = format_script_review({'video': {'title': title}}, {})
        self.assertTrue(messages[0].startswith(header))
        self.assertEqual(len(messages), 2)
        self.assertIn('a' * pad + '\n\nend', '\n'.join(messages))
        for message in messages:
            self.assertTrue(message.strip('\n'))
            self.assertLessEqual(utf16_length(message), 4096)
