import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from content.test_text_pipeline import script_doc
from script_review import (
    ScriptReviewFormatError,
    _chunks,
    format_script_review,
    send_script_review,
)
from telegram_channel import MAX_TEXT_LENGTH, TelegramSender, utf16_length

TOKEN = '123456:fake-token-for-test'
CHAT_ID = '@kenh_thu_nghiem'


class _FakeTransport:
    """Transport giả cho TelegramSender: ghi lại lời gọi, không ra mạng."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, data, timeout):
        self.calls.append(json.loads(data.decode('utf-8')))
        body = {'ok': True, 'result': {'message_id': len(self.calls)}}
        return 200, json.dumps(body).encode('utf-8')


def full_line_title(suffix=''):
    """Tiêu đề có dòng đầu điền đúng 4096 đơn vị cùng dòng tiêu đề bản nháp."""
    header = format_script_review({}, {})[0]
    pad = MAX_TEXT_LENGTH - utf16_length(header) - 1 - utf16_length('Tiêu đề: ')
    return 'a' * pad + suffix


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

    def test_blank_before_almost_full_line_is_kept(self):
        lines = ['x' * 4096, '', 'y' * 4095]
        chunks = _chunks(lines)
        self.assertEqual('\n'.join(chunks), '\n'.join(lines))
        self.assertEqual(len(chunks), 2)
        for chunk in chunks:
            self.assertTrue(chunk.strip())
            self.assertLessEqual(utf16_length(chunk), 4096)

    def test_blank_run_longer_than_a_message_is_rejected_before_sending(self):
        title = full_line_title('\n' * 4097 + 'end')
        with self.assertRaisesRegex(ScriptReviewFormatError, 'không chia được') as ctx:
            format_script_review({'video': {'title': title}}, {})
        self.assertNotIn('aaaa', str(ctx.exception))
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root)
            (path / 'script.yaml').write_text(
                'video:\n  title: ' + json.dumps(title), encoding='utf8')
            (path / 'report.json').write_text('{}')
            calls = []
            with self.assertRaises(ScriptReviewFormatError):
                send_script_review(path, calls.append)
            self.assertEqual(calls, [])

    def test_blank_before_full_line_is_rejected_not_split(self):
        lines = ['x' * 4096, '', 'y' * 4096]
        with self.assertRaisesRegex(ScriptReviewFormatError, 'không chia được'):
            _chunks(lines)
        title = full_line_title('\n\n' + 'b' * 4096)
        with self.assertRaisesRegex(ScriptReviewFormatError, 'không chia được'):
            format_script_review({'video': {'title': title}}, {})

    def test_trailing_blank_line_at_boundary_is_rejected_not_dropped(self):
        with self.assertRaisesRegex(ScriptReviewFormatError, 'không chia được'):
            _chunks(['x' * 4096, ''])
        title = full_line_title('\n')
        with self.assertRaisesRegex(ScriptReviewFormatError, 'không chia được'):
            format_script_review({'video': {'title': title}}, {})

    def test_all_messages_pass_telegram_sender_validation(self):
        doc = script_doc()
        doc['scenes'][0]['narration'] = 'a' * 4000 + '\n\n' + 'b' * 50
        messages = format_script_review(doc, {})
        self.assertGreater(len(messages), 1)
        transport = _FakeTransport()
        sender = TelegramSender(TOKEN, CHAT_ID, transport=transport)
        for message in messages:
            self.assertTrue(message.strip())
            self.assertLessEqual(utf16_length(message), MAX_TEXT_LENGTH)
            sender.send(message)
        self.assertEqual(len(transport.calls), len(messages))

    def test_whitespace_only_text_is_not_valid_telegram_text(self):
        transport = _FakeTransport()
        sender = TelegramSender(TOKEN, CHAT_ID, transport=transport)
        with self.assertRaisesRegex(ValueError, 'không được rỗng'):
            sender.send('\n' * 10)
        self.assertEqual(transport.calls, [])
