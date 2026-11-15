# Image Factory

Tạo hình minh họa **hoạt hình** cho cảnh `ai_image` (T045, Issue #214) bằng model mở trên GPU của server,
không mạng, 0 USD. Plan: [`plans/261115-1130-214-ai-cartoon-images/`](../../plans/261115-1130-214-ai-cartoon-images/plan.md).

## Trạng thái

- **Có:** `worker.py` (giao thức file, kiểm prompt, tiền tố phong cách, marker riêng), bộ tạo hình giả `fake`, test.
- **Chưa có:** Dockerfile, service compose và bộ tạo hình model thật (FLUX.1 [schnell], dự phòng SDXL base 1.0).
  Thêm cùng phase 01 của plan, khi đo được trên GPU của server trong giới hạn **12 GB VRAM**.

## Giao thức file (trong `/packages/<content_id>/`)

| File | Ai ghi | Nội dung |
|---|---|---|
| `image.request` | Ops | `version: 1`, `script_hash`, `images: [{scene_id, prompt, seed}]` (tối đa 6) |
| `assets/ai-<scene_id>.png` | worker | 1080×1920, ghi tên tạm rồi `os.replace`; tên suy từ `scene_id` |
| `images.json` | worker | bộ tạo hình, model, giấy phép, tiền tố phong cách, từng hình `{scene_id, file, seed, prompt, seconds}` |
| `images.done` / `images.failed` | worker | ghi cuối; `failed.reason`: `bad_request`, `prompt_rejected`, `model_unavailable`, `oom`, `worker_error` |

Hằng số và bộ đọc nằm trong `services/video-factory/protocol.py` (dùng chung với Ops và Video Factory). Yêu cầu
"đang chờ" theo cùng quy tắc mtime với `voice.request`/`render.request`. Worker chạy song song với lượt giọng trên
cùng gói nên dùng marker riêng `.image.inprogress`.

## An toàn nội dung

- Mọi prompt được ghép sau tiền tố phong cách hoạt hình phẳng (màu Channel Bible, không chữ); negative prompt chặn
  ảnh chụp, mặt người như thật, chữ, logo.
- Prompt có từ chỉ ảnh thật (`photo`, `photorealistic`, `realistic`, `ảnh chụp`, `người thật`, …) bị từ chối cả
  yêu cầu (`prompt_rejected`) trước khi tạo hình nào. Ops (phase 03) viết prompt nhân vật chung chung, không tên
  người thật; Brand Guard vẫn chấm an toàn người thật của kịch bản.

## Chạy và test

```sh
python3 services/image-factory/worker.py --packages /packages --once    # bộ tạo hình giả
python3 -m unittest discover -s services/image-factory -p 'test_*.py'
```
