---
phase: 2
title: "Tối ưu SDXL: VAE fp16-fix, chế độ tăng tốc, LoRA phong cách"
status: completed
---

# Phase 02 — Tối ưu SDXL

## File được sửa

- `services/image-factory/generators.py` (chỉ `SdxlGenerator` và phần dùng chung; giữ `FluxGenerator`)
- `services/image-factory/worker.py` (ghi thông tin cấu hình vào `images.json`)
- `services/image-factory/requirements-image.txt`, `services/image-factory/Dockerfile` (cổng import)
- Test mới cho phần đọc cấu hình (không cần GPU): `services/image-factory/tests/test_generators.py`

## Model và revision (đã đọc từ Hugging Face API, 2026-11-15)

| Thành phần | Repo @ revision | File | Giấy phép |
|---|---|---|---|
| VAE fp16-fix | `madebyollin/sdxl-vae-fp16-fix` @ `207b116dae70ace3637169f1ddd2434b91b3a8cd` | `config.json`, `diffusion_pytorch_model.safetensors` | MIT |
| Lightning | `ByteDance/SDXL-Lightning` @ `c9a24f48e1c025556787b0c58dd67a091ece2e44` | `sdxl_lightning_8step_lora.safetensors` | openrail++ |
| LCM | `latent-consistency/lcm-lora-sdxl` @ `a18548dd4956b174ec5b0d78d340c8dae0a129cd` | `pytorch_lora_weights.safetensors` | openrail++ |

## Yêu cầu

1. `IMAGE_SDXL_ACCEL` (mặc định `lightning`):

   | Chế độ | Scheduler | Bước | Guidance | Negative prompt |
   |---|---|---|---|---|
   | `none` | mặc định của pipeline | 28 | 6,0 | có |
   | `lightning` | `EulerDiscreteScheduler`, `timestep_spacing="trailing"` | 8 | 0 | không truyền |
   | `lcm` | `LCMScheduler` | 8 | 1,5 | có |

   Giá trị lạ → `GeneratorUnavailable` với thông báo nêu các giá trị hợp lệ.
2. VAE fp16-fix nạp bằng `AutoencoderKL.from_pretrained(..., revision, torch_dtype=float16, local_files_only=True)`
   rồi truyền `vae=` vào pipeline. Thiếu trong cache → `GeneratorUnavailable` chỉ rõ cần tải repo nào.
3. LoRA tăng tốc: lấy đường dẫn file bằng `huggingface_hub.hf_hub_download(repo, filename, revision=...,
   local_files_only=True)`, `load_lora_weights(path)`, `fuse_lora()`, rồi `unload_lora_weights()` để giữ trọng số
   đã gộp.
4. LoRA phong cách tùy chọn: `IMAGE_STYLE_LORA` là **tên file** `.safetensors` trong `/models/loras/` (từ chối
   tên có `/`, `..`, ký tự ngoài `[A-Za-z0-9._-]`, hoặc file không tồn tại), `IMAGE_STYLE_LORA_SCALE` mặc định
   0,8 (0 < scale ≤ 2). Nạp sau khi gộp LoRA tăng tốc, đặt adapter `style` với scale đó. Thêm `peft` ghim phiên bản
   tương thích `diffusers==0.43.0` vào `requirements-image.txt` nếu cần cho adapter.
5. Bộ nhớ và tốc độ: `unet` chuyển `channels_last`; bật `enable_vae_tiling()` khi giới hạn VRAM < 11 GB;
   `IMAGE_SDXL_COMPILE=1` (mặc định tắt) thì `torch.compile(unet)` với `TORCHINDUCTOR_CACHE_DIR` trong `/tmp`
   (filesystem container chỉ đọc).
6. Generator có thuộc tính `settings` (dict): `accel`, `steps`, `guidance`, `vae`, `loras`
   (`[{name, revision|file, license, scale}]`), `vae_tiling`, `compile`. Worker ghi `settings` vào `images.json`.
   Trường `license` trong `images.json` vẫn là giấy phép model chính.
7. Cổng import trong Dockerfile thêm `AutoencoderKL`, `EulerDiscreteScheduler`, `LCMScheduler` (và `peft` nếu
   thêm). Không tải gì lúc build.

## Tiêu chí nghiệm thu

- Test không cần GPU: đọc cấu hình chế độ, chặn tên LoRA xấu, scale ngoài khoảng, giá trị chế độ lạ.
- Test worker: `images.json` chứa `settings` và `worker_id` khi bộ tạo hình giả có `settings`.
- `python3 -c "import ast; ast.parse(open('services/image-factory/generators.py').read())"` đạt; không import
  torch ở mức module.

## Kiểm tra

```sh
python3 -m unittest discover -s services/image-factory -p 'test_*.py'
python3 scripts/check_repo.py
```
