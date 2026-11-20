---
phase: 04
title: "Viết lại prompt kể chuyện"
status: pending
---

# Phase 04: prompt kể chuyện

## Mục tiêu
Writer kể như người kể chuyện tò mò, hóm hỉnh của kênh, không như phát thanh viên.

## Việc
- Tách prompt writer thành 2 phần rõ: **luật cứng** (nguồn, schema, bảo mật; giữ nguyên) và **cách kể** (mới,
  đặt trước, dài hơn): nhịp beat theo góc đã chọn; nhân vật và cái giá trong 10 giây đầu; cú lật trước giây 15;
  mỗi cảnh một ý; câu ngắn xen câu rất ngắn; được dùng ngôi thứ hai, câu hỏi tu từ, so sánh đời thường, trích
  lời có nguồn; cấm mở bằng ngày tháng/"theo báo…", cấm liệt kê số liệu liên tiếp.
- Độ dài mục tiêu 60–90 giây, tối đa 120 giây khi chuyện cần (Giám đốc đã chốt).
- **Giọng đời thường, bụi** (Giám đốc chốt): tiếng lóng, câu cụt, cảm thán; chửi thề nhẹ tối đa 1–2 lần mỗi
  video để nhấn cảm xúc. Cấm: tục tĩu ở tiêu đề, thumbnail, 7 giây đầu; miệt thị/kỳ thị; xúc phạm người thật
  có tên hoặc nạn nhân; nội dung tình dục; chửi người xem. Đối chiếu chính sách YouTube (advertiser-friendly,
  hate/harassment) và TikTok hiện hành, ghi link + ngày kiểm trong PR.
- Cập nhật Channel Bible mục 2–4 (bỏ cấm "lời tục" chung chung, thay bằng danh sách được/không được) và tiêu chí
  Brand Guard (`scripts/brand_guard.py`) để không trừ điểm chửi thề nhẹ hợp lệ nhưng vẫn chặn các mục cấm;
  test Brand Guard với câu mẫu được/không được. Tăng `WRITER_PROMPT_VERSION`.
- Kèm 2 ví dụ ngắn "bản tin" vs "chuyện kể" cùng một tình tiết (ví dụ tự viết, không lấy nội dung kênh khác).

## Kiểm
- Test prompt: luật bảo mật và schema còn nguyên; version tăng; ví dụ không chứa tình tiết thiếu nguồn.
- Server check `prompt-ab` 5 brief, Giám đốc chấm mù: bản mới thắng ≥4/5.
