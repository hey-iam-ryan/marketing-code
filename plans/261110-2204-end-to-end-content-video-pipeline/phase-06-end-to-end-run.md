---
phase: 6
title: "Chạy thật end-to-end và đóng việc"
status: pending
owner: cả nhóm; hey-iam-ryan duyệt
---

# Phase 06 — Chạy thật

## Việc cần làm

1. Deploy bản có phase 01–05 lên server; chạy `scripts/verify-hermes.sh`.
2. Ryan nhắn một lệnh trên Telegram cho 1 chủ đề thật → theo dõi thẻ đi qua từng trạng thái.
3. Ryan duyệt kịch bản, duyệt gói → Shorts đăng lên `@bietthem.x`, Telegram Channel; nhận link X.
4. Lặp lại 3 video. Trong lúc đó khởi động lại server một lần giữa lúc dựng.
5. Hermes hỏi nhật ký thời gian sau mỗi video (skill `nhat-ky-thoi-gian.md`, T012); ghi vào Issue.
6. Ghi "2 nút thắt lớn nhất" (thiết kế Phase 2 "Xong khi") vào Issue của plan.

## Tiêu chí nghiệm thu (Done means của plan)

- [ ] 3 Shorts đi trọn từ lệnh tới đã đăng, không bước nào chạy trên máy cá nhân
- [ ] Mỗi video đăng đúng 1 lần trên mỗi nền tảng, có nhãn AI; restart không gây trùng/mất bước
- [ ] Hermes trả lời Telegram trong lúc dựng
- [ ] Thời gian Ryan bỏ ra mỗi video (nhắn lệnh + 2 lần duyệt) được đo và ghi lại
- [ ] Các task liên quan (`T008`, `T010` và task mới của plan này) có `status: xong`, `roadmap.py render` trong PR

## Rủi ro

Video đầu tiên lên kênh thật ảnh hưởng xét duyệt kiếm tiền toàn kênh (thiết kế 6.1). Nếu Ryan chưa hài
lòng chất lượng, duyệt ở chế độ unlisted cho video đầu, rồi chuyển public bằng tay.
