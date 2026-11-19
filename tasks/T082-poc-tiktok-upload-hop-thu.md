---
id: T082
title: "[Hậu] POC đẩy video vào hộp thư TikTok"
stream: S3
issue: 431
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Chạy thử một lần luồng Upload của Content Posting API (`video.upload`, `/v2/post/publish/inbox/video/init/`,
`FILE_UPLOAD`) để trả lời: video có vào hộp thư TikTok không, và Giám đốc có đăng **công khai** được từ hộp
thư khi app chưa audit không. Kết quả quyết định có xây Publisher TikTok kiểu hộp thư hay giữ Đăng hỗ trợ.

Nền: `plans/reports/research-261120-0009-tiktok-mcp-x-policy.md` (mục T076, đề xuất).

## Tiêu chí nghiệm thu
- [ ] Giám đốc cho phép chạy; app TikTok và tài khoản thử do chủ dự án tạo, token lưu ngoài repo quyền 600
- [ ] Chạy đúng một video đã duyệt; ghi số request, trạng thái `publish_id` và kết quả đăng công khai vào Issue
- [ ] Ghi kết luận vào mục TikTok của `docs/requirements.md`: làm Publisher hộp thư hay giữ Đăng hỗ trợ
- [ ] Không commit token, không gắn MCP vào Hermes, không gọi API trả phí

## Ghi chú
Sandbox của TikTok ghi "does not offer access to Content Posting API for public videos", nên bước sandbox có
thể chỉ xác nhận video vào hộp thư; đăng công khai có thể cần app production được duyệt scope `video.upload`.
