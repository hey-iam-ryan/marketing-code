"""Kiểm tra điều kiện healthcheck deploy bằng Docker stub, không chạm server."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class DeployHealthcheckTests(unittest.TestCase):
    def run_check(self, running, status):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docker = root / 'docker'
            docker.write_text('''#!/usr/bin/env bash
if [ "$1" = compose ] && [ "$2" = ps ] && [ "${3:-}" = --status ]; then
  printf '%s\\n' "$TEST_RUNNING"
elif [ "$1" = compose ] && [ "$2" = ps ] && [ "${3:-}" = -q ]; then
  echo ops-container
elif [ "$1" = inspect ]; then
  echo "$TEST_HEALTH"
fi
''')
            docker.chmod(0o755)
            sleep = root / 'sleep'
            sleep.write_text('#!/usr/bin/env bash\nexit 0\n')
            sleep.chmod(0o755)
            script = Path(__file__).resolve().parents[2] / 'infra/healthcheck.sh'
            env = dict(os.environ, PATH=f'{tmp}:{os.environ["PATH"]}',
                       TEST_RUNNING=running, TEST_HEALTH=status, SECRETS_MODE='test')
            return subprocess.run(['bash', str(script)], env=env, capture_output=True)

    def test_both_running_and_ops_healthy(self):
        self.assertEqual(self.run_check('hermes\nops', 'healthy').returncode, 0)

    def test_missing_or_unhealthy_service_fails(self):
        for running, status in [('hermes', 'healthy'), ('ops', 'healthy'),
                                ('hermes\nops', 'unhealthy'), ('hermes\nops', 'starting')]:
            with self.subTest(running=running, status=status):
                self.assertNotEqual(self.run_check(running, status).returncode, 0)
