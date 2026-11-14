---
title: "MCP của Ops: tạo kịch bản nháp từ brief và gửi vào topic #duyệt"
description: "Hermes gọi tool MCP để chạy dây chuyền chữ T032 và gửi nguyên văn kịch bản nháp vào Telegram"
status: in-progress
priority: P1
effort: "~1 ngày"
branch: feat/ops-mcp-script-draft
tags: [ops, mcp, hermes, telegram, infra]
blockedBy: []
blocks: []
created: 2026-11-13
---

# MCP của Ops: kịch bản nháp vào topic #duyệt

## Bối cảnh (đã kiểm chứng 2026-11-13)

- Dây chuyền chữ T032 (`python3 -m content.run_text`) chạy thật ổn định qua OpenCode Go, nhưng
  chỉ gọi được bằng tay trên host. Image Ops (`services/ops/Dockerfile`) không chứa `content/`,
  PyYAML, `scripts/scene_script.py`, `scripts/brand_guard.py` hay Channel Bible.
- Hermes v0.22.5 nối được MCP qua Streamable HTTP (`mcp_servers.<tên>.url`), có `timeout` theo
  server và lọc tool bằng `tools.include`. Toolset sinh ra có tên `mcp-<tên>`.
- `services/ops/telegram_channel.py` đã có `TelegramSender` gửi chữ vào chat id kèm
  `message_thread_id` của topic. Trụ sở là group có topic `#duyệt` (thiết kế mục 2).
- Gửi `sendMessage` tới chat riêng của Giám đốc đang bị Telegram trả 403, nên đích gửi là topic.

## Contract

**Outcome.** Giám đốc nhắn Hermes "viết kịch bản cho brief X". Hermes gọi tool MCP; Ops chạy
dây chuyền T032 và gửi nguyên văn kịch bản nháp kèm điểm Brand Guard vào topic `#duyệt`. Hermes
chỉ nhận lại tóm tắt (id gói, điểm, số request, số tin đã gửi).

**Constraints.**
- Tin gửi đi là bản nháp để đọc: không có nút duyệt, không vào hàng đợi đăng, không đổi `state`
  của gói ngoài những gì `run_text_pipeline` vốn làm.
- Hermes không truyền chat id, token hay nội dung kịch bản. Đích gửi cố định trong cấu hình.
- Lệnh gọi LLM trả phí do LLM khác kích hoạt, nên: một job tại một thời điểm, trần request mỗi
  vai trò (`TEXT_LLM_MAX_REQUESTS` sẵn có), trần số lần tạo mỗi ngày.
- Key nằm trong `ops.env` và file `ops-mcp.env` được lọc ngoài repo; repo chỉ ghi tên biến. Không in token, chat id, prompt
  hay toàn bộ đầu ra model ra log hoặc kết quả tool.
- Hermes vẫn tắt terminal, không mount Docker socket. `ops-mcp` không mở cổng ra host.
- Service `ops` (runner) đang chạy phải giữ nguyên hành vi.

**Non-goals.** Nút duyệt và máy trạng thái job (T033, T021); dựng video; đăng bài; để Hermes tự
soạn brief; sửa lỗi 403 ở chat riêng; xác thực bearer cho endpoint nội bộ.

**Acceptance criteria.**
- [x] Test (client LLM giả, transport Telegram giả): tạo gói rồi gửi đúng chat id và thread id.
- [x] Test: tin dài được tách, mỗi phần ≤ 4096 đơn vị UTF-16, không cắt giữa dòng.
- [x] Test từ chối: `brief_id`/`content_id` có ký tự đường dẫn hoặc symlink thoát thư mục; job
      thứ hai khi job đầu đang chạy; vượt trần ngày; thiếu cấu hình đích gửi hoặc token.
- [x] Test: CLI `content.run_text` giữ nguyên đầu ra và mã thoát.
- [x] `docker compose config -q` đạt với cấu hình giả; `scripts/test-verify-hermes.sh` đạt.
- [x] Các kiểm tra bắt buộc của `AGENTS.md` đạt.
- [x] Giới hạn gửi lại theo ngày riêng; gửi lỗi được hoàn lượt, gửi kèm khi tạo không tính.
- [x] Tách volume và file môi trường của `ops-mcp`; có test allowlist và quyền file.
- [ ] Cập nhật `docs/credentials.md`: bộ bảo vệ riêng tư từ chối chỉnh file, cần điều phối viên xử lý.
- [ ] Chạy thật một lần trên server (cần master chạy thật sau khi Giám đốc cho phép).

## Thiết kế

