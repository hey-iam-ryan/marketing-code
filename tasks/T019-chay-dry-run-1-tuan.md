---
id: T019
title: "Chạy dry-run 1 tuần"
stream: S3
issue: 27
status: ready
wait: [T014, T016, T017]
---
## Mục tiêu và đầu ra
Chạy cả đường đăng ở chế độ thử trong 1 tuần.

## Tiêu chí nghiệm thu
- [ ] Báo cáo sáng gửi đúng giờ theo cấu hình mỗi ngày trong tuần dry-run (T022)
- [ ] Một gói đi trọn từ lệnh đăng đến đã đăng, không trùng
- [ ] Tắt máy giữa chừng không gây đăng trùng
- [x] Có test hoặc hướng dẫn chạy thử
- [ ] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Phạm vi 10/11: YouTube, Telegram Channel và X Web Intent; Facebook (T015) tạm hoãn nên
ngoài phạm vi dry-run. Mỗi gói đi qua `OpsQueue` tới các đích đã duyệt; kiểm tra chống
trùng và khôi phục sau khi tắt máy giữa chừng. Telegram dùng bot Ops riêng (`TELEGRAM_CHANNEL_BOT_TOKEN`, `@marketing_publisher_bot`), tách khỏi bot Hermes
vì phần duyệt gọi `getUpdates` và sẽ tranh với Hermes (polling) nếu dùng chung token.

### Kết quả giai đoạn A (Telegram), 14/11/2026
Lượt diễn tập thật trên server, gói thử `vn-9001` dựng bằng `scripts/ops-package-trial.py` (T040), deploy `bcbed65`.
Người chạy báo kết quả; orchestrator chỉ thấy ảnh tin đã đăng, không đọc được DB hay log lượt chạy.
- Ops log lúc khởi động: đã gắn Telegram Channel qua `telegram-main`, không có dòng "Duyệt Telegram tắt"; log Hermes không có `409`.
- `post_request("vn-9001")` gửi tin duyệt vào topic `#duyệt` (thread 139); Giám đốc bấm ✅.
- Group có đúng một tin "Bài thử dry-run T019" từ bot Ops; job `telegram-main` ở `sent` có `remote_id`.
- Bấm ✅ lần hai: không có tin thứ hai. Tài khoản khác bấm ✅: bị từ chối, không có job mới.

Chưa kiểm chứng: sửa file gói sau khi duyệt (3.3.5), tắt giữa chừng (3.4, bằng chứng chỉ là test tự động), gói đi qua `content.run_package` (gói thử bỏ qua caption/QA, không `video.mp4`), `post_request` qua Dispatcher. Nơi đăng thử là topic General của group làm việc, không phải kênh thử riêng.

Chưa tick tiêu chí nào: giai đoạn B (YouTube T014, X T016, kênh thử riêng, một tuần) chưa làm.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
