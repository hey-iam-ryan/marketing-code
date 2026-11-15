---
id: T039
title: "CI cập nhật env của Ops trên server khi deploy (merge, không ghi đè)"
stream: S3
issue: 147
status: cho-duyet
---
## Mục tiêu và đầu ra
Deploy chỉ đẩy `hermes.env`; `ops.env` và các key `APPROVAL_*`/`TELEGRAM_CHANNEL_*` phải đặt tay trên server nên Ops luôn tắt đăng Telegram sau deploy. CI đẩy secret của Ops vào `shared/secrets/ops.env` và một allowlist key không bí mật vào `shared/settings.env`, theo kiểu merge có backup, không ghi đè cả file.

## Tiêu chí nghiệm thu
- [x] `scripts/write-ops-env.sh`, `scripts/write-settings-env.sh` dựng patch từ GitHub Secrets/Variables, không in giá trị; không có biến nào thì không tạo patch
- [x] `scripts/merge-env-patch.sh` (server) chỉ thay/thêm key trong patch, giữ key và chú thích khác, backup `settings.env.bak-<thời gian>`, quyền 600, ghi nguyên tử
- [x] Allowlist `infra/settings.env.managed` tường minh; từ chối `HERMES_*`, `SECRETS_MODE`, tên dạng TOKEN/_KEY/SECRET/PASSWORD
- [x] Test: `test-write-ops-env.sh`, `test-write-settings-env.sh`, `test-deploy-ssh.sh` chạy trong CI; `docs/credentials.md` cập nhật
- [x] Chạy thật trên server: tạo GitHub Secrets/Variables, deploy, Ops log báo "đã gắn Telegram Channel" (việc của chủ dự án)
  (14/11: deploy `bcbed65` đã có code này, log deploy ghi đã merge file env của Ops và settings từ GitHub
  Secrets/Variables; Ops lúc khởi động gắn Telegram Channel qua `telegram-main` (T019 giai đoạn A). Deploy `f0f9e35`
  ngày 15/11 vẫn merge cả hai file)

## Ghi chú
Key managed có Secret/Variable thì bị thay mỗi lần deploy (sửa tay key đó trên server sẽ bị ghi đè). Chưa chạy SSH/server thật trong kiểm tra.
Trước khi tạo Secrets/Variables, chạy `scripts/check-deploy-config.sh` để xem tên nào còn thiếu (chỉ đọc tên, thoát 0 khi đủ tên bắt buộc); test `scripts/test-check-deploy-config.sh` chạy trong CI, hướng dẫn lấy giá trị ở `docs/credentials.md` mục «Kiểm tra trước khi deploy (T039)». Script không thay đổi trạng thái của task này.
