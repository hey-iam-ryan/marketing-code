---
phase: 2
title: "Container image-factory"
status: in-progress
owner: vuongnguyen-se
---

# Phase 02 — Container image-factory

## Giao thức file (cạnh `voice.request` trong `/packages/<id>/`)

| File | Ai ghi | Nội dung |
|---|---|---|
| `image.request` | Ops | version 1, `script_hash`, danh sách `{scene_id, prompt, seed}` |
| `assets/ai-<scene_id>.png` | image-factory | 1080×1920, ghi tên tạm rồi `os.replace` |
| `images.json` | image-factory | model, revision, giấy phép, từng hình `{scene_id, file, seed, prompt, seconds}` |
| `images.done` / `images.failed` | image-factory | ghi cuối; `failed` có `reason` (`bad_request`, `prompt_rejected`, `model_unavailable`, `oom`, ...) |

Quy tắc "pending" giống `protocol.py`: yêu cầu đang chờ khi chưa có `done`/`failed` mới hơn nó. Tái dùng
`protocol.py` (đọc JSON an toàn, đường dẫn trong gói, chặn symlink) thay vì viết lại.

## Container

- `services/image-factory/` (Dockerfile, `worker.py`, `requirements` ghim + constraints); base CUDA runtime,
  `torch` + `diffusers` ghim phiên bản; không tải model lúc build (kiểm như Dockerfile video-factory).
- Compose: profile `image`, `network_mode: none`, `read_only: true`, chỉ GPU được phép
  (`deploy.resources.reservations.devices`, `device_ids`), model mount chỉ đọc, `HF_HUB_OFFLINE=1`, không key.
- Một yêu cầu mỗi lần; nạp model một lần rồi giữ (vòng lặp như worker video).

## Phong cách và an toàn (worker kiểm lại, không tin Ops)

- Tiền tố phong cách cố định (hoạt hình phẳng, màu Channel Bible) ghép trước mọi prompt; negative prompt chặn
  "photo, photorealistic, realistic face".
- Từ chối (`prompt_rejected`) prompt có từ chỉ ảnh thật hoặc có tên riêng người; Ops viết prompt nhân vật chung chung.
- Không vẽ chữ trong hình (chữ là lớp code của kit).

## Test (CI, không GPU, không model)

Pipeline giả trả PNG đơn sắc: hợp đồng file, pending/done/failed, chặn symlink, từ chối prompt, tiền tố phong cách
luôn có, restart giữa chừng không để file dở. Kiểm image build trong workflow như `video-factory-image.yml`.
