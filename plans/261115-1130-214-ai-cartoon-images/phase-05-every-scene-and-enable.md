---
phase: 5
title: "Hình AI cho mọi cảnh có thể và bật trên server"
status: in-progress
owner: tranhau2005
---

# Phase 05 — Hình AI cho mọi cảnh có thể, bật trên server

## Quyết định của Giám đốc (2026-11-16)

- Dùng hình hoạt hình AI cho **mọi cảnh có thể** (thay cho đề xuất 1–3 cảnh "đinh" ở câu hỏi mở 2).
- `asset.license` cho hình AI là **`ai-generated`** (câu hỏi mở 3).
- Phong cách: hoạt hình phẳng, màu theo Channel Bible; không chữ trong hình.

## Hiện trạng đã kiểm trong repo (2026-11-16)

| Điểm | Bằng chứng | Hệ quả |
|---|---|---|
| Lượt hình trong bước dựng đã có, sau công tắc | `services/ops/dispatcher.py` (`IMAGE_FACTORY_ENABLED_ENV`, ~3051; ghi `image.request` ~3460–3575) | Chỉ cần bật; tắt thì cảnh `ai_image` dùng preset |
| **Giới hạn 6 hình mỗi yêu cầu** | `services/video-factory/protocol.py:46` `MAX_IMAGES_PER_REQUEST = 6`; vượt thì `StepError` (~3573) | **Kịch bản 8 cảnh `ai_image` làm hỏng cả bước dựng.** Phải sửa trước khi cho writer dùng mọi cảnh |
| Hình lỗi thì yêu cầu được ghi lại (thử lại), không rơi về preset theo cảnh | docstring ~3462–3463 | Một cảnh lỗi mãi có thể giữ video ở bước dựng |
| Writer biết loại cảnh nhưng không có hướng dẫn dùng | `services/ops/content/text_pipeline.py:155` | Gần như không bao giờ sinh `ai_image` |
| Danh mục giấy phép chưa có `ai-generated` | `scripts/scene_script.py:49` `LICENSES` | Kịch bản ghi `ai-generated` sẽ bị gate từ chối |
| Cấu hình chưa được deploy quản lý | `IMAGE_FACTORY_ENABLED`, `COMPOSE_PROFILES`, `IMAGE_MODEL_HOST_DIR` không có trong `infra/settings.env.managed`, không có GitHub Variable | Bật bằng tay trên server sẽ mất khi ai đó sửa; nên đưa vào danh sách được quản lý |
| Chỉ GPU0, 12 GB VRAM | PR #261 đã merge; `settings.env.example:30` `COMPOSE_PROFILES=video,image` | Một hàng đợi hình, thời gian dựng tăng theo số cảnh |
| Model mặc định | `docker-compose.yml`: `IMAGE_GENERATOR=sdxl`, `IMAGE_SDXL_ACCEL=lightning` | SDXL Lightning (ít bước), model mount từ `IMAGE_MODEL_HOST_DIR` |

## Việc (TDD, test đỏ trước; model giả trong CI)

1. **Đo trước khi làm:** chạy Server check `image-bench` (issue `214`), ghi số giây mỗi hình 1080×1920 với SDXL
   Lightning trên GPU0 vào #214. Số này quyết định ngân sách ở bước 4.
2. **Giấy phép:** thêm `ai-generated` vào `LICENSES` (`scripts/scene_script.py`) và `docs/scene-script.md`;
   `asset.source` ghi model và giấy phép model (vd `sdxl-base-1.0 · CreativeML Open RAIL++-M`). Test gate.
3. **Không còn hỏng vì nhiều cảnh — nâng hằng số:** `MAX_IMAGES_PER_REQUEST = 6` chỉ là hằng số an toàn, dùng ở hai
   chỗ kiểm tra (`services/ops/dispatcher.py` ~3571 khi ghi yêu cầu, `services/video-factory/protocol.py` ~404 khi đọc).
   image-factory làm từng hình và báo tiến độ sau mỗi hình (`touch_inprogress`), khởi động lại thì làm tiếp, nên yêu
   cầu nhiều hình không bị coi là treo. Đổi hằng số cho khớp số cảnh tối đa mà `scripts/scene_script.py` cho phép (kiểm
   số này trước, dự kiến khoảng 12). **Không** chia nhiều yêu cầu (không nhanh hơn trên một GPU). Test 8 và 12 cảnh
   `ai_image` không còn `StepError`/`ProtocolError`.
