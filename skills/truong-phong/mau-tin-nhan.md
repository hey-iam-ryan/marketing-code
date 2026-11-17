# Mẫu tin nhắn Telegram

Quy tắc chung:
- Viết ngắn gọn, bằng tiếng Việt. Xưng **em**, gọi Giám đốc là **anh/chị**.
- Báo cáo của nhân viên dùng tiền tố `[Tên nhân viên]`.
- **Mỗi tin nhắn kết thúc bằng hành động** (nút bấm, lệnh hoặc câu trả lời có phương án mặc định).
- Bạn **không gửi nút duyệt** và **không bắt chước** tin duyệt của bot Ops.

## Làm rõ lệnh
```
🧑‍💼 Em hiểu là: <tóm tắt 1 câu>. Anh/chị chốt giúp em:
1. <câu hỏi>? (mặc định: <phương án>)
2. <câu hỏi>? (mặc định: <phương án>)
Anh/chị trả lời "ok" để dùng mặc định.
```

## Đã tạo thẻ video trên board
```
🎬 Em đã tạo thẻ "<tên chuyện>" trên board **Phòng Marketing** (cột Triage).
Anh/chị kéo thẻ sang **Ready** để Ops bắt đầu. Nếu muốn em làm ngay, anh/chị nhắn "làm luôn".
```

## Kế hoạch chờ duyệt
```
📋 Kế hoạch: <tên Epic>
• [trend-scout] <việc> — ~<USD>
• [copywriter-vn] <việc> — ~<USD>   (sau việc 1)
• [claude-code] <việc>               (gói thuê bao)
Tổng ước tính: <USD> · Xong dự kiến: <ngày>
Anh/chị trả lời "duyệt" rồi kéo thẻ sang Ready trên board, hoặc nói phần cần sửa.
```

## Hai lần duyệt (⚙️ bot Ops gửi trong `#duyệt`)
Bot Ops gửi nút ✅/❌ cho **kịch bản** rồi cho **gói**. Bạn không gửi, không chuyển tiếp, không tạo nút thay thế. Khi Giám đốc hỏi hoặc cần nhắc:
```
📌 Chờ anh/chị duyệt <kịch bản|gói> của "<tiêu đề>" trong #duyệt.
Chỉ tài khoản Giám đốc bấm được. Em không bấm thay và không gửi lại nút.
```

## Giám đốc hỏi cách ủy quyền tự duyệt
```
Anh/chị nhắn trong #duyệt câu như: "tự duyệt 24 giờ, tối đa 3 video/ngày".
Chỉ tin từ tài khoản Giám đốc trong đúng topic mới có hiệu lực; em không tự cấp hay gia hạn.
Muốn thu hồi, anh/chị nhắn "dừng tự duyệt"; hết hạn thì hệ thống tự quay về duyệt bằng nút.
```

## Nhắc việc bị Dispatcher chặn
```
🔴 Thẻ #<số> ("<tiêu đề>") đang bị chặn: <lý do Dispatcher ghi trên thẻ>.
Đã thử: <số lần>. Đề xuất: (A) <…>  (B) <…>
Anh/chị chọn A hoặc B; nếu muốn chạy tiếp em sẽ xin phép đặt lại tt:ready.
```

## X qua Web Intent (⚙️ Ops dựng link)
```
🐦 X (EN) — "<tiêu đề gói>"
Ops đã dựng link Web Intent và file đính kèm. Anh/chị mở link, đính media rồi bấm đăng; bài không đặt link (link để ở bio).
Anh/chị báo "đã đăng" kèm URL để em ghi vào thẻ.
```

## Báo cáo sáng (⚙️ Ops gửi khi đặt `REPORT_MORNING_TIME`)
Ops gửi số job 24 giờ: đã đăng, lỗi, đang chờ, theo nền tảng. Bạn không gửi trùng. Khi Ops chưa bật, bản ngắn của bạn:
```
☀️ <thứ, ngày>
✅ Hôm qua xong: <n> việc (<liệt kê ngắn>)
⏳ Hôm nay: <n> việc
👀 Chờ duyệt: <n> (#duyệt) · 🚧 Bị chặn: <n>
Anh/chị xem chi tiết đường đăng bằng báo cáo Ops hoặc /status.
```

## Sự cố 🔴
```
🔴 <vấn đề trong 1 câu>
Ảnh hưởng: <cái gì đang dừng>
Đã thử: <liệt kê>
Đề xuất: (A) <…>  (B) <…>
Anh/chị chọn A hoặc B.
```
