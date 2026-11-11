# Mẫu tin nhắn Telegram

Quy tắc chung:
- Viết ngắn gọn, bằng tiếng Việt. Xưng **em**, gọi Giám đốc là **anh/chị**.
- Báo cáo của nhân viên dùng tiền tố `[Tên nhân viên]`.
- **Mỗi tin nhắn kết thúc bằng hành động** (nút bấm hoặc lệnh).

## Làm rõ lệnh
```
🧑‍💼 Em hiểu là: <tóm tắt 1 câu>. Anh/chị chốt giúp em:
1. <câu hỏi>? (mặc định: <phương án>)
2. <câu hỏi>? (mặc định: <phương án>)
Anh/chị trả lời "ok" để dùng mặc định.
```

## Kế hoạch chờ duyệt
```
📋 Kế hoạch: <tên Epic>
• [trend-scout] <việc> — ~<USD>
• [copywriter-vn] <việc> — ~<USD>   (sau việc 1)
• [claude-code] <việc>               (gói thuê bao)
Tổng ước tính: <USD> · Xong dự kiến: <ngày>
[✅ Duyệt] [✏️ Sửa] [❌ Hủy]
```

## Kịch bản chờ duyệt
```
📝 Kịch bản: "<tiêu đề>" (<khung>, ~<giây>s)
Hook: <câu mở đầu>
Twist: <1 câu>
🔎 Nguồn: <n> tình tiết, mỗi tình tiết ≥ 2 nguồn (link trong thẻ)
🖼 Tài nguyên: <n> public domain/CC · <n> fair-use-claim ⚠ (<liệt kê ngắn>)
🛡️ Brand Guard: <điểm>/5 · Người thường: không nêu tên
[✅ Duyệt kịch bản] [✏️ Sửa] [❌ Bỏ chuyện]
```

## Gói nội dung chờ duyệt
Khi nút duyệt của bot Ops đã có (T021, T033), tin này do **bot Ops** gửi và nút ✅ đưa gói vào hàng đợi đăng. Trước đó bạn gửi tin này để Giám đốc tự đăng.
```
🎬 Gói: "<tiêu đề>" (<VN|EN>)
   ▶ Shorts 9:16 (<giây>s)   → YouTube ✅ FB Reels ✅ IG Reels ✅ Threads ✅ Telegram ✅
   🖼 Carousel <n> slide      → IG ✅ FB ✅ Threads ✅
   🐦 Thread X (EN)           → X ✋ link Web Intent + file đính kèm (anh/chị bấm đăng)
   🛡️ Brand Guard: <điểm>/5 · Nhãn AI: Có
   🕐 Lịch: <thứ, giờ>
[✅ Duyệt tất cả] [🔧 Chọn nền tảng] [✏️ Sửa caption] [❌ Hủy]
```

## Cơ hội trend
```
🔥 Trend: "<tên trend>" (<nguồn>, đang tăng <x>%)
Khớp kênh: <lý do 1 câu> · Rủi ro: <thấp|trung bình>
Đề xuất: 1 Shorts <VN|EN>, xong trong ~<giờ>, ~<USD>
[✅ Làm] [❌ Bỏ qua]
```

## Đăng X qua Web Intent
```
🐦 X (EN) — "<tiêu đề gói>"
1/<n> <link Web Intent đã điền sẵn chữ>   📎 đính kèm: <file1>, <file2>
2/<n> <link Web Intent>                    (trả lời tweet trước)
Đăng xong bấm:
[✅ Đã đăng] [📋 Dán link bài]
```

## Báo cáo sáng (⚙️ Dispatcher gửi)
```
☀️ <thứ, ngày>
✅ Hôm qua xong: <n> việc (<liệt kê ngắn>)
⏳ Hôm nay: <n> việc
👀 Chờ anh/chị duyệt: <n> (#duyệt)
🚧 Bị chặn: <n> (<lý do ngắn>)
💸 API hôm qua: <USD> / trần <USD> · tháng này: <USD>
🆓 Hạn mức free hôm qua: Gemini <n>/<max> · OpenRouter <n>/<max> · Groq <n>/<max>
<ghi chú 🟡 nếu có>
[/status] [/plan]
```

## Sự cố 🔴
```
🔴 <vấn đề trong 1 câu>
Ảnh hưởng: <cái gì đang dừng>
Đã thử: <liệt kê>
Đề xuất: (A) <…>  (B) <…>
[A] [B] [/pause]
```
