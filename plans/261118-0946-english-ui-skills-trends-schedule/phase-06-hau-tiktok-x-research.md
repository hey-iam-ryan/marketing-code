---
phase: 06
title: "Việc của Hậu: MCP TikTok và nền tảng X"
status: pending
owner: tranhau2005
risk: low
---

# Phase 06: việc giao Hậu (`tranhau2005`)

Orchestrator chỉ tạo hai task, mở Issue và giao cho Hậu. Hậu làm và mở PR theo `AGENTS.md`.

## T076: nghiên cứu MCP TikTok và đăng hỗ trợ

Câu hỏi cần trả lời, mỗi câu kèm link nguồn gốc và ngày kiểm:
1. Content Posting API hiện nay: app chưa audit có còn chỉ đăng được ở chế độ riêng tư (`SELF_ONLY`) không?
   Có giới hạn 5 người dùng mỗi 24 giờ và khoảng 15 bài/ngày không? Chế độ Upload (đẩy vào hộp thư) cần
   scope gì?
2. So sánh các MCP: `tiktok-mcp` (PyPI), `tiktok-agent-publisher`, các bản hosted (Blotato, TimeToPost). Mỗi
   MCP giữ token ở đâu, có hợp ràng buộc "chỉ Publisher đăng sau khi Giám đốc duyệt" không, và có lộ token cho
   bên thứ ba không?
3. Nhãn AI (`is_aigc`) và quy định nội dung AI của TikTok.
4. Đề xuất cuối: POC Upload vào hộp thư (Giám đốc tự bấm đăng trong app), hoặc chưa làm.

Đầu ra: cập nhật mục TikTok trong `docs/requirements.md` và một báo cáo trong `plans/reports/`.

**Ràng buộc:**
- Không gắn MCP đăng bài vào Hermes.
- Không cào hay tải dữ liệu TikTok.
- Không đưa token vào repo.

## T077: chính sách X và dựng Publisher X

1. **Nghiên cứu**, kèm link và ngày kiểm:
   - Automation Rules và Developer Agreement hiện hành.
   - Quy định về bài AI và bot trả lời AI. Bot trả lời AI cần X chấp thuận trước.
   - Giá và hạn mức của gói API hiện nay, so với trần 5 USD/tháng của D12.
   - Nhãn nội dung AI.
2. **Dựng** theo mức nghiên cứu cho phép:
   - **Mặc định:** cải thiện Web Intent hiện có (`services/ops/x_intent.py`). Ops gửi link soạn sẵn đúng khung
     giờ của phase 05 cho kênh EN, không có link trong bài (D12).
   - **Nếu Giám đốc duyệt chi phí:** thêm Publisher X qua API, chỉ đăng sau khi Giám đốc duyệt, có trần chi tiêu.
     Không làm bot trả lời.

**Ràng buộc:**
- Chỉ Publisher (code) được đăng.
- Credentials lưu trong file ngoài repo, quyền 600.
- Có review hai lớp vì thay đổi chạm luồng đăng.

## Việc của orchestrator
- Tạo `tasks/T076-…md` và `tasks/T077-…md`, không có `issue:`.
- Chạy `roadmap.py create-issues`, rồi giao Issue cho `tranhau2005`.
- Nhắc Hậu đọc `AGENTS.md` và plan này.

## Nhân viên AI thay đổi trên server
Hậu nghiên cứu; nếu dựng Publisher X thì đó là nhân viên mới trong Ops, chỉ đăng sau khi Giám đốc duyệt.
