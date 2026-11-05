---
id: T001
title: "POC: Gateway Telegram của Hermes có hỗ trợ Topics trong group không"
stream: S1
issue: 3
status: inbox
wait: [T006]
---
Chi tiết, checklist và thảo luận: Issue #3.

## Kết quả POC (đọc mã nguồn Hermes v0.22.5, chưa chạy thật)

**Kết luận:** gateway Telegram hỗ trợ Topics. Chưa kiểm chứng trên bot thật.

Nguồn: `plugins/platforms/telegram/adapter.py`, `gateway/session.py` và
`website/docs/user-guide/messaging/telegram.md` ở tag v0.22.5.

- Group dạng forum: adapter chuẩn hóa chat type `forum` và lấy `message_thread_id`
  làm `thread_id`; khi trả lời gửi lại đúng topic. Session key có thêm `thread_id`
  nên mỗi topic là một phiên riêng (không lẫn ngữ cảnh giữa #lệnh, #duyệt, #báo-cáo).
- `telegram.ignored_threads` để Hermes im lặng ở topic chỉ định.
- Cron gửi vào topic chỉ định qua `TELEGRAM_CRON_THREAD_ID` (bản tin sáng/báo cáo tuần).
- Có thêm "Private Chat Topics" (Bot API 9.4) cho chat 1-1, cấu hình `dm_topics`.
  Không dùng được nguyên trạng: Hermes ghi `thread_id` ngược vào `config.yaml`,
  trong khi repo mount file đó chỉ đọc.

**Điều kiện khi dựng group:** bật Topics cho supergroup; tắt Group Privacy trong
BotFather hoặc cho bot làm admin (rồi gỡ và thêm lại bot); allowlist chỉ gồm thành viên.

**Còn lại cho bạn (cần bot và group thật):** tạo group có Topics, thêm bot, gửi một tin
vào mỗi topic #lệnh, #duyệt, #báo-cáo và xác nhận bot trả lời đúng topic. Pass thì đổi
`status: xong`. Fail thì dùng phương án dự phòng: nhiều group riêng hoặc một chat.
