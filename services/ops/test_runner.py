import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from ops_queue import OpsQueue, State
from runner import run_loop


class FakePlatform:
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []

    def find_by_key(self, key):
        return None

    def publish(self, key, payload):
        if self.fail:
            raise RuntimeError('sensitive value')
        self.sent.append((key, payload))
        return 'remote-id'


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.heartbeat = Path(self.tmp.name) / 'heartbeat'

    def run_once(self, bindings):
        stop = threading.Event()
        stop.wait = lambda _seconds: stop.set()
        run_loop(bindings, stop, self.heartbeat, clock=lambda: 100.0)

    def test_heartbeat_with_no_platform(self):
        self.run_once(())
        self.assertTrue(self.heartbeat.is_file())
        self.assertLess(time.time() - self.heartbeat.stat().st_mtime, 5)

    def test_publishes_approved_due_job(self):
        queue = OpsQueue(':memory:')
        self.addCleanup(queue.close)
        queue.approve('content', 'account', 'hash', 99)
        platform = FakePlatform()
        self.run_once([(queue, platform, lambda _: 'hash')])
        self.assertEqual(queue.get('content', 'account').state, State.SENT)
        self.assertEqual(len(platform.sent), 1)

    def test_platform_failure_does_not_stop_loop_or_other_platforms(self):
        first, second = OpsQueue(':memory:'), OpsQueue(':memory:')
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        first.approve('first', 'a', 'hash', 0)
        second.approve('second', 'b', 'hash', 0)
        good = FakePlatform()
        with self.assertLogs(level=logging.ERROR) as logs:
            self.run_once([(first, FakePlatform(fail=True), lambda _: 'hash'),
                           (second, good, lambda _: 'hash')])
        self.assertEqual(second.get('second', 'b').state, State.SENT)
        self.assertNotIn('sensitive value', str(logs.output))

    def test_stop_event_interrupts_wait(self):
        stop = threading.Event()
        thread = threading.Thread(target=run_loop, args=((), stop, self.heartbeat, 60))
        thread.start()
        self.addCleanup(lambda: (stop.set(), thread.join(2)))
        deadline = time.monotonic() + 2
        while not self.heartbeat.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(self.heartbeat.exists())
        stop.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_sigterm_exits_cleanly(self):
        proc = subprocess.Popen([sys.executable, '-u', '-c',
                                 'import sys; from pathlib import Path; from runner import main; main(Path(sys.argv[1]))',
                                 str(self.heartbeat)], cwd=Path(__file__).parent,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(lambda: proc.kill() if proc.poll() is None else None)
        self.assertIn(b'INFO', proc.stderr.readline())
        os.kill(proc.pid, signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=3), 0)
        proc.stderr.close()


if __name__ == '__main__':
    unittest.main()
