# Image Factory

Tạo hình minh họa **hoạt hình** cho cảnh `ai_image` (T045, Issue #214) bằng model mở trên GPU của server,
không mạng, 0 USD. Plan: [`plans/261115-1130-214-ai-cartoon-images/`](../../plans/261115-1130-214-ai-cartoon-images/plan.md).

## Trạng thái

- **Có:** `worker.py` (giao thức file, kiểm prompt, tiền tố phong cách, marker riêng), `generators.py` (SDXL base 1.0
  fp16 mặc định; FLUX.1 [schnell] nén NF4 + CPU offload), `Dockerfile` (torch 2.14.1 CUDA 13.0, thư viện ghim trong
  `requirements-image.txt`), service compose `image-factory` sau profile `image`, kiểm tra `image-bench` trong workflow
  Server check, test với bộ tạo hình giả.
- **Chưa bật:** deploy không build/khởi động service (profile `image` chưa có trong `COMPOSE_PROFILES`), Ops chỉ gửi
  `image.request` khi `IMAGE_FACTORY_ENABLED` bật. Bật cả hai sau khi `image-bench` đạt (≤ 12 GB VRAM, ≤ 15 phút/video).

## Model trên server

Tải một lần bằng tài khoản Hugging Face của chủ server (FLUX.1 [schnell] gated: chấp nhận điều kiện trên trang model;
token chỉ đọc, giữ riêng, nằm ở `~/.cache` chứ không trong thư mục model), ghim revision:

```sh
M="$HOME/marketing-deploy/shared/models/image"; mkdir -p "$M/hub"
hf download black-forest-labs/FLUX.1-schnell --revision 741f7c3ce8b383c54771c7003378a50191e9efe9   --exclude "flux1-schnell.safetensors" "ae.safetensors" --cache-dir "$M/hub"          # 33,7 GB
hf download stabilityai/stable-diffusion-xl-base-1.0 --revision 462165984030d82259a11f4367a4eed129e94a7b   --include "*.json" "*.txt" "*/*.fp16.safetensors" --cache-dir "$M/hub"                # 7,1 GB
chmod -R a+rX "$M"; find "$M" -name token    # phải không in gì
```

Đặt `IMAGE_MODEL_HOST_DIR` trong `settings.env` trỏ tới thư mục đó; compose mount chỉ đọc vào `/models`
(`HF_HOME=/models`, `HF_HUB_OFFLINE=1`). GPU và giới hạn VRAM: `IMAGE_FACTORY_GPU` (mặc định 0),
`IMAGE_FACTORY_VRAM_GB` (mặc định 12, chặn cứng trong tiến trình bằng `set_per_process_memory_fraction`).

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
python3 services/image-factory/worker.py --packages /packages --once --generator fake
python3 -m unittest discover -s services/image-factory -p 'test_*.py'
```
