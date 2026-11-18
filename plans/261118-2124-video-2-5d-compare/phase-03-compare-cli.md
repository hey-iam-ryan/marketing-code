---
phase: 3
title: "Lệnh so sánh hai pipeline"
status: completed
dependsOn: [2]
---

## Mục tiêu
`scripts/compare_video_pipelines.py <content_id>` chạy trên host server.

## File
- `scripts/compare_video_pipelines.py` (+ test `scripts/test_compare_video_pipelines.py`)

## Hành vi
1. Tìm gói trong volume `marketing_content-data` (qua `docker volume inspect`), yêu cầu có `render.done` và `video.mp4`.
2. `docker compose --profile video-2-5d run --rm video-2-5d python -m video25d.run --package /packages/<id> --out /out/<id>`; trong lúc chạy lấy mẫu `nvidia-smi --id=<GPU>` mỗi giây (VRAM đỉnh) và `docker stats` (RAM đỉnh).
3. Copy `video.mp4` của Video Factory sang `out/<id>/video-factory.mp4` (đọc, không sửa gói).
4. `ffmpeg` ghép `side-by-side.mp4` (hstack, scale mỗi bên 540x960, nhãn "Video Factory" / "2.5D", audio của Video Factory).
5. Ghi `compare.json` + `compare.md`: thời gian dựng (2.5D đo trực tiếp; Video Factory lấy từ `report.json`/`timing.json` nếu có, ghi "không có" nếu thiếu), VRAM/RAM đỉnh, dung lượng, độ dài, độ phân giải/fps (ffprobe), engine Blender. Không chấm điểm tự động.
- Từ chối `content_id` không khớp `^[a-z0-9][a-z0-9-]{0,63}$`; không chạy Ops, không gửi Telegram.

## Tiêu chí nghiệm thu
- Chạy thật trên một gói có sẵn ra đủ 5 file trong `/home/haukun/marketing-deploy/shared/compare/<id>/`.
- Unit test cho kiểm tra content_id, dựng lệnh ffmpeg/docker, đọc report thiếu trường.

## Kiểm tra
`python3 -m unittest discover -s scripts -p 'test_*.py'`, `python3 scripts/check_repo.py`.

## Kết quả
Chạy thật `vn-0201` ngày 2026-11-18: đủ `video-2-5d.mp4`, `video-factory.mp4`,
`side-by-side.mp4`, `compare.json`, `compare.md`; 2.5D 1080×1920 30 fps, dài 37,44 s,
lệch audio 0,0067 s; gói không đổi hash. Chi tiết:
[`reports/compare-vn-0201.md`](reports/compare-vn-0201.md).
