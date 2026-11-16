---
title: "Hình AI cho mọi cảnh có thể, ngân sách thời gian, cấu hình được quản lý (T062)"
description: "Làm việc 2–7 của phase 05 plan 261115-1130-214-ai-cartoon-images; việc 1 (bench) và bật GPU đã xong"
status: in-progress
priority: P2
branch: feat/294-ai-image-every-scene
tags: [image-factory, ops, video-factory, t062, t045]
blocks: [T045]
created: 2026-11-16
---

# Hình AI cho mọi cảnh có thể (T062, Issue #294)

Contract (Outcome, quyết định, Done means, Không làm) nằm ở
[phase 05](../261115-1130-214-ai-cartoon-images/phase-05-every-scene-and-enable.md). Plan này chỉ ghi cách làm.
Mức: **Rủi ro** (nhiều service, hợp đồng file giữa Ops ↔ image-factory ↔ video-factory, cấu hình deploy).

## Đã xong trước plan này

- Bench SDXL Lightning: ~5,6 s/hình GPU0, ~6,9 s GPU1 (dưới ngưỡng 60 s). Hậu vẫn cho chạy cả GPU1.
- `COMPOSE_PROFILES` và `IMAGE_FACTORY_ENABLED=1` đang đặt tay trong `settings.env` trên server.

## Hiện trạng code (đã kiểm 2026-11-16, graph generation 2026-11-16T07:39:13Z)

- `services/video-factory/protocol.py:46` `MAX_IMAGES_PER_REQUEST = 6`; kiểm ở `read_image_request` (~404) và
  `services/ops/dispatcher.py` `_image_jobs` (~3632, `StepError`). Caller duy nhất của `_image_jobs`:
  `VideoFactoryRenderStep._ensure_image_request` ← `start`.
- `scripts/scene_script.py` không giới hạn số cảnh; chỉ `MAX_TOTAL_SECONDS = {"short": 60.0}`, long không giới hạn.
- `services/image-factory/worker.py` `process()`: **một prompt bị chặn → `PromptRejected` cho cả yêu cầu**; một hình
  lỗi → `images.failed` cho cả yêu cầu. Dispatcher (`_image_state` → `RenderStatus("failed", "hình AI: …")`) làm hỏng
  bước dựng; yêu cầu được ghi lại nên một cảnh lỗi mãi giữ video ở bước dựng.
- `services/video-factory/worker.py` `_ai_images` chỉ ghi hình có file trong `assets/`; cảnh `ai_image` không có hình
  đã dùng preset (`presets.py` `"ai_image": "image"`, giống khi công tắc tắt).
- Writer (`services/ops/content/text_pipeline.py` ~155) chỉ liệt kê `ai_image` trong schema, không hướng dẫn dùng.

## Thiết kế

1. **Giới hạn:** `MAX_IMAGES_PER_REQUEST = 24` (long không có trần số cảnh; 24 × ~6 s ≈ 2,5 phút, ngân sách mới là
   giới hạn thật). Ops chỉ gửi 24 cảnh đầu; protocol vẫn từ chối yêu cầu vượt giới hạn.
2. **Ngân sách:** Ops đọc `IMAGE_PASS_BUDGET_SECONDS` (mặc định 600, số nguyên dương; giá trị sai → mặc định) và ghi
   `budget_seconds` vào `image.request`. `read_image_request` chấp nhận trường này (tùy chọn, số nguyên 1..3600;
   thiếu → không giới hạn, tương thích yêu cầu cũ). image-factory tính từ lúc bắt đầu tạo hình; hết ngân sách thì
   bỏ các cảnh còn lại với lý do `budget`.
3. **Rơi về preset theo cảnh trong image-factory:** prompt bị chặn → cảnh đó lý do `prompt_rejected`, không chạy
   model; hình lỗi → thử lại **một** lần, vẫn lỗi → lý do `generation_failed`. Luôn ghi `images.json` + `images.done`
   kể cả khi mọi cảnh lỗi; `images.json` thêm `fallbacks: [{scene_id, reason}]`. Giữ nguyên: OOM/thiếu tài nguyên ở
   GPU1 vẫn hoãn (`defer_on_resource_error`); model không nạp được (`GeneratorUnavailable` lúc nạp) vẫn là
   `images.failed` để không im lặng mất cả lượt hình (Dispatcher báo lỗi như hiện tại); request hỏng vẫn
   `images.failed`.
4. **Chặn treo phía Ops:** yêu cầu hình còn `pending` quá `budget_seconds + 300` giây (container chết) thì Dispatcher
   coi như xong không hình: mọi cảnh rơi về preset, lý do `image_timeout`, video dựng tiếp. Ghi lý do vào chỗ
   video-factory đọc được (vd `images.json` do Ops viết với `images: []` và `fallbacks`), không thêm file mới nếu tránh
   được.
5. **report.json:** giữ `ai_images`; thêm `ai_image_fallbacks: [{scene_id, reason}]` đọc từ `images.json`, cộng cảnh
   `ai_image` không có hình mà cũng không có trong `fallbacks` (lý do `missing`). Không có cảnh `ai_image` → `[]`.
