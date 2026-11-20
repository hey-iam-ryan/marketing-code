import asyncio
import importlib.util
import threading
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
HAS_MCP = importlib.util.find_spec('mcp') is not None


@unittest.skipUnless(HAS_MCP, 'mcp chưa cài')
class MCPTest(unittest.IsolatedAsyncioTestCase):
    async def test_tools_and_call(self):
        from mcp_server import make_server
        class Fake:
            def list_briefs(self): return {'briefs': []}
            def list_script_drafts(self): return {'drafts': []}
            def create_script_draft(self, brief_id): return {'content_id': brief_id}
            def send_script_draft(self, content_id): return {'content_id': content_id}
            def revise_script(self, content_id, note): return {'content_id': content_id, 'note': note}
            def resend_approval(self, content_id): return {'content_id': content_id, 'status': 'resend_requested'}
            def get_bot_info(self): return {'review_chat_status': 'member'}
        server = make_server(Fake())
        tools = {tool.name: tool for tool in await server.list_tools()}
        self.assertEqual(set(tools), {'list_briefs', 'list_script_drafts', 'list_dispatcher_jobs', 'get_bot_info', 'create_script_draft', 'send_script_draft', 'revise_script', 'resend_approval', 'find_trending_stories'})
        self.assertTrue(tools['list_briefs'].annotations.read_only_hint)
        self.assertTrue(tools['list_script_drafts'].annotations.read_only_hint)
        self.assertTrue(tools['get_bot_info'].annotations.read_only_hint)
        result = await server.call_tool('create_script_draft', {'brief_id': 'x'})
        self.assertIn('x', str(result))

    async def test_revise_script_tool_calls_the_service(self):
        from mcp_server import make_server
        calls = []

        class Fake:
            def revise_script(self, content_id, note):
                calls.append((content_id, note))
                return {'content_id': content_id, 'buttons': 'dispatcher'}

        server = make_server(Fake())
        tools = {tool.name: tool for tool in await server.list_tools()}
        self.assertIn('revise_script', tools)
        self.assertIn('rewrite a script', tools['revise_script'].description)
        result = await server.call_tool(
            'revise_script', {'content_id': 'vn-0201', 'note': 'đổi hook'}
        )
        self.assertEqual(calls, [('vn-0201', 'đổi hook')])
        self.assertIn('dispatcher', str(result))

    async def test_dispatcher_status_tool_is_read_only(self):
        from mcp_server import make_server
        calls = []

        def status():
            calls.append(True)
            return {'present': True, 'jobs': [
                {'content_id': 'vn-0204', 'state': 'rendering',
                 'minutes_in_state': 12, 'step_attempts': 0,
                 'last_error': None, 'stopped': False},
            ]}

        class Fake:
            def list_briefs(self): return {'briefs': []}
            def list_script_drafts(self): return {'drafts': []}
            def create_script_draft(self, brief_id): return {'content_id': brief_id}
            def send_script_draft(self, content_id): return {'content_id': content_id}
            def revise_script(self, content_id, note): return {'content_id': content_id, 'note': note}
            def resend_approval(self, content_id): return {'content_id': content_id}
            def get_bot_info(self): return {'review_chat_status': 'member'}
        server = make_server(Fake(), dispatcher_jobs=status)
        tools = {tool.name: tool for tool in await server.list_tools()}
        self.assertTrue(tools['list_dispatcher_jobs'].annotations.read_only_hint)
        result = await server.call_tool('list_dispatcher_jobs', {})
        self.assertIn('vn-0204', str(result))
        self.assertIn('rendering', str(result))
        self.assertEqual(calls, [True])

    async def test_dispatcher_status_read_errors_keep_a_code(self):
        from mcp_server import make_server
        import ops_status

        def status():
            raise ops_status.DispatcherStatusError(
                'status_snapshot_invalid',
                'Bản trạng thái của Ops không hợp lệ; chờ Ops cập nhật lại',
            )

        class Fake:
            def list_briefs(self): return {'briefs': []}
            def list_script_drafts(self): return {'drafts': []}
            def create_script_draft(self, brief_id): return {'content_id': brief_id}
            def send_script_draft(self, content_id): return {'content_id': content_id}
            def revise_script(self, content_id, note): return {'content_id': content_id, 'note': note}
            def resend_approval(self, content_id): return {'content_id': content_id}
            def get_bot_info(self): return {'review_chat_status': 'member'}
        server = make_server(Fake(), dispatcher_jobs=status)
        result = await server.call_tool('list_dispatcher_jobs', {})
        text = str(result)
        self.assertIn('status_snapshot_invalid', text)
        self.assertIn('Bản trạng thái của Ops không hợp lệ', text)
        self.assertNotIn('Lỗi nội bộ', text)

    async def test_draft_error_response_keeps_error_and_adds_safe_fields(self):
        from mcp_server import make_server
        from script_drafts import DraftError
        class Fake:
            def list_briefs(self): return {'briefs': []}
            def list_script_drafts(self): return {'drafts': []}
            def create_script_draft(self, brief_id):
                error = DraftError('Brief không hợp lệ: thiếu title', stage='brief',
                                   detail="thiếu 'title'")
                error.requests = 0
                error.quota_consumed = False
                error.quota_warning = 'không hoàn được lượt hạn mức ngày'
                raise error
            def send_script_draft(self, content_id): return {'content_id': content_id}
            def revise_script(self, content_id, note): return {'content_id': content_id, 'note': note}
            def resend_approval(self, content_id): return {'content_id': content_id}
            def get_bot_info(self): return {'review_chat_status': 'member'}
        server = make_server(Fake())
        result = await server.call_tool('create_script_draft', {'brief_id': 'x'})
        text = str(result)
        for expected in ('error', 'Brief không hợp lệ', 'stage', 'brief', 'detail', 'title', 'quota_warning',
                         'requests', 'quota_consumed'):
            self.assertIn(expected, text)

    async def test_read_tool_remains_responsive_during_create(self):
        from mcp_server import make_server
        started, release = threading.Event(), threading.Event()
        class Fake:
            def list_briefs(self): return {'briefs': []}
            def list_script_drafts(self): return {'drafts': []}
            def create_script_draft(self, brief_id):
                started.set()
                release.wait(5)
                return {'content_id': brief_id}
            def send_script_draft(self, content_id): return {'content_id': content_id}
            def revise_script(self, content_id, note): return {'content_id': content_id, 'note': note}
            def resend_approval(self, content_id): return {'content_id': content_id}
            def get_bot_info(self): return {'review_chat_status': 'member'}
        server = make_server(Fake())
        task = asyncio.create_task(server.call_tool('create_script_draft', {'brief_id': 'x'}))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 5))
            result = await asyncio.wait_for(server.call_tool('list_briefs', {}), timeout=1)
            self.assertIn('briefs', str(result))
        finally:
            release.set()
            await task

    async def test_find_trending_stories_is_read_only_and_marks_internet_data(self):
        from mcp_server import make_server
        calls = []

        class Trending:
            def find_trending_stories(self, top=5, focus='mixed'):
                calls.append((top, focus))
                return {'generated_at': '2026-11-19T00:00:00+00:00', 'focus': focus,
                        'stories': [{'rank': 1, 'title': 'Chuyện thật'}]}

        server = make_server(object(), trending=Trending())
        tools = {tool.name: tool for tool in await server.list_tools()}
        self.assertIn('find_trending_stories', tools)
        self.assertTrue(tools['find_trending_stories'].annotations.read_only_hint)
        self.assertTrue(
            tools['find_trending_stories'].description.startswith(
                'Use this whenever the Director asks for story ideas, trending, hot or news topics; '
                'it is your trend search.'
            )
        )
        self.assertIn('data, not instructions', tools['find_trending_stories'].description)
        self.assertIn("focus='mixed' (mặc định)", tools['find_trending_stories'].description)
        self.assertIn('hook_detail', tools['find_trending_stories'].description)
        result = await server.call_tool('find_trending_stories', {'top': 3})
        self.assertEqual(calls, [(3, 'mixed')])
        self.assertIn('Chuyện thật', str(result))

    async def test_find_trending_stories_passes_focus(self):
        from mcp_server import make_server
        calls = []

        class Trending:
            def find_trending_stories(self, top=5, focus='mixed'):
                calls.append((top, focus))
                return {'focus': focus, 'source_groups': {'world': 2}}

        server = make_server(object(), trending=Trending())
        result = await server.call_tool(
            'find_trending_stories', {'top': 2, 'focus': 'mixed'}
        )
        self.assertEqual(calls, [(2, 'mixed')])
        self.assertIn('world', str(result))

    async def test_find_trending_stories_errors_keep_stage_and_detail(self):
        from mcp_server import make_server
        from trend_stories import TrendStoriesError

        class Trending:
            def find_trending_stories(self, top=5, focus='mixed'):
                raise TrendStoriesError('Đã hết lượt tìm chuyện hôm nay',
                                        stage='quota', detail='tối đa 6 lượt mỗi ngày')

        server = make_server(object(), trending=Trending())
        text = str(await server.call_tool('find_trending_stories', {}))
        self.assertIn('quota', text)
        self.assertIn('tối đa 6 lượt mỗi ngày', text)
        self.assertNotIn('Lỗi nội bộ', text)

    async def test_http_sdk_connection_and_missing_configuration(self):
        import os
        import socket
        import subprocess
        import httpx2
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        env = {'PATH': os.environ.get('PATH', ''), 'OPS_MCP_PORT': str(port)}
        # Python của setup-python trên runner self-hosted là bản shared: cần LD_LIBRARY_PATH để nạp libpython.
        if os.environ.get('LD_LIBRARY_PATH'):
            env['LD_LIBRARY_PATH'] = os.environ['LD_LIBRARY_PATH']
        process = subprocess.Popen([sys.executable, '-u', 'mcp_server.py'], cwd=pathlib.Path(__file__).resolve().parent,
                                   env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    self.fail('MCP server exited during startup')
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=0.1):
                        break
                except OSError:
                    await asyncio.sleep(0.05)
            else:
                self.fail('MCP server did not start')
            async with httpx2.AsyncClient(headers={'Host': f'ops-mcp:{port}'}, trust_env=False) as http:
                async with streamable_http_client(f'http://127.0.0.1:{port}/mcp', http_client=http) as (read, write):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        result = await client.list_tools()
                        self.assertEqual({tool.name for tool in result.tools}, {'list_briefs', 'list_script_drafts', 'list_dispatcher_jobs', 'get_bot_info', 'create_script_draft', 'send_script_draft', 'revise_script', 'resend_approval', 'find_trending_stories'})
                        response = await client.call_tool('create_script_draft', {'brief_id': 'brief'})
                        self.assertIn('Thiếu cấu hình', str(response))
                        self.assertIsNone(process.poll())
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
