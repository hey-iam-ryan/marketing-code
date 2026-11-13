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
        server = make_server(Fake())
        tools = {tool.name: tool for tool in await server.list_tools()}
        self.assertEqual(set(tools), {'list_briefs', 'list_script_drafts', 'create_script_draft', 'send_script_draft'})
        self.assertTrue(tools['list_briefs'].annotations.read_only_hint)
        self.assertTrue(tools['list_script_drafts'].annotations.read_only_hint)
        result = await server.call_tool('create_script_draft', {'brief_id': 'x'})
        self.assertIn('x', str(result))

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
        server = make_server(Fake())
        task = asyncio.create_task(server.call_tool('create_script_draft', {'brief_id': 'x'}))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 5))
            result = await asyncio.wait_for(server.call_tool('list_briefs', {}), timeout=1)
            self.assertIn('briefs', str(result))
        finally:
            release.set()
            await task
