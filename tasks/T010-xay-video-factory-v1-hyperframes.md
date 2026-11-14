---
id: T010
title: "Xây Video Factory v1 (HyperFrames, dựng trên server)"
stream: S2
issue: 18
status: cho-duyet
wait: [T009, T008, T028, T029, T031, T037]
---
## Mục tiêu và đầu ra
Dựng Shorts kể chuyện có hiệu ứng động từ kịch bản theo cảnh, trên server: TTS theo câu, LLM vai trò `motion` viết composition HTML từ bộ đồ nghề thiết kế, kiểm tra tĩnh, sửa ≤ 2 lần, preset dự phòng, HyperFrames dựng trong container `video-factory` không mạng. Đầu ra vào `/packages/<id>/`.

## Tiêu chí nghiệm thu
- [x] Một kịch bản mẫu kể chuyện ra video 1080x1920 hoàn chỉnh có hiệu ứng động và phụ đề, dựng trên server
- [x] HTML gọi mạng/font/thư viện ngoài bị chặn trước khi dựng; container không truy cập được mạng
- [x] HTML lỗi sau 2 lần sửa → cảnh dùng preset, video vẫn xong, `report.json` ghi rõ
- [x] Hình và tiếng lệch ≤ 0,2 giây; clip ≤ 5 giây và nội dung bên thứ ba ≤ ngưỡng
- [x] Không commit media sinh ra; test tự động dùng TTS và LLM giả
- [x] Không có bí mật trong code

## Ghi chú
Quyết định 2026-11-10: dựng trên server (không chạy trên máy người vận hành), HyperFrames thay Remotion, LLM thiết kế hiệu ứng mỗi video.

Phần 1 (PR này, `Refs: #18`, không đóng Issue): lõi `services/video-factory/` (kit + 6 cảnh mẫu, kiểm tra
tĩnh, timeline/phụ đề SRT, TTS giả + adapter stub VieNeu, renderer HyperFrames, worker giao thức file,
preset dự phòng, Dockerfile/README) và vai trò `motion` phía Ops (`services/ops/content/motion.py`).
Đã nối service vào `infra/docker-compose.yml` sau profile `video` (#115, #117, #119), chưa vào deploy.
Chưa gồm: VieNeu-TTS thật (T008), đo HyperFrames/RAM trên server (T028). Trạng thái giữ `inbox` vì tiêu chí nghiệm thu
trên server chưa chạy.

Bằng chứng nghiệm thu (14/11, trên server sau T028):
- Tiêu chí 1: gói `t028-0002` (10 cảnh, 53,87 s), LLM `motion` viết composition (1 request, 0 lần sửa), HyperFrames
  dựng trong container `--network none` ra MP4 1080x1920 h264+aac có hiệu ứng CSS, kèm `captions.srt` 16 câu
  (`report.json`: `status: done`, `static_check.passed`, `gate.passed`). Giám đốc đánh giá video đạt.
- Tiêu chí 2: `static_check.py` chặn API mạng, URL/script/stylesheet ngoài, `url()` và `image-set` ngoài
  (`tests/test_static_check.py`); container dựng chạy `--network none` (`tests/test_network_isolation.py`).
- Tiêu chí 3: `compose_with_repairs` sửa ≤ 2 lần rồi thay cảnh lỗi bằng preset, `report.json` ghi `repairs` và
  `preset_scenes` (`tests/test_worker.py::test_preset_and_repair_counts_are_reported`,
  `services/ops/content/test_motion.py::test_three_failures_fall_back_to_preset_and_video_completes`).
  Chưa ép lỗi thật trên server.
- Tiêu chí 4: composition dựng theo thời lượng đo từ WAV; worker dừng trước khi dựng nếu lệch tiếng > 0,2 s,
  clip > 5 s hoặc nội dung bên thứ ba vượt ngưỡng (`test_composition_out_of_sync_with_voice_stops_before_render`,
  `test_pre_render_gate_stops_clip_over_five_seconds`, `test_pre_render_gate_stops_third_party_over_threshold`).
  `durations.max_drift_s` trong `report.json` (1,96 s ở `t028-0002`) là chênh giữa `duration_s` ước lượng trong
  kịch bản và giọng thật, không phải lệch hình/tiếng.
- Video chưa có hình ảnh tin tức có giấy phép; kit hiện chỉ có thẻ chữ nên composition LLM gần giống preset.

Nguồn: `plans/261110-2211-storytelling-channel-direction/phase-03-video-factory-news-visuals.md`, `plans/261110-2204-end-to-end-content-video-pipeline/phase-03-video-factory-server.md`.
