---
id: T086
title: "[Hậu] Tạo app TikTok for Developers với scope video.upload"
stream: S3
status: ready
wait: []
---
## Mục tiêu và đầu ra
App trên developers.tiktok.com sẵn sàng cho POC T082 (#431): bật Login Kit và Content Posting API, xin scope
`video.upload` (luồng Upload vào hộp thư, không cần Direct Post), đăng ký redirect URI. Client key và client
secret lưu ngoài repo, quyền 600.

## Tiêu chí nghiệm thu
- [ ] App do chủ dự án tạo; bật Login Kit, Content Posting API và scope `video.upload` (sandbox trước)
- [ ] Đăng ký redirect URI HTTPS; server không có giao diện nên chỉ cần copy tham số `code` từ URL trả về
- [ ] Client key/secret lưu trong file ngoài repo quyền 600 trên server; `docs/credentials.md` chỉ ghi tên
      key (`TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`) và nơi lưu, qua PR
- [ ] Ghi vào Issue: app sandbox hay production, scope đã được cấp, trạng thái app review (không ghi bí mật)

## Ghi chú
Sandbox ghi "does not offer access to Content Posting API for public videos": sandbox có thể chỉ xác nhận
video vào hộp thư. Đăng công khai có thể cần app production được duyệt scope `video.upload`; nộp review sớm
nếu cần. Nền: `plans/reports/research-261120-0009-tiktok-mcp-x-policy.md`.