| Phần | Quyết định |
|---|---|
| Service | `ops-mcp` trong `infra/docker-compose.yml`, dùng chung image Ops, lệnh `python -u mcp_server.py`, Streamable HTTP tại `0.0.0.0:8765/mcp` trong mạng Compose, không `ports` |
| SDK | Gói `mcp` chính thức, ghim `mcp==2.3.0`; `PyYAML==6.0.3`; khai báo trong `services/ops/requirements.txt` |
| Tool đọc (`readOnlyHint: true`) | `list_briefs()`, `list_script_drafts()`, `get_bot_info()` (thêm 2026-11-14: `getMe` + `getChatMember` của bot trong chat duyệt, ý tưởng từ EncryptMan/telegram-mcp, không mở tool Telegram thô) |
| Tool ghi | `create_script_draft(brief_id)` tạo gói rồi gửi; `send_script_draft(content_id)` gửi lại gói đã có |
| Brief | File `<BRIEFS_DIR>/<brief_id>.yaml` (hoặc `.yml`), thư mục mount chỉ đọc tại `/briefs`. Compose: `${BRIEFS_HOST_DIR:-../templates}:/briefs:ro`, nên mặc định có sẵn brief `brief.example` |
| Đích gửi | `SCRIPT_REVIEW_TELEGRAM_CHAT_ID` (bắt buộc), `SCRIPT_REVIEW_TELEGRAM_THREAD_ID` (tùy chọn) trong `settings.env`; token `TELEGRAM_CHANNEL_BOT_TOKEN` trong `ops.env` (bot của Ops). Cập nhật 2026-11-14 sau khi rebase lên main: để trống `SCRIPT_REVIEW_*` thì dùng `APPROVAL_TELEGRAM_*`; image giữ build context `services/ops`, file ngoài context mount chỉ đọc như service `ops` |
| Trần ngày | `SCRIPT_DRAFT_DAILY_LIMIT` (mặc định 5) và `SCRIPT_DRAFT_DAILY_SEND_LIMIT` (mặc định 10), đếm riêng trong SQLite `SCRIPT_DRAFT_STATE_DB` (mặc định `/data/script-drafts.db`), ngày tính theo `REPORT_TIMEZONE` |
| Hermes | `mcp_servers.ops.url: http://ops-mcp:8765/mcp`, `timeout: 900`, `tools.include` đúng 5 tool, toolset `mcp-ops` trong `platform_toolsets.telegram` |

Ranh giới mã:

- `services/ops/script_review.py`: định dạng và gửi tin duyệt kịch bản. Hàm thuần
  `format_script_review(script, report) -> list[str]` và `send_script_review(...)`. T033 sẽ dùng
  lại hai hàm này, nên không phụ thuộc MCP.
- `services/ops/script_drafts.py`: tầng nghiệp vụ không phụ thuộc MCP: liệt kê brief, liệt kê gói
  nháp, tạo gói (khóa một job, trần ngày), gửi lại. Mọi phụ thuộc ngoài (môi trường, transport
  LLM, transport Telegram, đồng hồ) truyền vào được để test không cần mạng.
- `services/ops/mcp_server.py`: lớp mỏng đăng ký 5 tool với SDK và đọc cấu hình từ môi trường.
- `services/ops/content/run_text.py`: tách phần điều phối của `main` thành một hàm dùng chung
  (nhận `card_path`, `out_root`, `repo_root`, `environ`, `transport`, `clients`, `max_requests`,
  `threshold`; trả `TextRunResult`). `main` và `script_drafts` cùng gọi hàm này; không chép logic.

## Phase

| Phase | Nội dung | Phụ thuộc |
|---|---|---|
| [01](phase-01-script-draft-service.md) | Mã Python và test: `script_review`, `script_drafts`, `mcp_server`, tách hàm trong `run_text` | không |
| [02](phase-02-infra-hermes-docs.md) | Dockerfile, Compose, cấu hình mẫu, cấu hình và skill Hermes, tài liệu, thẻ task | 01 |

Hai phase chạy nối tiếp bởi một worker cook; sau đó một worker test kiêm review.

## Trade-offs

- **Image Ops có phụ thuộc ngoài lần đầu** và file ngoài build context được mount chỉ đọc. Giả định: cài
  `mcp` không làm hỏng runner. Hỏng đầu tiên khi build image lỗi, lúc đó `deploy.sh` rollback.
- **Hermes chờ tool tối đa 900 giây.** Nếu quá hạn, gói vẫn được gửi vào `#duyệt`; khóa một job
  và trần ngày chặn việc Hermes gọi lại liên tục.
- **Endpoint nội bộ không có bearer.** Chỉ container trong mạng Compose `marketing` gọi được
  (`hermes`, `ops`); `video-factory` chạy `network_mode: none`. Tool chỉ gửi tới một đích cố định.

## Rủi ro và rollback

- Volume mới bắt đầu với DB hạn mức mới; bộ đếm tạo cũ trong `ops-data` không tự chuyển và
  hạn mức tạo có thể bắt đầu lại trong ngày deploy. DB publish/duyệt không được mount vào MCP.
- Rollback: `deploy.sh` trỏ lại release trước; Hermes khi đó không còn toolset `mcp-ops`.
- Chưa kiểm chứng được trong CI: Hermes thật kết nối `ops-mcp`. Bước này thuộc lần chạy thật.
