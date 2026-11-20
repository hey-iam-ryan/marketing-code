---
title: "Kể chuyện, không đọc bản tin: chọn chuyện, tìm góc kể, viết lại cách kể"
status: pending
created: 2026-11-20
owner: Ryan (Giám đốc); code qua orchestrator + OpenCode
mode: tdd
---

# Kể chuyện, không đọc bản tin

## Vấn đề (Giám đốc, 20/11/2026)
Kịch bản đọc như bản tin: lấy tin từ nguồn, so sánh rồi viết lại. Người xem không có lý do xem
B52 Blast thay vì xem thời sự. Ý tưởng và lời văn không giữ được người xem.

## Nguyên nhân (đã đối chiếu code và Channel Bible)
1. **Chọn sai loại nguyên liệu.** Định vị kênh là "chuyện có thật nghe như bịa" (lừa đảo ngớ ngẩn, đổi đời,
   lịch sử kỳ lạ), nhưng `find_trending_stories` chế độ `hot` (#435, đề xuất của orchestrator sáng 20/11)
   đưa về tin thời sự lớn (APEC, Nvidia). Tin thời sự không có nhân vật, mục tiêu, trở ngại hay cú lật, nên
   viết hay cỡ nào cũng thành tóm tắt.
2. **Không có bước tìm góc kể.** Từ tin → viết thẳng. Không ai hỏi "chi tiết lạ nhất là gì, ai là nhân vật,
   cái giá là gì, cú lật ở đâu".
3. **Prompt writer thiên về an toàn.** Đọc kỹ thấy luật nguồn, schema, bảo mật chiếm phần lớn; phần kể
   chuyện chỉ là khung 5 bước. Mục tiêu 90–120 giây quá dài cho Shorts, câu ≤15 từ nhưng không có nhịp.
4. **Chưa đo bằng người xem.** Chưa có số giữ chân thật (Analyst đang `unavailable`).

## Ranh giới giữ nguyên
- Mọi **tình tiết** vẫn cần 2 nguồn khác tên miền; không bịa sự kiện, số, lời nói.
- **Cách kể** được tự do: ngôi thứ hai, câu hỏi tu từ, so sánh đời thường, nhịp ngắt, dẫn trích lời có
  nguồn, tiết lộ dần. Tách rõ "lớp sự thật" (kiểm chứng) và "lớp kể" (sáng tạo).
- Không đổi luồng duyệt, Publisher, bảo mật prompt.

## Giọng văn (Giám đốc chốt 20/11/2026)
- **Đời thường, bụi, như nói chuyện với bạn**, không lịch sự kiểu phát thanh viên. Được dùng tiếng lóng và
  chửi thề nhẹ để nhấn ý, miễn **không vi phạm chính sách nền tảng**.
- Giới hạn cứng (chính sách YouTube/TikTok, cần đối chiếu bản hiện hành khi làm phase 04):
  - Không miệt thị nhóm người, không kỳ thị, không quấy rối, không xúc phạm người thật có tên hay nạn nhân.
  - Không tục tĩu trong **tiêu đề, thumbnail và khoảng 7 giây đầu** (dễ bị giới hạn quảng cáo).
  - Không nội dung tình dục; không cổ vũ bạo lực hay hành vi nguy hiểm.
  - Chửi thề nhẹ, thưa (gợi ý tối đa 1–2 lần mỗi video), dùng để nhấn cảm xúc, không chửi người xem.
- Channel Bible mục 2–3 và Brand Guard cập nhật theo: bỏ cấm "lời tục" chung chung, thay bằng danh sách
  được/không được cụ thể ở trên.
- Độ dài mục tiêu **60–90 giây**, tối đa **120 giây** khi chuyện cần; nguồn mặc định **`mixed`, thiên chuyện lạ có thật** (Giám đốc đồng ý 20/11).

## Phase
| # | Phase | Kết quả kiểm được |
|---|---|---|
| 01 | [Đo hiện trạng](phase-01-diagnose.md) | Bảng chấm 10 kịch bản gần nhất theo rubric "chuyện hay bản tin" |
| 02 | [Chọn chuyện có chất kể](phase-02-story-selection.md) | Tool trả chuyện có nhân vật/cú lật; tin thời sự chỉ làm cửa vào chuyện lạ |
| 03 | [Bước tìm góc kể](phase-03-angle-step.md) | Mỗi chuyện 5 góc kể, chọn 1 trước khi viết |
| 04 | [Viết lại prompt kể chuyện](phase-04-writer-prompt.md) | Prompt mới; A/B mù Giám đốc chọn bản mới ≥4/5 |
| 05 | [Đo bằng người xem](phase-05-measure.md) | % xem trung bình 24h của 10 video mới so với 6 video cũ |

Thứ tự: 01 → (02, 03 song song) → 04 → 05. 01 nhỏ, làm trong ngày.

## Tiêu chí hoàn thành
- A/B mù 5 cặp (`prompt-ab` có sẵn): Giám đốc chọn bản mới ở ≥4/5 và gọi được tên "chi tiết lạ" trong 3 giây đầu.
- 10 video mới: % xem trung bình mốc 24h cao hơn trung vị 6 video 16–17/11 (khi Analyst có số).
- Không tăng lỗi Brand Guard/fact check; không tình tiết nào thiếu nguồn.

## Quyết định cần Giám đốc
- Độ dài mục tiêu: **60–90 giây** cho Shorts, tối đa **120 giây** khi chuyện cần (thay 90–120).
- Tỉ lệ nguồn: đề xuất **mặc định `mixed` thiên chuyện lạ có thật**, `hot` chỉ khi Giám đốc hỏi thời sự;
  tin thời sự dùng làm "cửa vào" chuyện cũ cùng kiểu.
