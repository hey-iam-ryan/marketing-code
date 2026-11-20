---
title: "Phòng ban sống: một topic, nhân viên AI tự báo việc cho nhau"
description: "Gom mọi trao đổi về một topic Telegram; mỗi bước dây chuyền hiện thành lời của một nhân viên AI; quyết định vẫn do code và nút của Giám đốc"
status: pending
priority: P1
effort: "~2–3 ngày code (OpenCode), 1 lần đổi cấu hình Telegram"
branch: "feat/living-department"
tags: [telegram, ops, dispatcher, hermes, ux]
blockedBy: ["PR gửi lại và ghim tin duyệt (feat/resend-approval)"]
blocks: [T019, T036]
created: 2026-11-16
---

# Phòng ban sống: một topic, nhân viên AI tự báo việc cho nhau

## Quyết định của Giám đốc (2026-11-16)

Giám đốc thấy hai luồng (Hermes chat, Publisher gửi nút duyệt ở topic khác) quá phức tạp. Chọn hướng
**"phòng ban sống"**: một nơi duy nhất, các nhân viên AI (Copywriter, Brand Guard, Dựng video, Publisher) hiện
ra như người thật trao đổi tiến độ với nhau; Giám đốc chỉ nói chuyện với Trưởng phòng (Hermes) và bấm nút.

## Sự thật kỹ thuật định hình thiết kế

- Bot Telegram **không nhận tin của bot khác** trong nhóm, nên các bot không thể tự hội thoại qua Telegram.
  Trao đổi thật diễn ra trong code (Dispatcher, `job_events`); nhóm chỉ **hiển thị** nó thành lời.
- Mỗi bot chỉ một tiến trình được đọc tin (`getUpdates`): Hermes đọc tin của Giám đốc, Ops đọc nút bấm. Bot
  nhân viên mới chỉ **gửi**, không đọc, nên không giành tin của nhau.
- Lời nhân viên sinh từ **mẫu câu cố định** theo sự kiện, không gọi LLM (`AGENTS.md`: việc xác định thuộc code),
  nên không tốn lượt model, không lặp vòng, không bị lừa bởi nội dung Internet.

## Kết quả mong đợi (ví dụ trong một topic "Phòng Marketing")

```text
Giám đốc:      làm video vụ bán tháp Eiffel nhé
Trưởng phòng:  Dạ, em giao Copywriter. Thẻ #281 · vn-0202
✍️ Copywriter: Em viết xong kịch bản "Lừa bán tháp Eiffel", 8 cảnh, 56 giây. Gửi Brand Guard chấm.
🛡️ Brand Guard: 84/100, đạt. Hook 3 giây ổn, twist ở giây 12. Chuyển anh duyệt kịch bản.
📌 Publisher:  [Kịch bản vn-0202] ✅ Duyệt  ❌ Từ chối        (ghim)
Giám đốc:      (bấm ✅)
📌 Publisher:  ✅ Đã duyệt lúc 11:20.
🎬 Dựng video: Em bắt đầu dựng… Xong: 54 giây, nhạc mysterious, -14 LUFS.
📌 Publisher:  [Gói vn-0202 + video] ✅ Duyệt  ❌ Từ chối      (ghim)
Giám đốc:      (bấm ✅)
📌 Publisher:  Đã đăng: YouTube (riêng tư) <link> · Telegram <link>
```

Mỗi video là một chuỗi trả lời (reply) nối nhau để dễ theo dõi; báo cáo sáng cũng nằm trong topic này.

## Phase

| # | Phase | Trạng thái |
|---|---|---|
| 01 | [Người kể chuyện: sự kiện → lời nhân viên](phase-01-narrator.md) | in-progress |
| 02 | [Gom về một topic](phase-02-single-topic.md) | in-progress |
| 03 | [Bot riêng cho từng nhân viên (tùy chọn)](phase-03-persona-bots.md) | pending |

## Tiêu chí hoàn thành

- [ ] Một video đi trọn luồng hiện đủ lời của Copywriter, Brand Guard, Dựng video, Publisher trong một topic, nối
  thành một chuỗi trả lời; không quá một tin mỗi bước
- [ ] Nút duyệt kịch bản và gói nằm ngay trong chuỗi đó, được ghim khi đang chờ
- [ ] Báo cáo sáng, kịch bản nháp, yêu cầu duyệt cùng một topic; cấu hình cũ hai topic vẫn chạy được
- [ ] Lời nhân viên không gọi LLM, không chứa token/đường dẫn; dữ liệu Internet chỉ hiện dưới dạng trích dẫn ngắn đã lọc
- [ ] Bot nhân viên chỉ gửi tin; thiếu token của một nhân viên thì Publisher nói thay với biểu tượng của nhân viên đó
- [ ] Quyết định vẫn chỉ do nút của `TELEGRAM_OWNER_ID` (và ủy quyền ở plan 261116-0956 khi xong)

## Ngoài phạm vi

- AI tự hội thoại bằng LLM để tự quyết việc.
- Đổi luật duyệt hay quyền đăng.
- Gộp Hermes và Publisher thành một bot.
