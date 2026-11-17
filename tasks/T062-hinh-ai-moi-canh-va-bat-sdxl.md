---
id: T062
title: "[Hậu] Hình AI cho mọi cảnh có thể và bật SDXL trong luồng dựng"
stream: S2
issue: 294
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
SDXL (image-factory) đã chạy trên server và lượt hình đã có trong Dispatcher sau công tắc `IMAGE_FACTORY_ENABLED`
(đang tắt). Giám đốc chốt 16/11: dùng hình hoạt hình AI cho mọi cảnh có thể, giấy phép `ai-generated`. Làm theo
`plans/261115-1130-214-ai-cartoon-images/phase-05-every-scene-and-enable.md`.

## Tiêu chí nghiệm thu
- [ ] Số giây mỗi hình SDXL Lightning 1080x1920 trên GPU0 ghi vào #214 (Server check `image-bench`)
- [ ] `ai-generated` có trong `LICENSES` của `scripts/scene_script.py` và `docs/scene-script.md`
- [ ] Nâng `MAX_IMAGES_PER_REQUEST` (hiện 6, chỉ là hằng số an toàn) cho khớp số cảnh tối đa của kịch bản; test 8 và 12 cảnh không còn lỗi
- [ ] Nếu mỗi hình mất trên ~60 giây: đề xuất bật GPU1 (`image-gpu1`) để Hậu quyết
- [ ] Ngân sách thời gian lượt hình; cảnh vượt ngân sách hoặc lỗi rơi về preset; `report.json` ghi `ai_images` và `ai_image_fallbacks`
- [ ] Prompt writer mặc định `ai_image` trừ cảnh số liệu, bản đồ, timeline; không vẽ người thật giống mặt
- [ ] `IMAGE_FACTORY_ENABLED`, `COMPOSE_PROFILES`, `IMAGE_MODEL_HOST_DIR`, `IMAGE_PASS_BUDGET_SECONDS` được deploy quản lý và có trong `check-deploy-config.sh`
- [ ] Bật trên server; một video thật dựng ≤ 15 phút (phase 04 của plan, cùng Vuong)

## Ghi chú
Làm cùng T045 (Vuong); T045 đóng khi Giám đốc chấm hình qua bước duyệt gói. Không sửa `services/ops/approvals.py`
(đang có T056/T058).
