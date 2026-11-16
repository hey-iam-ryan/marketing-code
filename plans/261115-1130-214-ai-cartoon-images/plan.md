---
title: "Hình hoạt hình do AI tạo trên server (T045)"
description: "Container image-factory tạo hình minh họa hoạt hình cho cảnh ai_image bằng model mở trên GPU của server, không mạng, 0 USD"
status: in-progress
priority: P2
effort: "~3 ngày code + 2 lần chạy server"
branch: feat/214-image-factory
tags: [video-factory, ops, t045, gpu]
blockedBy: []
blocks: [T045]
created: 2026-11-15
---

# Hình hoạt hình do AI tạo trên server

## Thuật ngữ

- **image-factory**: container mới trên server, **không mạng, không key**, dùng một GPU. Nhận yêu cầu tạo hình
  qua file trong thư mục gói, giống `video-factory`.
- **Cảnh `ai_image`**: cảnh trong kịch bản có `visual.type: ai_image`, đã có trong schema (`docs/scene-script.md`):
  `visual.description` mô tả hình, `asset {source, license}` bắt buộc, cổng `BG-AI-FLAG` đòi
  `ai_disclosure.synthetic_images: true`.

## Bối cảnh (đã kiểm, 2026-11-15)

- Phần cứng (Server check `hardware`, #214): 2× RTX 3090 24 GB, driver 580, Docker có runtime `nvidia`;
  2× Xeon E5-2696 v4, 409 GB RAM, 145 GB đĩa trống. **GPU đang dùng chung**: GPU 0 ~10,5 GB / 7 %,
  GPU 1 ~13,6 GB / 100 % lúc đo.
- Thiết kế cũ ngày 15/11 (`docs/design-phong-marketing-ai.md`): ảnh AI chỉ cho cảnh "đinh"; ngày 16/11 đã đổi sang mọi cảnh có thể, luôn gắn nhãn AI
  (YouTube `containsSyntheticMedia`). Chữ, bản đồ, timeline, biểu đồ vẫn dựng bằng code.
- **Hậu (15/11, qua Vuong):** GPU còn dư, được dùng; **giới hạn 12 GB VRAM**. Mọi lựa chọn model và cấu hình
  phải chạy trong 12 GB (đo ở phase 01).
- Giám đốc (14/11): không có GPU phù hợp thì giữ T044 + ảnh thật, báo lại; **không** chuyển sang API trả phí.

## Chọn model (giấy phép đọc từ model card/LICENSE, 2026-11-15)

| Model | Giấy phép | Thương mại | Truy cập | Ghi chú | Quyết định |
|---|---|---|---|---|---|
| FLUX.1 [schnell] (`black-forest-labs/FLUX.1-schnell`, rev `741f7c3`) | Apache-2.0 | Có ("personal, scientific, and commercial purposes") | **Gated** (`auto`): tài khoản HF chấp nhận điều kiện là tải được | 12B, BF16, 1–4 bước. Tải bản diffusers **33,7 GB** (bỏ 2 file đơn ở gốc; cả repo 57,8 GB). Riêng transformer 23,8 GB: **không vừa 12 GB kể cả CPU offload theo thành phần**, phải nén (NF4/fp8) hoặc offload tuần tự (chậm) | **Chính nếu benchmark đạt** |
| SDXL base 1.0 (`stabilityai/stable-diffusion-xl-base-1.0`, rev `4621659`) | CreativeML Open RAIL++-M | Có (giấy phép cấp quyền royalty-free; phải chuyển tiếp hạn chế Attachment A) | Không gated | ~3B; bản fp16 **7,1 GB**, vừa 12 GB; model card ghi hạn chế về mặt người và chữ | **Dự phòng**, khả năng cao được dùng |
| SD 3.5 Large Turbo | Stability Community License | Miễn phí khi doanh thu < 1M USD/năm, trên mức đó cần Enterprise | Gated | 8B, 4 bước | Loại: điều kiện doanh thu gắn với kinh doanh sau này |
| FLUX.1 [dev] | Giấy phép phi thương mại | Không | — | — | Loại |

Hạn chế dùng chung phải giữ (Attachment A của RAIL++-M, mục out-of-scope của FLUX): không bôi nhọ/quấy rối, không thông
tin sai gây hại, không khai thác trẻ em, không lộ thông tin cá nhân. Không model nào bắt buộc gắn nhãn; nhãn AI là
quy định của kênh và nền tảng.

## Luồng (thêm một lượt vào luồng giọng trước)

```
kịch bản đã duyệt
  → Ops: voice.request  +  image.request (chỉ khi có cảnh ai_image)      ← chạy song song
  → video-factory: lượt giọng          image-factory: tạo hình → assets/ai-<scene>.png + images.json
  → Ops: chờ voice.done VÀ images.done → motion (hình AI là asset như mọi asset) → render.request
  → video-factory: lượt dựng → report.json ghi hình nào do AI tạo
```

Không có cảnh `ai_image` thì không có `image.request`, luồng giữ nguyên như hiện tại.

## Phase

| # | Phase | Người | Trạng thái |
|---|---|---|---|
| [01](phase-01-model-and-benchmark.md) | Tải model, đo thời gian 1 hình 1080×1920 trong 12 GB VRAM | Vuong + Hậu | completed (SDXL, plan `261115-1332-214-image-two-gpu`) |
| [02](phase-02-image-factory-container.md) | Container `image-factory`: giao thức file, kiểu hoạt hình, chặn hình người thật | Vuong | worker + giao thức + test xong; Dockerfile/compose/model thật làm cùng phase 01 |
| [03](phase-03-ops-image-pass.md) | Ops: ghi `image.request`, chờ hình cùng giọng, ghi nhãn AI trong `report.json` | Vuong | code + test xong, sau công tắc `IMAGE_FACTORY_ENABLED` (tắt) |
| [04](phase-04-server-run.md) | Chạy thật một video có hình AI, Giám đốc duyệt | Vuong + Giám đốc | pending (sau 05) |
| [05](phase-05-every-scene-and-enable.md) | Hình AI cho mọi cảnh có thể, ngân sách thời gian, bật trên server | Hậu | code và test trong plan #294; chờ xác minh server |

Thứ tự: 01 quyết định đi tiếp hay dừng (giới hạn 15 phút/video). 02 và 03 test được bằng model giả, không cần GPU.

## Done means

- Một kịch bản dùng hình AI cho mọi cảnh có thể (≥ 6/8 khi đủ ngân sách) đi hết luồng trên server: hình hoạt hình nằm
  trong gói, video dựng xong; cảnh vượt ngân sách hoặc lỗi rơi về preset (phase 05).
- Tổng thời gian tạo hình của một video ≤ 15 phút (số đo ghi vào #214).
- Container không mạng, model mount chỉ đọc, chỉ thấy đúng GPU được phép, VRAM đỉnh ≤ 12 GB (đo trên server).
- Prompt luôn có tiền tố phong cách hoạt hình; prompt có tên người thật hoặc từ "ảnh thật/photorealistic" bị từ chối.
- `report.json` liệt kê từng hình AI (cảnh, model, giấy phép, seed); `ai_disclosure.synthetic_images: true`.
- Test dùng model giả trong CI; không tải model, không bí mật trong code.

## Ngoài phạm vi

Video AI (`ai_video`); hình người thật; API trả phí; chữ trong hình (chữ vẫn là lớp code); fine-tune/LoRA.

## Câu hỏi mở

1. ~~Hậu: GPU, giới hạn VRAM~~ **Đã trả lời 15/11:** GPU còn dư, giới hạn 12 GB VRAM. Còn cần chốt khi tải model:
   ai tải (FLUX gated: tài khoản HF phải chấp nhận điều kiện) và GPU nào (`device_ids`).
2. ~~Giám đốc: tối đa mấy cảnh `ai_image` mỗi video~~ **Đã chốt 16/11:** mọi cảnh có thể (trừ số liệu, bản đồ, timeline),
   hoạt hình phẳng màu Channel Bible, giới hạn bằng ngân sách thời gian (phase 05).
3. ~~`asset.license` cho hình AI~~ **Đã chốt 16/11:** thêm `ai-generated` vào `scene_script.py` (phase 05).
   Đề xuất cũ: thêm `ai-generated` vào `scene_script.py`
   (ghi model + giấy phép model ở `asset.source`) thay vì dùng `licensed`.
