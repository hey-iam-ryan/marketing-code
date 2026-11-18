---
title: "Pipeline video 2.5D (Blender) để so sánh với Video Factory"
description: "Service Docker riêng dựng video 2.5D nhân vật cắt giấy từ cùng gói kịch bản + giọng VieNeu, kèm công cụ so sánh hai pipeline"
status: in-progress
priority: P2
effort: 3d
issue:
branch: feat/video-2-5d-compare
tags: [video, blender, docker, gpu, comparison]
blockedBy: []
blocks: []
created: 2026-11-18
---

# Pipeline video 2.5D để so sánh

## Contract (đã chốt với người dùng 2026-11-18)

- **Outcome:** service mới `services/video-2-5d` (container riêng) nhận **cùng gói** Video Factory đã dựng
  (`script.yaml`, `voice/sentence-NN.wav`, `voice.json`, `video.mp4`) và dựng MP4 1080x1920 30fps kiểu 2.5D
  (nhân vật 2D cắt giấy trong set 3D Blender, Freestyle, phụ đề 1–2 chữ). Lệnh so sánh chạy pipeline 2.5D cho
  một gói rồi xuất hai video, bản ghép cạnh nhau và báo cáo (thời gian dựng, VRAM/RAM đỉnh, dung lượng file).
- **Constraints:** giọng VieNeu dùng lại từ gói (không gọi API trả phí); container `network_mode: none`,
  `read_only`, profile compose riêng `video-2-5d` (mặc định không bật), chạy GPU1; model Whisper mount chỉ
  đọc từ `shared/models/whisper`; không font/đường dẫn Windows; gói nội dung mount **chỉ đọc**, kết quả ghi vào
  thư mục riêng ngoài gói; không commit media hay model.
- **Non-goals:** gắn vào Ops/render.request, luồng duyệt/đăng; ElevenLabs/Fish Audio; tái tạo đúng Tập 1/Tập 2;
  chấm chất lượng tự động (Giám đốc tự xem).
- **Mức:** Rủi ro (service mới, infra/compose, GPU).

## Nguồn tham chiếu

Bộ script gốc (bên thứ ba, không kèm giấy phép) lưu chỉ đọc **ngoài repo** tại
`/home/haukun/marketing-deploy/shared/ref/2.5D_scripts/`. Script viết cứng theo từng tập (shot list theo chỉ số
chữ, bảng hướng dẫn riêng Tập 2), phụ thuộc thư mục `growkaz-stickman-studio` không có trong gói và font
`C:/Windows/Fonts`. Chỉ chuyển thể kỹ thuật dựng (set, nhân vật PIL, vật liệu emission + alpha, bóng tiếp xúc,
Freestyle, camera theo marker, render on twos, ASS 1–2 chữ) thành code tổng quát; ghi nguồn trong README
service. Không copy nguyên file vào repo.

## Kiến trúc

```
gói Video Factory (ro)            container video-2-5d (network none, GPU1)              thư mục compare (rw)
script.yaml, voice.json,  ──>  words.py (faster-whisper, khớp chữ kịch bản)  ──> 
voice/*.wav, video.mp4         shots.py (shot list theo câu, ~2 s, cắt sớm 0,12 s)
                               chars.py / textures.py (PIL, font Linux)
                               blender/build.py (set + host + camera theo marker)
                               blender render EEVEE 720p on twos
                               compose.py (upscale + thẻ chữ on_screen_text)
                               final.py (30 fps, ASS, audio lấy từ video.mp4)   ──> video-2-5d.mp4, report.json
host: scripts/compare_video_pipelines.py ─ docker compose run + lấy mẫu nvidia-smi ─> side-by-side.mp4, compare.json, compare.md
```

Audio: lấy track âm thanh từ `video.mp4` của Video Factory (đã trộn nhạc, chuẩn hoá loudness) để hai video
chỉ khác phần hình; thiếu `video.mp4` thì nối `voice/*.wav` theo `voice.json`.

## Phases

| Phase | Nội dung | Phụ thuộc | Trạng thái |
|---|---|---|---|
| [01](phase-01-docker-image-gpu-spike.md) | Image Docker (Blender LTS, faster-whisper, ffmpeg, font VN), compose profile GPU1, spike EEVEE headless | — | completed |
| [02](phase-02-render-pipeline.md) | Pipeline tổng quát: chữ, shot list, nhân vật, set, render, compose, final | 01 | completed |
| [03](phase-03-compare-cli.md) | Lệnh so sánh trên host + báo cáo | 02 | completed |
| [04](phase-04-tests-docs-task.md) | Test, README, AGENTS.md, task T080 + roadmap | 02, 03 | completed |

## Acceptance criteria (toàn plan)

1. `docker compose --profile video-2-5d build video-2-5d` thành công; image không chứa model hay key.
2. Trên server, với một gói Video Factory đã `render.done`, lệnh so sánh tạo `video-2-5d.mp4` 1080x1920 30fps,
   độ dài lệch audio ≤ 0,2 s, có phụ đề chữ tiếng Việt đúng dấu, và `side-by-side.mp4`, `compare.json`, `compare.md`.
3. Container chạy `network_mode: none`, rootfs read-only, gói mount `:ro`; gói gốc không đổi (so hash trước/sau).
4. Không có service nào khác bị đổi hành vi; `COMPOSE_PROFILES` mặc định không gồm `video-2-5d`.
5. `python3 scripts/check_repo.py`, `git diff --check`, unit test service, `docker compose config -q`,
   actionlint (nếu sửa workflow), `roadmap.py check` đều đạt.

## Rủi ro và red-team

| Rủi ro | Xử lý |
|---|---|
| EEVEE cần GPU context; headless trong Docker có thể không có EGL | Phase 01 là spike: `NVIDIA_DRIVER_CAPABILITIES=all`, kiểm tra render 1 frame; nếu không được thì chuyển Cycles CUDA (ghi rõ trong report) |
| GPU1 còn ~6 GB vì `image-factory-gpu1` đang giữ model | Render 720p, 8 sample; chạy theo lượt; không dừng service khác; report ghi VRAM đỉnh |
| Whisper nghe sai chữ tiếng Việt | Khớp chuỗi từ Whisper với chữ trong `narration` (difflib); phụ đề dùng chữ kịch bản, chỉ lấy mốc thời gian từ Whisper; fallback chia đều thời lượng câu theo số âm tiết |
| Bản quyền bộ script bên thứ ba | Không commit nguyên file; chuyển thể + ghi nguồn; người dùng xác nhận trước khi dùng cho nội dung đăng |
| PR chạm `services/`, `infra/` kích hoạt Deploy | Profile mặc định tắt nên `compose up --build` không build service mới; theo dõi run Deploy sau merge |
| Thời gian dựng dài | Giới hạn `VIDEO_2_5D_DEADLINE_S` (mặc định 3600); report ghi thời gian từng bước |
| Ops đọc nhầm file lạ trong gói | Không ghi gì vào gói; output ở `shared/compare/<content_id>/` |

## Quyết định 2026-11-18: chỉ so sánh nội bộ, không đăng

Video 2.5D chỉ dùng để so sánh nội bộ, không đăng, do bộ script gốc không có giấy phép.
Service không nối vào Ops/`render.request`, luồng duyệt hay Publisher; kết quả và báo cáo
mang cờ `internal_comparison_only: true`. Không còn câu hỏi mở về phạm vi sử dụng.
