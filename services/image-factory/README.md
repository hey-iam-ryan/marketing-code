# Image Factory

Tạo hình minh họa **hoạt hình** cho cảnh `ai_image` (T045, Issue #214) bằng model mở trên GPU của server,
không mạng, 0 USD. Plan: [`plans/261115-1130-214-ai-cartoon-images/`](../../plans/261115-1130-214-ai-cartoon-images/plan.md).

## Trạng thái

- **Có:** hai worker dùng chung hàng đợi, SDXL base với VAE fp16-fix, Lightning hoặc LCM, LoRA phong cách tùy chọn và benchmark lưu ảnh mẫu.
- Bật profile `image`; GPU1 (`image-gpu1`) chỉ dùng khi được chủ server cho phép (đã cho phép ngày 16/11).
  Benchmark 15/11 trên GPU0: `lightning` 5,2 s/hình, VRAM đỉnh 8,9 GB / 12 GB (#214). Ops chỉ gửi `image.request`
  khi `IMAGE_FACTORY_ENABLED` bật.

## Model trên server

Tải một lần trên server, ghim revision; không tải FLUX cho benchmark này:

```sh
M="$HOME/marketing-deploy/shared/models/image"
mkdir -p "$M/hub" "$M/loras"
hf download stabilityai/stable-diffusion-xl-base-1.0 --revision 462165984030d82259a11f4367a4eed129e94a7b --include "*.json" "*.txt" "*/*.fp16.safetensors" --cache-dir "$M/hub"
hf download madebyollin/sdxl-vae-fp16-fix --revision 207b116dae70ace3637169f1ddd2434b91b3a8cd --include config.json diffusion_pytorch_model.safetensors --cache-dir "$M/hub"
hf download ByteDance/SDXL-Lightning --revision c9a24f48e1c025556787b0c58dd67a091ece2e44 --include sdxl_lightning_8step_lora.safetensors --cache-dir "$M/hub"
hf download latent-consistency/lcm-lora-sdxl --revision a18548dd4956b174ec5b0d78d340c8dae0a129cd --include pytorch_lora_weights.safetensors --cache-dir "$M/hub"
chmod -R a+rX "$M"
```

Đặt `IMAGE_MODEL_HOST_DIR` trỏ tới thư mục đó; `/models` mount chỉ đọc, container không mạng.
Đặt LoRA phong cách được phép sử dụng vào `$M/loras/`, khai báo tên file qua `IMAGE_STYLE_LORA`
và scale `(0, 2]` bằng `IMAGE_STYLE_LORA_SCALE` (mặc định 0,8).

| `IMAGE_SDXL_ACCEL` | Số bước | Guidance | Negative prompt |
|---|---:|---:|---|
| `none` | 28 | 6 | có |
| `lightning` (mặc định) | 8 | 0 | không |
| `lcm` | 8 | 1,5 | có |

Bật `COMPOSE_PROFILES=video,image` (chỉ GPU0). Service `image-factory-gpu1` (profile `image-gpu1`) vẫn có sẵn nếu sau
này được dùng GPU1; khi đó đo lại bằng `image-bench` trước khi bật.
GPU0 dùng `IMAGE_FACTORY_GPU`/`IMAGE_FACTORY_VRAM_GB` (0/12), GPU1 dùng
`IMAGE_FACTORY_GPU1`/`IMAGE_FACTORY_GPU1_VRAM_GB` (1/9). VAE tiling bật khi giới hạn dưới 11 GB;
`IMAGE_SDXL_COMPILE=1` bật compile tùy chọn. Benchmark `image-bench` lưu ảnh theo service và chế độ
trong `$DEPLOY_DIR/shared/bench/image/<content_id>/`.

## Giao thức file (trong `/packages/<content_id>/`)

| File | Ai ghi | Nội dung |
|---|---|---|
| `image.request` | Ops | `version: 1`, `script_hash`, `images: [{scene_id, prompt, seed}]` (tối đa 24), `budget_seconds` tùy chọn (1–3600 giây; thiếu thì không giới hạn) |
| `assets/ai-<scene_id>.png` | worker | 1080×1920, ghi tên tạm rồi `os.replace`; tên suy từ `scene_id` |
| `images.json` | worker hoặc Ops khi timeout | bộ tạo hình, model, giấy phép, từng hình `{scene_id, file, seed, prompt, seconds}` và `fallbacks: [{scene_id, reason}]` |
| `images.done` / `images.failed` | worker | ghi cuối; `failed.reason`: `bad_request`, `model_unavailable`, `worker_error` |

Hằng số và bộ đọc nằm trong `services/video-factory/protocol.py` (dùng chung với Ops và Video Factory). Yêu cầu
"đang chờ" theo cùng quy tắc mtime với `voice.request`/`render.request`. Worker chạy song song với lượt giọng trên
cùng gói nên dùng marker riêng `.image.inprogress`. Hai worker claim nguyên tử; marker cùng owner
được nhận lại khi khởi động, marker owner khác chỉ nhận lại sau `IMAGE_CLAIM_STALE_SECONDS` (mặc định 900 giây,
phải là số dương). GPU1 đặt `IMAGE_DEFER_ON_RESOURCE_ERROR=1`: khi thiếu model hoặc hết bộ nhớ,
worker nhả gói và tạm bỏ qua trong thời gian này để GPU0 xử lý. GPU0 thử lại lỗi tạo hình một lần, rồi cho cảnh đó dùng preset.
Hết ngân sách đánh dấu các cảnh còn lại `budget`; lỗi sau một lần thử lại ghi `generation_failed`.
Ops ghi `image_timeout` cho mọi cảnh nếu yêu cầu chờ quá ngân sách cộng 300 giây. `report.json`
ghi `ai_images` và `ai_image_fallbacks`; hình thiếu mà không có lý do được đánh dấu `missing`.
LoRA phong cách ghi SHA-256 và giấy phép chưa xác định trong `images.json`.
Dừng cả hai profile `image` và `image-gpu1` trước khi chạy benchmark.

## An toàn nội dung

- Mọi prompt được ghép sau tiền tố phong cách hoạt hình phẳng (màu Channel Bible, không chữ); negative prompt chặn
  ảnh chụp, mặt người như thật, chữ, logo khi chế độ hỗ trợ; Lightning không truyền negative prompt.
- Từ chỉ ảnh thật (`photo`, `photorealistic`, `realistic`, `ảnh chụp`, `người thật`, …) ở dạng khẳng định bị từ chối riêng cảnh đó (`prompt_rejected`); các cảnh khác vẫn được tạo. Chỉ cho phép phủ định đứng ngay trước từ cấm hoặc cách bởi các từ đệm cố định `giống`, `mặt`, `như`, `phải`, `like`, `a`, `an`, `any`, `looking` (ví dụ `không giống mặt người thật`, `no photo`); cũng hỗ trợ `non-photorealistic`. Các từ khác và dấu câu ngăn phủ định lan sang từ cấm. Writer được dặn tránh các từ này cả ở dạng phủ định; Brand Guard vẫn chấm an toàn người thật của kịch bản.

## Chạy và test

```sh
python3 services/image-factory/worker.py --packages /packages --once --generator fake
python3 -m unittest discover -s services/image-factory -p 'test_*.py'
```
