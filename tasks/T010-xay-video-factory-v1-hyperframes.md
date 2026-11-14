---
id: T010
title: "Xây Video Factory v1 (HyperFrames, dựng trên server)"
stream: S2
issue: 18
status: inbox
wait: [T009, T008, T028, T029, T031, T037]
---
## Mục tiêu và đầu ra
Dựng Shorts kể chuyện có hiệu ứng động từ kịch bản theo cảnh, trên server: TTS theo câu, LLM vai trò `motion` viết composition HTML từ bộ đồ nghề thiết kế, kiểm tra tĩnh, sửa ≤ 2 lần, preset dự phòng, HyperFrames dựng trong container `video-factory` không mạng. Đầu ra vào `/packages/<id>/`.

## Tiêu chí nghiệm thu
- [ ] Một kịch bản mẫu kể chuyện ra video 1080x1920 hoàn chỉnh có hiệu ứng động và phụ đề, dựng trên server
- [ ] HTML gọi mạng/font/thư viện ngoài bị chặn trước khi dựng; container không truy cập được mạng
- [ ] HTML lỗi sau 2 lần sửa → cảnh dùng preset, video vẫn xong, `report.json` ghi rõ
- [ ] Hình và tiếng lệch ≤ 0,2 giây; clip ≤ 5 giây và nội dung bên thứ ba ≤ ngưỡng
- [ ] Không commit media sinh ra; test tự động dùng TTS và LLM giả
- [ ] Không có bí mật trong code

## Ghi chú
Quyết định 2026-11-10: dựng trên server (không chạy trên máy người vận hành), HyperFrames thay Remotion, LLM thiết kế hiệu ứng mỗi video.

Phần 1 (PR này, `Refs: #18`, không đóng Issue): lõi `services/video-factory/` (kit + 6 cảnh mẫu, kiểm tra
tĩnh, timeline/phụ đề SRT, TTS giả + adapter stub VieNeu, renderer HyperFrames, worker giao thức file,
preset dự phòng, Dockerfile/README) và vai trò `motion` phía Ops (`services/ops/content/motion.py`).
Đã nối service vào `infra/docker-compose.yml` sau profile `video` (#115, #117, #119), chưa vào deploy.
Chưa gồm: VieNeu-TTS thật (T008), đo HyperFrames/RAM trên server (T028). Trạng thái giữ `inbox` vì tiêu chí nghiệm thu
trên server chưa chạy.

Nguồn: `plans/261110-2211-storytelling-channel-direction/phase-03-video-factory-news-visuals.md`, `plans/261110-2204-end-to-end-content-video-pipeline/phase-03-video-factory-server.md`.
