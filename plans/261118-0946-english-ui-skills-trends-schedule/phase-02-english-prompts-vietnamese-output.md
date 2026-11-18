---
phase: 02
title: "Prompt tiếng Anh, đầu ra tiếng Việt"
status: pending
risk: high
---

# Phase 02: prompt tiếng Anh, đầu ra tiếng Việt

## Mục tiêu
Mọi system prompt của dây chuyền làm video viết bằng tiếng Anh. Phần người xem thấy hoặc nghe vẫn là tiếng Việt:
lời kể, chữ trên màn hình, caption, tiêu đề và mô tả YouTube.

## Thiết kế
- Prompt cần chuyển sang tiếng Anh:
  - `content/text_pipeline.py` (`WRITER_SYSTEM_PROMPT_TEMPLATE`)
  - `content/captions.py`
  - `content/motion.py` (2 prompt)
  - `content/render_director.py`
  - `content/frame_review.py`
  - `content/scoring.py`
  - (`analyst/proposals.py` không nằm trong phase này: Vuong đổi trong tuần, theo cùng khối ràng buộc)
- Mỗi prompt có một khối ràng buộc ngôn ngữ dùng chung, đặt trong một hằng số ở module `content` để không lặp
  lại (DRY). Nội dung: "All narration, on-screen text, captions, titles and descriptions MUST be natural
  Vietnamese …; keep proper nouns as in the source".
- Brief, nguồn và Channel Bible giữ ngôn ngữ gốc. Chúng là dữ liệu, vẫn nằm trong khối dữ liệu như hiện nay.
- Brand Guard, QA và cổng xác định (kiểm tiếng Việt, độ dài, nhãn AI) giữ nguyên. Đây là lưới an toàn nếu
  model trả về tiếng Anh.
- Prompt tạo ảnh đã giới hạn 600 ký tự (`video-factory/protocol.py:47`). Nên viết bằng tiếng Anh vì model ảnh
  hiểu tốt hơn; chữ trong ảnh nếu có vẫn là tiếng Việt.

## Bước (TDD)
1. Thêm test kiểm mọi system prompt chứa khối ràng buộc tiếng Việt và không còn câu mở đầu "Bạn là".
2. Thêm test cổng: đầu ra writer bằng tiếng Anh phải bị chặn với lý do rõ ràng. Nếu cổng chưa chặn thì bổ sung.
3. Đổi prompt, rồi chạy toàn bộ test `content`.
4. Thêm quy tắc hook/twist/tiêu đề cho Shorts vào prompt writer và caption, **lấy từ playbook của phase 00b**
   (đã viết lại bằng lời của dự án); công thức tiêu đề/caption tham khảo `ak-copywriting`. Writer đã có luật "hook trong 3 giây"
   (`content/text_pipeline.py:185`); bước này nâng chất lượng hook, không thêm luật trùng.
5. **So sánh thật (dry-run, không đăng):** chạy 5 brief đã có bằng prompt cũ và prompt mới. Ghi lại số lần qua
   cổng ngay lượt đầu, số lần phải sửa và điểm Brand Guard vào `plans/reports/`.
6. Thiết kế bài chấm mù bằng `ak-ab-test-setup`: giả thuyết, chỉ số, ngưỡng thắng, điều kiện dừng.
7. **Giám đốc chấm mù:** đọc từng cặp kịch bản mà không biết bản nào cũ, bản nào mới, rồi chọn bản hay hơn.

## Công cụ `revise_script` cho Hermes
Giám đốc chỉnh hook từng video khi đang thử playbook mà không phải tạo lại thẻ.
- Thêm công cụ vào `services/ops/mcp_server.py`: `revise_script(content_id, note)`. Dùng lại đường gửi nháp hiện có
  (`script_drafts.py`, giống `send_script_draft`); **không** sửa `approvals.py` (Max giữ trong tuần cho phase 05).
  - Chạy lại đúng vai Copywriter với prompt mới (cùng `WRITER_SYSTEM_PROMPT_TEMPLATE`), góp ý `note` đặt trong
    khối dữ liệu, giới hạn độ dài, lọc ký tự điều khiển. `note` là góp ý của Giám đốc, không phải chỉ dẫn vượt quy
    tắc kênh.
  - Kết quả qua cổng xác định, Brand Guard, rồi gửi nút duyệt như kịch bản thường. Không duyệt, không đăng.
  - Chỉ áp dụng cho kịch bản đang chờ duyệt; trạng thái khác trả lỗi rõ ràng. Mỗi lần gọi tốn 1 lượt model; có
    trần số lần sửa mỗi `content_id` mỗi ngày (ví dụ 3) và báo `quota_consumed` như các công cụ hiện có.
  - Ghi `prompt_version` và đánh dấu "revised" để Analyst tách nhóm khi so số liệu.
- Skill `truong-phong` thêm hướng dẫn: khi Giám đốc góp ý kịch bản, Hermes gọi `revise_script` thay vì tự viết
  lại.
- Test: trạng thái hợp lệ/không hợp lệ, trần số lần, `note` chứa câu lệnh lạ vẫn chỉ là dữ liệu, kết quả đi qua
  Brand Guard, không gọi Publisher.
- Sau này có thể thêm `revise_motion` cho Motion Designer theo cùng mẫu; chưa làm trong đợt này.

## Gắn nhãn để đo
- Thêm `prompt_version` (ví dụ `writer-en-v1`) vào manifest gói ở bước dựng gói trong `content/`, để Analyst
  (Vuong) so nhóm cũ/mới theo từng video. Không sửa `package.py` (Max giữ trong tuần cho phase 05). Tên trường chốt
  trong PR này và báo Vuong.
- Lượt A/B 10 lần chạy tốn request model. Trước khi chạy, kiểm hạn mức của provider dây chuyền chữ (OpenRouter
  `:free` hoặc OpenCode Go) để không làm hết lượt của job thật trong ngày.

## Tiêu chí
- Tỉ lệ qua cổng của prompt mới không thấp hơn prompt cũ trên 5 brief mẫu.
- Giám đốc chọn bản mới ở ít nhất 3/5 cặp chấm mù. Không đạt thì dừng và hỏi lại, không merge.
- Không có câu tiếng Anh lọt vào lời kể hay caption.

## Kiểm tra
- `uv run ... unittest discover -s services/ops -p 'test_*.py'`
- `python3 scripts/check_repo.py`
- `git diff --check`

## Rủi ro và rollback
- Model miễn phí có thể trộn tiếng Anh vào lời kể. Cổng tiếng Việt đã có sẽ chặn trường hợp này.
- Rollback: revert PR. Prompt nằm trong code nên không cần migration.

## Nhân viên AI thay đổi trên server
Copywriter, Motion Designer, Kiểm frame, Đạo diễn dựng đổi sang prompt tiếng Anh. Hermes có thêm công cụ `revise_script` để giao Copywriter sửa hook.
