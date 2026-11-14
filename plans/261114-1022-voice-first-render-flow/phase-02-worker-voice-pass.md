---
phase: 2
title: "Worker: lượt giọng và lượt dựng dùng lại WAV"
status: done
owner: vuongnguyen-se
---

# Phase 02 — Worker

File: `services/video-factory/worker.py`, `timing.py`, test trong `services/video-factory/tests/`.

## Việc

1. **Lượt giọng:** vòng lặp nhận cả `voice.request` đang chờ. Chạy cổng `scene_script.py` + nhãn AI như lượt dựng,
   tạo WAV từng câu, đo bằng `wav_duration`, ghi `voice/`, `voice.json`, rồi `voice.done` sau cùng. Lỗi →
   `voice.failed`. Không gọi renderer.
2. **Lượt dựng:** có `voice.json` khớp digest `script.yaml` hiện tại (worker tự tính, cùng dạng `sha256:` với Ops),
   khớp giọng và đủ WAV → dùng lại, không gọi TTS. Có `voice.json` nhưng khác digest/giọng hoặc thiếu WAV →
   `render.failed` với `reason: voice_stale` (không tạo giọng mới để tránh composition lệch giọng). Gói **không có**
   lượt giọng (gói thử tay, test cục bộ) vẫn TTS ngay trong lượt dựng; composition lệch giọng vẫn bị static check chặn.
3. **Thời lượng:** bỏ chặn `timing_drift` theo `duration_s` kịch bản; giữ chặn hình–tiếng qua static check; thêm chặn
   tổng thời lượng theo giới hạn định dạng (`short` ≤ 60 giây, phase 01); `report.json` ghi lệch kế hoạch từng cảnh.
4. Giữ chế độ cũ cho test cục bộ (`--tts fake`) chạy được một gói từ đầu tới cuối.

## Kiểm tra

- Test: lượt giọng ghi đủ file và thời lượng đo thật; lượt dựng không gọi TTS khi đã có giọng; digest khác → từ chối;
  giọng lệch kế hoạch 3 giây vẫn dựng, report ghi lệch; composition lệch giọng 0,3 giây bị chặn.
- `python3 -m unittest discover -s services/video-factory -p 'test_*.py'` đạt.

## Rủi ro

Đổi hành vi `timing_drift` mà Ops đang đọc trong `render.failed`: cập nhật nơi đọc ở phase 03.
