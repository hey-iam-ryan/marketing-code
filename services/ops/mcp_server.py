"""MCP nội bộ cho nghiệp vụ kịch bản nháp và trạng thái Dispatcher."""
import asyncio
import os
import time

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations

import ops_status
from script_drafts import DraftError, ScriptDrafts


def make_server(service, *, dispatcher_jobs=None):
    server = MCPServer("ops")
    if dispatcher_jobs is None:
        def read_dispatcher_jobs():
            return ops_status.collect_dispatcher_jobs(os.environ, time.time())
    else:
        read_dispatcher_jobs = dispatcher_jobs

    def error_payload(exc):
        payload = {"error": str(exc)}
        if exc.stage:
            payload["stage"] = exc.stage
        if exc.detail:
            payload["detail"] = exc.detail
        if exc.requests is not None:
            payload["requests"] = exc.requests
            payload["quota_consumed"] = bool(exc.quota_consumed)
        if exc.quota_warning:
            payload["quota_warning"] = exc.quota_warning
        return payload

    async def invoke(method, *args):
        try:
            return await asyncio.to_thread(method, *args)
        except DraftError as exc:
            return error_payload(exc)
        except ops_status.DispatcherStatusError as exc:
            return {"error": str(exc), "code": exc.code}
        except Exception:
            return {"error": "Lỗi nội bộ khi xử lý yêu cầu"}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True),
                 description="Liệt kê brief hợp lệ (brief_id là giá trị dùng cho create_script_draft) và chi tiết file bị bỏ qua; không thay đổi dữ liệu.")
    async def list_briefs() -> dict:
        return await invoke(service.list_briefs)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True), description="Liệt kê gói kịch bản, không trả nội dung.")
    async def list_script_drafts() -> dict:
        return await invoke(service.list_script_drafts)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True),
                 description="Đọc bản trạng thái job Dispatcher do Ops ghi: job đang chạy hoặc lỗi kèm trạng thái, số phút trong trạng thái, số lần thử và lỗi cuối đã làm sạch. Trả ok=false kèm code/error khi Ops chưa cập nhật; không mở DB, không thay đổi dữ liệu.")
    async def list_dispatcher_jobs() -> dict:
        return await invoke(read_dispatcher_jobs)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True),
                 description="Kiểm tra bot Telegram và trạng thái của bot trong chat duyệt; không gửi tin.")
    async def get_bot_info() -> dict:
        return await invoke(service.get_bot_info)

    @server.tool(description="Tạo và gửi nháp từ brief_id do list_briefs trả về; gọi model trả phí, không tự gọi lại khi lỗi. Lỗi trả thêm stage, detail, requests và quota_consumed.")
    async def create_script_draft(brief_id: str) -> dict:
        return await invoke(service.create_script_draft, brief_id)

    @server.tool(description="Gửi lại kịch bản nháp vào topic duyệt.")
    async def send_script_draft(content_id: str) -> dict:
        return await invoke(service.send_script_draft, content_id)

    @server.tool(description="Ask Ops to rewrite a script that is waiting for approval, using the Director's feedback note. Calls the paid model once; Ops re-runs Brand Guard and the Director gets new approval buttons. Never approves or publishes. Errors include stage, detail, requests and quota_consumed.")
    async def revise_script(content_id: str, note: str) -> dict:
        return await invoke(service.revise_script, content_id, note)

    @server.tool(description="Xin Ops đăng lại nút duyệt đang chờ cho content_id; không duyệt, không xếp hàng đăng. Lỗi trả thêm stage và detail.")
    async def resend_approval(content_id: str) -> dict:
        return await invoke(service.resend_approval, content_id)

    return server


def main():
    port = int(os.environ.get("OPS_MCP_PORT") or "8765")
    server = make_server(ScriptDrafts(os.environ))
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                         allowed_hosts=[f"ops-mcp:{port}", f"localhost:{port}", f"127.0.0.1:{port}"])
    server.run("streamable-http", host="0.0.0.0", port=port, streamable_http_path="/mcp",
               stateless_http=True, json_response=True, transport_security=security)


if __name__ == "__main__":
    main()