4. **Ngân sách thời gian và rơi về preset theo cảnh:** cấu hình `IMAGE_PASS_BUDGET_SECONDS` (mặc định theo số đo
   bước 1 sao cho cả video ≤ 15 phút). Hết ngân sách, hoặc một cảnh lỗi sau một lần thử lại, thì **cảnh đó** dùng
   preset (chữ chuyển động hoặc nhân vật vẽ sẵn) và video vẫn dựng tiếp. `report.json` ghi `ai_images` (cảnh, model,
   seed) và `ai_image_fallbacks` (cảnh, lý do). Test: hết ngân sách giữa chừng; một cảnh lỗi; tất cả lỗi.
5. **Writer dùng hình AI cho mọi cảnh có thể:** prompt writer (`text_pipeline.py`) mặc định `visual.type: ai_image`
   kèm `visual.description` mô tả cảnh theo phong cách hoạt hình phẳng, màu Channel Bible, không chữ; **ngoại lệ**
   cảnh số liệu, bản đồ, timeline vẫn dựng bằng code. Luật cứng: người có thật chỉ vẽ dạng hoạt hình, không giống mặt,
   không tên người thật trong prompt (bộ lọc của image-factory đã chặn; prompt writer cũng phải tránh). Test với LLM giả.
6. **Cấu hình được quản lý:** thêm `IMAGE_FACTORY_ENABLED`, `COMPOSE_PROFILES`, `IMAGE_MODEL_HOST_DIR`,
   `IMAGE_PASS_BUDGET_SECONDS` vào `infra/settings.env.managed` và `scripts/check-deploy-config.sh` (tùy chọn, không
   bí mật); cập nhật `docs/credentials.md`.
7. **Thiết kế:** sửa `docs/design-phong-marketing-ai.md` (đoạn "ảnh AI chỉ cho cảnh đinh") theo quyết định mới, giữ
   ghi chú lịch sử; cập nhật câu hỏi mở 2 và 3 trong `plan.md` là đã chốt.

## Khi nào bật GPU1

Chỉ khi số đo bước 1 cho thấy mỗi hình mất **trên khoảng 60 giây** (cả video dễ vượt 15 phút dù có ngân sách): đề xuất
bật profile `image-gpu1` (đã có, ~9 GB VRAM) để hai GPU tạo hình song song. GPU1 đang dành cho việc khác (PR #261), nên
Hậu quyết định. Dưới ngưỡng đó, giữ GPU0 và để ngân sách thời gian lo phần còn lại.

## Bật trên server (sau khi PR merge)

Đặt Variable `IMAGE_FACTORY_ENABLED=true`, `COMPOSE_PROFILES=video,image`, `IMAGE_MODEL_HOST_DIR=<thư mục model>`;
deploy; Server check `image-bench` lần nữa để chắc container chạy. Sau đó làm phase 04 với video thật (vd `vn-0202`).

## Tiến độ bật (2026-11-16)

Đã bật trên server trước các việc 2–6 theo yêu cầu của Hậu: bench đạt (SDXL `lightning` ~5,6 s/hình GPU0, ~6,9 s GPU1,
nên dưới ngưỡng 60 s) nhưng Hậu vẫn cho chạy **cả GPU1** (`image-gpu1`); `COMPOSE_PROFILES` và
`IMAGE_FACTORY_ENABLED=1` đặt trực tiếp trong `settings.env` trên server (chưa qua `settings.env.managed`, việc 6).
Việc 2–7 được triển khai trong plan `261116-1501-294-ai-image-every-scene`; xác minh video thật vẫn cần master thực hiện sau merge.

## Done means

- Kịch bản 8 cảnh đi hết bước dựng không lỗi; ≥ 6 cảnh là `ai_image` khi đủ ngân sách.
- Tổng thời gian dựng một video ≤ 15 phút; cảnh vượt ngân sách hoặc lỗi được ghi trong `ai_image_fallbacks`.
- `asset.license: ai-generated` qua được gate; `ai_disclosure.synthetic_images: true`; nhãn nội dung tổng hợp khi đăng.
- Unittest `services/ops`, `services/video-factory`, `services/image-factory`, `scripts` đạt; `check_repo.py`,
  `roadmap.py check` đạt.

## Không làm

FLUX; hình người trông như thật; chữ trong hình; đổi luật duyệt; commit model hay ảnh sinh ra.

## Rủi ro

- YouTube YPP: video toàn hình AI dễ bị xếp "nội dung hàng loạt". Lúc nào T035 cho thấy bị hạn chế, hạ số cảnh bằng
  cấu hình writer, không cần sửa code.
- Thời gian dựng tăng theo số cảnh trên một GPU; ngân sách ở bước 4 giữ video ≤ 15 phút.
