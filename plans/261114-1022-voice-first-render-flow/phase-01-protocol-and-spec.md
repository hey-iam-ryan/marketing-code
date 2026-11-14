---
phase: 1
title: "Hợp đồng file lượt giọng và quy tắc thời lượng"
status: in-progress
owner: vuongnguyen-se
---

# Phase 01 — Hợp đồng file và spec

## File mới trong `/packages/<id>/` (cạnh `render.request`)

| File | Ai ghi | Nội dung |
|---|---|---|
| `voice.request` | Ops | `version`, `content_id`, `script`, `script_hash` (digest đã duyệt), `voice`, `created_at` |
| `voice/sentence-NN.wav` | Worker | WAV từng câu theo thứ tự `timing.split_sentences` |
| `voice.json` | Worker | `script_hash`, `voice`, `engine`, `scene_durations` (đo từ WAV), câu → file + thời lượng |
| `voice.done` / `voice.failed` | Worker | Ghi sau cùng; `voice.failed` có `reason`, `errors` như `render.failed` |

- Ghi nguyên tử và từ chối symlink như các file hiện có (`protocol.py`). Chỉ `voice.done` mới hơn `voice.request`
  là hoàn tất (cùng quy tắc mtime với `render.done`).
- `render.request` thêm `script_hash` (Dispatcher đã ghi) và `scene_durations` lấy từ `voice.json`.

## Quy tắc thời lượng (thay mục "Thời lượng" trong `docs/video-factory-spec.md`)

- Lỗi cứng: composition (`data-duration`, `--start`) lệch thời lượng WAV > 0,2 giây (static check hiện có).
- Lỗi cứng: tổng thời lượng giọng vượt giới hạn định dạng: `short` ≤ 60 giây (Channel Bible: "kể trong 60 giây").
  `scripts/scene_script.py` chưa có giới hạn này; thêm hằng dùng chung cho cổng kịch bản và worker.
- Chỉ ghi nhận: lệch `duration_s` kịch bản → `report.json` (`planned_s`, `duration_s`, `drift_s` từng cảnh).

## Việc

1. Thêm hằng tên file vào `services/video-factory/protocol.py`.
2. Sửa `docs/video-factory-spec.md` (giao thức file, mục thời lượng) và README `services/video-factory`.

## Kiểm tra

`check_repo.py`, `git diff --check`; test protocol cho tên file mới và từ chối symlink.
