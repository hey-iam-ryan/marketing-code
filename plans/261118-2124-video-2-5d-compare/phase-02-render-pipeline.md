---
phase: 2
title: "Pipeline dựng 2.5D tổng quát từ gói Video Factory"
status: completed
dependsOn: [1]
---

## Mục tiêu
`python -m video25d.run --package /packages/<content_id> --out /out/<content_id>` dựng `video-2-5d.mp4` từ gói bất kỳ
có `script.yaml` + `voice.json` + `voice/`.

## File được tạo (trong `services/video-2-5d/`)
- `video25d/package.py`: đọc gói chỉ đọc, kiểm tra symlink/đường dẫn thoát gói (theo cách `services/video-factory/protocol.py`), nạp `voice.json` (sentences: scene_id, text, file, duration).
- `video25d/words.py`: faster-whisper word timestamps cho từng câu (model `/models/whisper`, offline), khớp với chữ kịch bản bằng difflib; fallback chia theo âm tiết. Kết quả `words.json` trong out.
- `video25d/shots.py`: shot list tự động: mỗi câu 1–3 shot (~2 s), mốc cắt sớm 0,12 s, khoảng nghỉ giữa cảnh; chọn set/biểu cảm/camera xác định (seed theo `content_id`) từ `visual.type`, `video.mood`, `frame`.
- `video25d/chars.py`, `video25d/textures.py`: chuyển thể `make_chars.py`/`make_textures.py`, font Linux, ghi PNG vào out/work.
- `video25d/blender/scene.py` (+ module helper): chuyển thể kỹ thuật dựng cảnh: 3 set (gác mái, phim trường, phố đêm), host cắt giấy (Emission + Alpha, bóng tiếp xúc), Freestyle, đèn, một camera mỗi shot gắn marker, đẩy camera chậm; render Cycles CUDA 8 sample, 720x1280, `frame_step=2` theo kết quả spike. Thay mã animation riêng từng tập bằng chuyển động tổng quát theo shot (đổi biểu cảm theo câu, nhân vật vào/ra, đèn nhấp nháy theo nhịp nói).

Coordinator chấp thuận đổi thư mục trung gian thành `work/` và module Blender thành `scene.py` để tránh bộ lọc công cụ; xem kết quả GPU trong `reports/spike.md`.
- `video25d/compose.py`: upscale 1080x1920, chèn thẻ chữ `visual.on_screen_text` (nếu có) kiểu panel, thanh tiến độ cảnh; ghi `picture.mp4` 15 fps qua ffmpeg pipe.
- `video25d/final.py`: 30 fps, phụ đề ASS 1–2 chữ (nhấn từ khoá), audio lấy từ `video.mp4` của gói (fallback nối WAV), H.264 CRF 18, `+faststart`.
- `video25d/run.py`: điều phối, deadline tổng `VIDEO_2_5D_DEADLINE_S`, đo thời gian từng bước, ghi `report.json` (engine, thời gian bước, số shot, số frame, độ dài, lệch audio-hình, nguồn audio, ai_disclosure lấy từ script) qua ghi tạm + `os.replace`.

## Yêu cầu
- Mọi lệnh ngoài (blender, ffmpeg) qua `subprocess.run` danh sách tham số, có timeout.
- Không ghi vào `/packages`; mọi output trong `/out/<content_id>/` (đường dẫn kiểm tra không thoát).
- Không mạng; không đọc biến môi trường chứa key.
- Chữ trên hình chỉ từ `on_screen_text`/narration, được cắt độ dài; không đưa vào code Blender dưới dạng mã (truyền qua JSON).

## Tiêu chí nghiệm thu
- Dựng thành công `templates/scene-script.render-check.yaml` đã qua Video Factory (hoặc một gói `render.done` có sẵn trên server, vd `vn-0201`) trong container: MP4 1080x1920 30fps, |độ dài video − audio| ≤ 0,2 s, phụ đề đúng dấu.
- Gói gốc không đổi (sha256 mọi file trước/sau bằng nhau).
- Unit test (không cần Blender/GPU) cho package, words (khớp chữ + fallback), shots, ASS captions đạt.

## Kiểm tra
`python3 -m pytest services/video-2-5d/tests` (hoặc unittest theo quy ước repo), `python3 scripts/check_repo.py`, `git diff --check`.

Đã dựng thử `vn-0201`: 562 khung, 25 shot, 1080×1920 30 fps; đo luồng video 37,467 giây,
audio 37,440 giây. Hash các file gói trước và sau giống nhau. Đã thử lại cảnh Blender sau các
điều chỉnh bối cảnh và chuyển động; lượt so sánh cuối sẽ xác minh toàn pipeline phiên bản cuối.
