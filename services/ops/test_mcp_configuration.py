"""Kiểm tra hợp đồng cấu hình MCP mà không cần Docker hoặc bí mật."""
import pathlib
import shlex
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]


class MCPConfigurationTest(unittest.TestCase):
    def test_image_copy_sources_are_present_and_scoped(self):
        dockerfile = (ROOT / 'services/ops/Dockerfile').read_text()
        destinations = set()
        for line in dockerfile.splitlines():
            if not line.startswith('COPY '):
                continue
            words = [word for word in shlex.split(line)[1:] if not word.startswith('--')]
            *sources, destination = words
            for source in sources:
                path = ROOT / source
                self.assertTrue(path.is_file(), source)
                self.assertNotIn('test_', path.name)
                self.assertNotIn('secrets', path.parts)
                destinations.add((source, destination))
        for source, dest in [('scripts/scene_script.py', './scripts/'),
                             ('scripts/brand_guard.py', './scripts/'),
                             ('templates/channel-bible.vn.md', './templates/'),
                             ('services/ops/content/run_text.py', './content/')]:
            self.assertIn((source, dest), destinations)
        self.assertIn('CMD ["python", "-u", "runner.py"]', dockerfile)

    def test_compose_and_hermes_allowlist(self):
        compose = yaml.safe_load((ROOT / 'infra/docker-compose.yml').read_text())
        hermes = yaml.safe_load((ROOT / 'infra/hermes/config.example.yaml').read_text())
        service = compose['services']['ops-mcp']
        self.assertEqual(service['build'], {'context': '..', 'dockerfile': 'services/ops/Dockerfile'})
        self.assertNotIn('ports', service)
        self.assertEqual(compose['services']['hermes']['depends_on']['ops-mcp']['condition'], 'service_healthy')
        self.assertEqual(service['command'], ['python', '-u', 'mcp_server.py'])
        health = service['healthcheck']['test']
        self.assertEqual(health[:3], ['CMD', 'python', '-c'])
        compile(health[3], '<healthcheck>', 'exec')
        self.assertIn("'127.0.0.1', 8765", health[3])
        ops = hermes['mcp_servers']['ops']
        self.assertEqual(ops['url'], 'http://ops-mcp:8765/mcp')
        self.assertEqual(ops['timeout'], 900)
        self.assertEqual(set(ops['tools']['include']), {'list_briefs', 'list_script_drafts', 'get_bot_info', 'create_script_draft', 'send_script_draft'})
        self.assertIn('mcp-ops', hermes['platform_toolsets']['telegram'])
