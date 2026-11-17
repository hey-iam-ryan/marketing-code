---
title: "Video dài hơn 60 giây, bỏ trần token, sửa bộ lọc prompt hình AI"
status: completed
issue: 294
branch: feat/294-longer-video
---

# Video dài hơn 60 giây, bỏ trần token, sửa bộ lọc prompt

## Bối cảnh

Lượt chạy thật vn-0202 (thẻ #281, 16/11) bị Giám đốc chấm không đạt: cốt truyện mỏng,
cần idea dài hơn 60 giây. Lượt đó còn lộ hai lỗi: writer hết `max_tokens` vì suy luận, và
bộ lọc prompt của image-factory chặn nhầm cụm phủ định "không giống mặt người thật" (3/7
cảnh mất hình AI). Chủ dự án quyết định ngày 17/11: bỏ trần token, làm video dài hơn 60
giây, sửa bộ lọc prompt.

> **Cập nhật khi merge `main` (17/11):** PR #314 đã nâng giới hạn Shorts lên 180 giây theo quyết
> định của Giám đốc cùng ngày. Nhánh này theo quyết định đó: giới hạn gate/QA là 180 giây, writer vẫn
> nhắm 90-120 giây. Các chỗ ghi "trần 120 giây" bên dưới là thiết kế ban đầu, đã thay bằng 180 giây.
> Rủi ro 50 MB của Telegram tăng: video 180 giây ước ~61 MB ở bitrate bản 40 giây.

## Contract

- **Outcome:** kịch bản và video dọc 9:16 dài tới 120 giây đi hết pipeline (gate kịch bản,
  giọng, hình, motion, dựng, QA gói); writer và motion không gửi `max_tokens`; mô tả hình
  có cụm phủ định không bị chặn nhầm.
- **Constraints:** giữ khung 1080x1920 và định dạng `short` (không làm định dạng ngang
  16:9). Trần 120 giây vì Telegram Bot API giới hạn 50 MB khi gửi video duyệt (bản 40 giây
  nặng 13,4 MB, ~0,34 MB/giây); không sửa `services/ops/approvals.py`. Không đổi số request
  tối đa của từng vai trò. Không gọi LLM thật trong test.
- **Non-goals:** định dạng long ngang; nén lại video; đổi tiêu chí chất lượng cốt truyện của
  writer/reviewer ngoài độ dài; đổi model.
- **Acceptance:** các mục ở bảng Thiết kế có test, mọi kiểm tra bắt buộc đạt.

## Thiết kế

1. **Giới hạn thời lượng 120 giây cho `short`.** `scripts/scene_script.py`
   `MAX_TOTAL_SECONDS["short"] = 120.0`; `services/ops/content/package_qa.py` dùng cùng
   ngưỡng (`MAX_SHORT_SECONDS = 120.0`, thông báo lỗi và docstring cập nhật). Video Factory
   `_check_length` đã đọc từ `scene_script.max_total_seconds`, không cần đổi logic.
2. **Writer nhắm 90-120 giây.** Prompt writer (`services/ops/content/text_pipeline.py`) nêu
   rõ tổng thời lượng mục tiêu 90-120 giây, tối đa 120 giây. Rà mọi chỗ còn ghi "60 giây"/
   "60s" trong prompt writer, reviewer (Brand Guard), motion, caption và sửa cho khớp
   (giữ quy tắc hook 3 giây đầu và twist trước giây 15).
3. **Channel Bible.** `templates/channel-bible.vn.md` mục 1 đổi "kể trong 60 giây" thành
   "kể trong 90-120 giây"; tăng phiên bản Bible (1.1 → 1.2) và ngày cập nhật 2026-11-17.
   Cập nhật test/fixture phụ thuộc phiên bản Bible.
4. **Bỏ trần token.** `content/llm.py` `reply(max_tokens: int | None = 2000)`: `None` thì
   không đưa `max_tokens` vào payload; giá trị khác giữ kiểm tra hiện tại. Writer (cả hai
   lời gọi) và motion (ba lời gọi) truyền `None`; xoá hằng `SCRIPT_OUTPUT_MAX_TOKENS` và
   `MOTION_OUTPUT_MAX_TOKENS`. Reviewer, caption, scoring giữ trần (đầu ra ngắn, có giới hạn).
   Xử lý `finish_reason == "length"` giữ nguyên (provider vẫn có trần riêng).
5. **Bộ lọc prompt hiểu phủ định.** `services/image-factory/worker.py`: chỉ bỏ qua từ
   realism khi ngay trước là từ phủ định hoặc chỉ có các từ đệm cố định xen giữa; cũng hỗ trợ
   `non-photorealistic`. Từ khẳng định vẫn bị chặn.
6. **Writer không dùng từ cấm.** Prompt writer dặn mô tả hình không dùng các từ "người
   thật", "ảnh thật", "chân thực", "photorealistic" kể cả dạng phủ định; diễn đạt bằng
   "nhân vật hoạt hình, không giống ai cụ thể".
7. **Docs.** `docs/scene-script.md`, README của ops/video-factory/image-factory và
   `docs/design-phong-marketing-ai.md` cập nhật chỗ ghi giới hạn 60 giây, trần token, bộ lọc.
8. **Dùng ảnh AI trong motion.** Prompt gắn `ai_image_asset` theo cảnh; sau khi dựng kế hoạch,
   override xác định entry hợp lệ chưa dùng ảnh bằng `news-image-zoom`, và ghi các cảnh thay
   trong `image_overrides` không cần request LLM mới. Cảnh cuối giữ CTA từ slot chữ hoặc câu
   narration cuối; lỗi render override giữ cảnh gốc.

## Phase

| Phase | Việc | File chính | Kiểm tra |
|---|---|---|---|
| A | Thiết kế 1-3, 6 | `scripts/scene_script.py`, `services/ops/content/package_qa.py`, `services/ops/content/text_pipeline.py`, `services/ops/content/motion.py`, `services/ops/content/captions.py`, `templates/channel-bible.vn.md`, test liên quan | kịch bản 110 giây hợp lệ, 121 giây bị từ chối; QA gói 110 giây đạt, 121 giây trượt; prompt writer chứa 90-120 và lời dặn từ cấm |
| B | Thiết kế 4 | `services/ops/content/llm.py`, `text_pipeline.py`, `motion.py`, test liên quan | payload không có `max_tokens` khi `None`; writer/motion gọi với `None`; reviewer giữ trần |
| C | Thiết kế 5 | `services/image-factory/worker.py`, test | "không giống mặt người thật" qua; "người thật", "photorealistic" vẫn bị chặn; "no photo" qua |
| D | Thiết kế 7, roadmap | docs, plan này | `check_repo` |
| E | Thiết kế 8: gắn và ép dùng ảnh AI trong motion | `services/ops/content/motion.py`, test | Hoàn tất; prompt, override và `image_overrides` có test |
| F | Sửa sau review: phủ định, timeout, CTA/override, chuỗi 120 giây | image-factory, ops, video-factory, docs và skill liên quan | Hoàn tất sau kiểm thử; không gọi LLM trả phí |

## Kiểm tra bắt buộc

- `cd services/ops && python3 -m unittest discover -s . -p 'test_*.py'`
- `cd services/video-factory && python3 -m unittest discover -s . -p 'test_*.py'`
- `cd services/image-factory && python3 -m unittest discover -s . -p 'test_*.py'`
- `python3 -m unittest discover -s scripts -p 'test_*.py'`
- `python3 scripts/check_repo.py`, `python3 scripts/roadmap.py check`, `git diff --check`
- Lệnh test lấy theo `.github/workflows/ci.yml` nếu khác.

## Rủi ro

- Video 120 giây gần 41 MB; nếu bitrate cảnh động cao hơn bản 40 giây có thể vượt 50 MB
  và approvals từ chối gửi. Theo dõi kích thước ở lượt chạy thật; nếu vượt, cần PR riêng.
- Bỏ `max_tokens` làm chi phí một request writer/motion không còn chặn trên ở phía Ops.
- Thời gian dựng tăng (~6 phút cho 40 giây); `DISPATCHER_RENDER_TIMEOUT_SECONDS` mặc định
  3600 nhỏ hơn tổng trường hợp xấu của motion (3 × 600 giây) và renderer (2700 giây),
  chưa kể giọng; có thể báo quá hạn trong khi công việc vẫn chạy. Cấu hình thấp hơn 2700
  cũng có thể cảnh báo trước khi renderer hết hạn.
