---
phase: 3
title: "Ops: lượt tạo hình trong bước dựng"
status: in-progress
owner: vuongnguyen-se
---

# Phase 03 — Ops: lượt tạo hình

## Việc

1. `VideoFactoryRenderStep.start` (`services/ops/dispatcher.py`): nếu kịch bản có cảnh `ai_image`, ghi
   `image.request` ghim cùng `script_hash`, song song với `voice.request`. Prompt lấy từ `visual.description` của
   cảnh, seed cố định theo `content_id` + cảnh để chạy lại ra cùng hình.
2. `status`: chỉ gọi motion khi đã có `voice.done` **và** (không cần hình hoặc `images.done`). `images.failed` →
   báo lỗi về Dispatcher như `voice.failed`; Giám đốc thấy lý do.
3. Motion nhận `assets/ai-<scene>.png` như asset có sẵn; `reset` và digest mới xóa cả file hình.
4. `report.json` (worker video) ghi `ai_images[]` từ `images.json`; cổng `BG-AI-FLAG` đã có giữ
   `synthetic_images: true`. Gói đăng YouTube đặt cờ nội dung tổng hợp khi có hình AI.
5. Giấy phép: thêm `ai-generated` vào danh mục `asset.license` trong `scripts/scene_script.py` và `docs/scene-script.md`
   (chờ Giám đốc đồng ý, câu hỏi mở 3 trong `plan.md`).

## Test

Test luồng như `services/ops/content/test_voice_first_flow.py`, thêm image-factory giả: có cảnh `ai_image` → chờ
cả hai lượt; không có → luồng như cũ; `images.failed` → Dispatcher thấy lỗi; digest đổi → bỏ hình cũ.

## Rủi ro

Lượt hình chậm hơn lượt giọng làm video chờ lâu hơn: giới hạn số cảnh và timeout riêng, số đo lấy từ phase 01.

## Kết quả (15/11)

Đã làm trong `services/ops/dispatcher.py` sau công tắc `IMAGE_FACTORY_ENABLED` (tắt mặc định, để video có
cảnh `ai_image` không chờ container chưa chạy). Bước 5 (giá trị `ai-generated` cho `asset.license`) chờ Giám đốc;
test hiện dùng `licensed`. Bật công tắc trên server cùng PR thêm container ở phase 01.
