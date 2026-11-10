---
phase: 3
title: "Video Factory v1 (T010) chạy trong container trên server"
status: pending
owner: vuongnguyen-se
---

# Phase 03 — Dựng video trên server (⑤–⑧)

Chờ phase 00 (cả 4 cổng) và phase 01. Thay ghi chú của T010 "chạy thủ công trên máy người vận hành"
bằng quyết định mới: dựng trên server. Chi tiết dây chuyền dựng (HyperFrames, LLM vai trò `motion`, kiểm tra
tĩnh, preset dự phòng) nằm ở plan `261110-2211` phase 03; phase này lo phần hạ tầng và giao tiếp với Ops.

## Thiết kế

- Thư mục `services/video-factory/`; cập nhật `docs/video-factory-spec.md` (Remotion → HyperFrames,
  loại cảnh kể chuyện, đầu ra vào `/packages/<id>/`).
- Container `video-factory` riêng trong `infra/docker-compose.yml`: `mem_limit` theo số đo G1,
  `network_mode: none`, mount `content-data` tại `/packages`, không Docker socket, không mở cổng, không key.
- Vì container không có mạng, **bước gọi LLM `motion` chạy trong Ops** (có key, có mạng), ghi
  `/packages/<id>/composition.html`; container video-factory chỉ kiểm tra tĩnh và dựng.
- Giao tiếp với Ops bằng file: Ops ghi `render.request`; video-factory lấy từng yêu cầu, ghi `video.mp4`,
  `captions.srt`, `report.json`, rồi `render.done` hoặc `render.failed` (kèm lý do, cảnh lỗi để Ops gọi LLM sửa).
  Mỗi lần một video.
- `tts(text, voice) → file` chạy trong video-factory (model cục bộ, không cần mạng); TTS giả cho test.

## Tiêu chí nghiệm thu (gồm tiêu chí T010)

- [ ] `script.yaml` mẫu → video 1080x1920 có hiệu ứng động và phụ đề, trong container trên server
- [ ] Container không có mạng; mọi asset, font, thư viện lấy từ image hoặc `/packages/<id>/`
- [ ] Khởi động lại container giữa lúc dựng → yêu cầu được dựng lại, không để file dở được coi là xong
- [ ] `render.failed` chỉ rõ cảnh lỗi để Ops gọi sửa (≤ 2 lần) hoặc dùng preset
- [ ] Test tự động trong CI dùng TTS giả và HTML mẫu, không mạng/model/key
- [ ] Không commit media sinh ra; không bí mật trong code
- [ ] Ghi chú T010 trong `tasks/` cập nhật theo quyết định dựng trên server

## Kiểm tra

Test của `services/video-factory`, kiểm Docker Compose, `python3 scripts/check_repo.py`, `git diff --check`,
`roadmap.py check`; sau deploy chạy `scripts/verify-hermes.sh` (đảm bảo Hermes không bị ảnh hưởng).