6. **Writer:** mặc định `visual.type: ai_image` cho mọi cảnh có thể, `visual.description` tả cảnh kiểu hoạt hình
   phẳng, màu Channel Bible, không chữ; ngoại lệ cảnh số liệu (`chart_code`), bản đồ (`map_code`), timeline
   (`timeline_code`). Không tên người thật, không "ảnh thật/photorealistic"; người có thật chỉ là nhân vật hoạt hình
   không giống mặt. `asset: {source: "sdxl-base-1.0 · CreativeML Open RAIL++-M", license: ai-generated}`,
   `synthetic_images: true`.
7. **Giấy phép:** thêm `ai-generated` vào `LICENSES` và `docs/scene-script.md`.
8. **Cấu hình được quản lý:** `IMAGE_FACTORY_ENABLED`, `COMPOSE_PROFILES`, `IMAGE_MODEL_HOST_DIR`,
   `IMAGE_PASS_BUDGET_SECONDS` vào `infra/settings.env.managed`, `infra/settings.env.example`, `vars.*` trong
   `.github/workflows/deploy.yml`, `scripts/check-deploy-config.sh` (tùy chọn) và bảng `docs/credentials.md`.
   `IMAGE_PASS_BUDGET_SECONDS` cũng truyền vào container Ops trong `infra/docker-compose.yml`.
   Lưu ý: `settings.env.managed` ghi "chỉ key của Ops/Planner/Analyst/Dispatcher"; cập nhật câu đó cho key compose.
9. **Tài liệu:** `docs/design-phong-marketing-ai.md` (đoạn ảnh AI chỉ cho cảnh "đinh" → mọi cảnh có thể, giữ ghi chú
   lịch sử); phase 05 + `plan.md` của plan 261115 (trạng thái, câu hỏi mở); README image-factory về `fallbacks` và
   `budget_seconds`; `docs/` mô tả giao thức file nếu có.

## Phase

| # | Việc | File chính | Kiểm tra |
|---|---|---|---|
| A | Giấy phép, giới hạn 24, writer | `scripts/scene_script.py`, `docs/scene-script.md`, `services/video-factory/protocol.py`, `services/ops/dispatcher.py` (`_image_jobs`), `services/ops/content/text_pipeline.py` | test gate `ai-generated`; 8 và 12 cảnh không `StepError`/`ProtocolError`; 25 cảnh gửi 24 hình và các cảnh còn lại dùng preset; protocol từ chối request vượt 24; prompt writer có luật mới (LLM giả) |
| B | Ngân sách, rơi về preset theo cảnh, chặn treo, report | `services/image-factory/worker.py`, `services/video-factory/protocol.py`, `services/ops/dispatcher.py`, `services/video-factory/worker.py`, `services/ops/content/test_image_flow.py` | hết ngân sách giữa chừng; một cảnh lỗi (thử lại 1 lần); prompt bị chặn một cảnh; tất cả lỗi → vẫn `images.done`, video dựng; treo quá hạn → `image_timeout`; `report.json` có `ai_images` và `ai_image_fallbacks` |
| C | Cấu hình và tài liệu | `infra/*`, `.github/workflows/deploy.yml`, `scripts/check-deploy-config.sh`, `docs/*`, plan 261115 | actionlint, compose config với env giả, `bash -n`/shellcheck |

Các phase A, B, C đã triển khai và kiểm thử bằng model giả. Review độc lập, merge và kiểm tra thực tế trên
server do master thực hiện; video thật vẫn cần được phép trước khi gọi LLM/TTS.

Không sửa `services/ops/approvals.py` (T056/T058 đang làm).

## Kiểm tra bắt buộc

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
python3 -m unittest discover -s services/video-factory -p 'test_*.py'
python3 -m unittest discover -s services/image-factory -p 'test_*.py'
python3 -m unittest discover -s scripts -p 'test_*.py'
python3 scripts/check_repo.py && python3 scripts/roadmap.py check && git diff --check
bash -n scripts/check-deploy-config.sh && shellcheck -S warning scripts/check-deploy-config.sh
```

(Lệnh test chính xác theo `.github/workflows/ci.yml` nếu khác.)

## Sau merge

Đặt Variable `IMAGE_FACTORY_ENABLED=1`, `COMPOSE_PROFILES=<giá trị đang chạy trên server>`, `IMAGE_MODEL_HOST_DIR`,
`IMAGE_PASS_BUDGET_SECONDS=600`; theo dõi Deploy; Server check `image-bench`. Rồi phase 04: một video thật (master xin
phép trước vì gọi LLM/TTS), Giám đốc duyệt qua bước duyệt gói.

## Rủi ro

- Đổi hợp đồng `images.json`/`image.request`: chỉ thêm trường tùy chọn, yêu cầu cũ vẫn đọc được.
- `COMPOSE_PROFILES` do deploy quản lý: Variable phải giữ đủ profile đang chạy (video, image, image-gpu1, dashboard…),
  nếu không deploy sẽ tắt container. Key rỗng thì giữ dòng trên server (đúng hành vi `write-settings-env.sh`).
