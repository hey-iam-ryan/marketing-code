---
id: T085
title: "[Hậu] Xin Giám đốc cho phép chạy POC hộp thư TikTok"
stream: S3
status: ready
wait: []
---
## Mục tiêu và đầu ra
Có lời cho phép của Giám đốc trước khi chạy POC T082 (#431): gửi **một video đã duyệt** vào hộp thư TikTok
của tài khoản thử qua Content Posting API, khoảng 6 request, không trả phí. Video không tự đăng; Giám đốc mở
thông báo trong app TikTok, thử đăng **công khai**, tự bật nhãn "AI-generated content" rồi báo lại kết quả.

## Tiêu chí nghiệm thu
- [ ] Giám đốc đồng ý chạy một lần, nêu rõ video đã duyệt nào được dùng
- [ ] Giám đốc đồng ý tự mở hộp thư, thử đăng công khai và bật nhãn AI trong app
- [ ] Ghi lời cho phép (ngày, phạm vi; không ghi bí mật) vào Issue của T082

## Ghi chú
Endpoint Upload không nhận caption hay `is_aigc`, tối đa 5 bản chờ (pending share) mỗi 24 giờ.
