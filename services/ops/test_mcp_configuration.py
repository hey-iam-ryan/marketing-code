"""Kiểm tra hợp đồng cấu hình MCP mà không cần Docker hoặc bí mật."""
import ast
import pathlib
import shlex
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]


class MCPConfigurationTest(unittest.TestCase):
    def test_image_copy_sources_are_present_and_scoped(self):
        context = ROOT / 'services/ops'
        dockerfile = (context / 'Dockerfile').read_text()
        destinations = set()
        for line in dockerfile.splitlines():
            if not line.startswith('COPY '):
                continue
            words = [word for word in shlex.split(line)[1:] if not word.startswith('--')]
            *sources, destination = words
            for source in sources:
                path = context / source
                self.assertTrue(path.is_file(), source)
                self.assertNotIn('test_', path.name)
                self.assertNotIn('secrets', path.parts)
                destinations.add((source, destination))
        for source, dest in [('script_review.py', './'), ('script_drafts.py', './'),
                             ('mcp_server.py', './'), ('content/run_text.py', './content/'),
                             ('requirements.txt', '/tmp/requirements.txt')]:
            self.assertIn((source, dest), destinations)
        self.assertIn('CMD ["python", "-u", "runner.py"]', dockerfile)
        # Gói content được import theo module; thiếu một file là lệnh CLI lỗi lúc chạy.
        modules = {f'content/{path.name}' for path in (context / 'content').glob('*.py')
                   if not path.name.startswith('test_')}
        copied = {source for source, dest in destinations if dest == './content/'}
        self.assertEqual(modules - copied, set())

    def test_image_copies_every_local_module_used_by_content_cards(self):
        context = ROOT / 'services/ops'
        dockerfile = (context / 'Dockerfile').read_text()
        copied = set()
        for line in dockerfile.splitlines():
            if not line.startswith('COPY '):
                continue
            words = [word for word in shlex.split(line)[1:] if not word.startswith('--')]
            *sources, _destination = words
            copied.update(sources)

        def local_imports(path):
            tree = ast.parse(path.read_text())

            class Visitor(ast.NodeVisitor):
                def __init__(self):
                    self.names = set()

                def visit_If(self, node):
                    if isinstance(node.test, ast.Name) and node.test.id == 'TYPE_CHECKING':
                        return
                    self.generic_visit(node)

                def visit_Import(self, node):
                    for alias in node.names:
                        if alias.name.startswith(('content', 'planner')):
                            self.names.add(alias.name)

                def visit_ImportFrom(self, node):
                    if node.level:
                        return
                    module = node.module or ''
                    if not module.startswith(('content', 'planner')):
                        return
                    self.names.add(module)
                    for alias in node.names:
                        candidate = f'{module}.{alias.name}'
                        if (context / (candidate.replace('.', '/') + '.py')).is_file():
                            self.names.add(candidate)

            visitor = Visitor()
            visitor.visit(tree)
            return visitor.names

        pending = [context / 'content' / '__main__.py']
        seen = set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            for module in local_imports(path):
                target = context / (module.replace('.', '/') + '.py')
                if not target.is_file():
                    target = context / module.replace('.', '/') / '__init__.py'
                if not target.is_file():
                    continue
                relative = target.relative_to(context).as_posix()
                self.assertIn(relative, copied, f'{path.name} imports {module}')
                pending.append(target)

    def test_compose_and_hermes_allowlist(self):
        compose = yaml.safe_load((ROOT / 'infra/docker-compose.yml').read_text())
        hermes = yaml.safe_load((ROOT / 'infra/hermes/config.example.yaml').read_text())
        service = compose['services']['ops-mcp']
        self.assertEqual(service['build'], compose['services']['ops']['build'])
        # Dây chuyền chữ cần các file ngoài build context; mount chỉ đọc như service ops.
        for target in ('/app/scripts/scene_script.py', '/app/scripts/brand_guard.py',
                       '/app/templates/channel-bible.vn.md'):
            mounts = [v for v in service['volumes'] if v.split(':')[1] == target]
            self.assertEqual(len(mounts), 1, target)
            self.assertTrue(mounts[0].endswith(':ro'), target)
            self.assertTrue((ROOT / 'infra' / mounts[0].split(':')[0]).is_file(), target)
        self.assertNotIn('ops-data:/data', service['volumes'])
        self.assertNotIn('ops-data:/ops-data:ro', service['volumes'])
        self.assertIn('ops-status:/ops-status:ro', service['volumes'])
        self.assertEqual(
            service['environment']['DISPATCHER_STATUS_FILE'],
            '${DISPATCHER_STATUS_FILE:-/ops-status/dispatcher-status.json}',
        )
        self.assertNotIn('DISPATCHER_STATE_DB', service['environment'])
        self.assertNotIn('DISPATCHER_MAX_STEP_ATTEMPTS', service['environment'])
        ops_service = compose['services']['ops']
        self.assertIn('ops-status:/ops-status', ops_service['volumes'])
        self.assertEqual(
            ops_service['environment']['DISPATCHER_STATUS_FILE'],
            '${DISPATCHER_STATUS_FILE:-/ops-status/dispatcher-status.json}',
        )
        self.assertIn('ops-status', compose['volumes'])
        self.assertIn('script-drafts-data:/data', service['volumes'])
        self.assertIn('script-drafts-data', compose['volumes'])
        self.assertEqual(service['env_file'], [{'path': './secrets/ops-mcp.env', 'required': False}])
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
        self.assertEqual(set(ops['tools']['include']), {'list_briefs', 'list_script_drafts', 'list_dispatcher_jobs', 'get_bot_info', 'create_script_draft', 'send_script_draft', 'revise_script', 'resend_approval', 'find_trending_stories'})
        self.assertEqual(
            service['environment']['SCRIPT_REVISE_DAILY_LIMIT'],
            '${SCRIPT_REVISE_DAILY_LIMIT:-3}',
        )
        self.assertEqual(
            service['environment']['TREND_STORIES_CACHE_MINUTES'],
            '${TREND_STORIES_CACHE_MINUTES:-120}',
        )
        self.assertEqual(
            service['environment']['TREND_STORIES_DAILY_LIMIT'],
            '${TREND_STORIES_DAILY_LIMIT:-6}',
        )
        self.assertEqual(
            service['environment']['TREND_STORIES_HOT_TREND_WEIGHT'],
            '${TREND_STORIES_HOT_TREND_WEIGHT:-0.6}',
        )
        self.assertEqual(
            service['environment']['STORY_TREND_ENABLED'],
            '${STORY_TREND_ENABLED:-1}',
        )
        # ops-mcp.env không có credential YouTube, nên chỉ service này tắt nguồn đó.
        self.assertEqual(
            service['environment']['STORY_TREND_YOUTUBE'],
            '${STORY_TREND_YOUTUBE:-0}',
        )
        self.assertIn('mcp-ops', hermes['platform_toolsets']['telegram'])
