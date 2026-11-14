---
phase: 3
title: "Ops: bước dựng chạy giọng → motion → dựng"
status: pending
owner: vuongnguyen-se
---

# Phase 03 — Ops

File: `services/ops/dispatcher.py` (`VideoFactoryRenderStep`), `services/ops/runner.py` (nối client `motion`),
`services/ops/content/motion.py`, test Ops.

## Việc

Giữ nguyên state machine của Dispatcher (`rendering` → `rendered`); bước dựng tự đi qua ba lượt bên trong:

1. `start`: ghi `voice.request` ghim `script_hash`; trả token như hiện tại.
2. `status`: `voice.done` mới hơn yêu cầu → chạy `run_motion` với `scene_durations` từ `voice.json`, ghi
   `composition.html` + `render.request`; `voice.failed`/`render.failed` → `failed` kèm lý do; còn lại `pending`.
3. LLM `motion` lỗi sau 2 lần sửa, hoặc hết quota/không có key → composition toàn preset
   (`presets.build_preset_composition`) với cùng thời lượng; `preset_scenes` ghi đủ (D4).
4. `reset`: xóa thêm `voice.request`, `voice.done`, `voice.failed`, `voice.json`, `voice/`.
5. Runner tạo client vai trò `motion` (`role_client_from_env`, `MODEL_MOTION`) và truyền vào bước dựng.

## Kiểm tra

- Test với LLM giả + file worker giả: luồng đủ ba lượt tới `done`; motion lỗi → preset; digest đổi giữa chừng → bỏ
  kết quả cũ; khởi động lại Ops giữa các lượt không ghi trùng yêu cầu.
- `python3 -m unittest discover -s services/ops -p 'test_*.py'` đạt.
