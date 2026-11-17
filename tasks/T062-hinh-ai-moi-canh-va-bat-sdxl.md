---
id: T062
title: "[Hậu] Hình AI cho mọi cảnh có thể và bật SDXL trong luồng dựng"
stream: S2
issue: 294
status: xong
wait: []
---
## Mục tiêu và đầu ra
SDXL (image-factory) đã chạy trên server và lượt hình đã có trong Dispatcher sau công tắc `IMAGE_FACTORY_ENABLED`
(đang tắt). Giám đốc chốt 16/11: dùng hình hoạt hình AI cho mọi cảnh có thể, giấy phép `ai-generated`. Làm theo
`plans/261115-1130-214-ai-cartoon-images/phase-05-every-scene-and-enable.md`.

## Tiêu chí nghiệm thu
- [x] Số giây mỗi hình SDXL Lightning 1080x1920 trên GPU0 ghi vào #214 (Server check `image-bench`)
  (Server check `image-bench` trên GPU0: `lightning` 5,2 s/hình, VRAM đỉnh 8,9 / 12 GB; lượt thật 16/11 trên #214:
  6,7–8,4 s/hình, nạp model 37,6 s)
- [x] `ai-generated` có trong `LICENSES` của `scripts/scene_script.py` và `docs/scene-script.md`
  (`LICENSES` trong `scripts/scene_script.py`; `docs/scene-script.md` mục giấy phép và `BG-LICENSE`; #302)
- [x] Nâng `MAX_IMAGES_PER_REQUEST` (hiện 6, chỉ là hằng số an toàn) cho khớp số cảnh tối đa của kịch bản; test 8 và 12 cảnh không còn lỗi
  (`MAX_IMAGES_PER_REQUEST = 24` trong `services/video-factory/protocol.py`;
  `test_image_flow.py::test_many_image_jobs_and_invalid_budget` chạy 8, 12, 24 và 25 cảnh)
- [x] Nếu mỗi hình mất trên ~60 giây: đề xuất bật GPU1 (`image-gpu1`) để Hậu quyết
  (không cần: mỗi hình dưới 10 giây. Hậu vẫn bật `image-gpu1`, deploy 17/11 chạy cả `image-factory-gpu1`)
- [x] Ngân sách thời gian lượt hình; cảnh vượt ngân sách hoặc lỗi rơi về preset; `report.json` ghi `ai_images` và `ai_image_fallbacks`
  (`IMAGE_PASS_BUDGET_SECONDS`, mặc định 600; cảnh lỗi/hết giờ rơi về preset với lý do trong `ai_image_fallbacks`;
  `test_image_flow.py::test_timeout_generates_fallback_and_video_report` và các test timeout; #302)
- [x] Prompt writer mặc định `ai_image` trừ cảnh số liệu, bản đồ, timeline; không vẽ người thật giống mặt
  (mục "HÌNH MINH HỌA" của prompt writer trong `services/ops/content/text_pipeline.py`; bộ lọc prompt của
  image-factory cho qua câu phủ định như "không giống mặt người thật" (#309))
- [x] `IMAGE_FACTORY_ENABLED`, `COMPOSE_PROFILES`, `IMAGE_MODEL_HOST_DIR`, `IMAGE_PASS_BUDGET_SECONDS` được deploy quản lý và có trong `check-deploy-config.sh`
  (`infra/settings.env.managed`, `.github/workflows/deploy.yml` và `scripts/check-deploy-config.sh`)
- [x] Bật trên server; một video thật dựng ≤ 15 phút (phase 04 của plan, cùng Vuong)
  (16/11 thẻ #281: dựng khoảng 6 phút, QA gói đạt, có nhãn AI; 17/11 thẻ #347 (Napoleon): từ lúc dựng tới gói
  khoảng 10 phút, gói được duyệt và xếp hàng đăng)

## Ghi chú
Làm cùng T045 (Vuong); T045 đóng khi Giám đốc chấm hình qua bước duyệt gói. Không sửa `services/ops/approvals.py`
(đang có T056/T058).
