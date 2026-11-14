"""Test giao thức file: yêu cầu giọng và yêu cầu dựng đang chờ theo mtime, bỏ qua symlink."""
import os
import pathlib
import tempfile
import unittest

from tests import support  # noqa: F401  (đưa services/video-factory vào sys.path)

import protocol  # noqa: E402


def touch(path: pathlib.Path, mtime: float) -> None:
    path.write_text("{}\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))


class VoicePendingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.package = self.root / "vn-0001"
        self.package.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_voice_request_is_pending(self):
        touch(self.package / protocol.VOICE_REQUEST_NAME, 1000)
        self.assertTrue(protocol.voice_request_is_pending(self.package))
        self.assertEqual(protocol.list_voice_packages(self.root), ["vn-0001"])
        self.assertEqual(protocol.list_request_packages(self.root), [])

    def test_done_or_failed_newer_than_request_closes_it(self):
        for marker in (protocol.VOICE_DONE_NAME, protocol.VOICE_FAILED_NAME):
            with self.subTest(marker=marker):
                for name in (protocol.VOICE_DONE_NAME, protocol.VOICE_FAILED_NAME):
                    (self.package / name).unlink(missing_ok=True)
                touch(self.package / protocol.VOICE_REQUEST_NAME, 1000)
                touch(self.package / marker, 1001)
                self.assertFalse(protocol.voice_request_is_pending(self.package))
                self.assertEqual(protocol.list_voice_packages(self.root), [])

    def test_request_newer_than_done_is_pending_again(self):
        touch(self.package / protocol.VOICE_DONE_NAME, 1000)
        touch(self.package / protocol.VOICE_REQUEST_NAME, 1001)
        self.assertTrue(protocol.voice_request_is_pending(self.package))

    def test_voice_and_render_requests_are_independent(self):
        touch(self.package / protocol.VOICE_REQUEST_NAME, 1000)
        touch(self.package / protocol.VOICE_DONE_NAME, 1001)
        touch(self.package / protocol.REQUEST_NAME, 1002)
        self.assertFalse(protocol.voice_request_is_pending(self.package))
        self.assertTrue(protocol.request_is_pending(self.package))

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "cần symlink POSIX")
    def test_symlinked_voice_request_is_ignored(self):
        target = self.root / "outside.json"
        touch(target, 1000)
        os.symlink(target, self.package / protocol.VOICE_REQUEST_NAME)
        self.assertFalse(protocol.voice_request_is_pending(self.package))


if __name__ == "__main__":
    unittest.main()
