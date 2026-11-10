---
phase: 3
title: "Video Factory: motion graphics do LLM thiết kế, dựng bằng HyperFrames"
status: pending
owner: vuongnguyen-se
---

# Phase 03 — Dựng video có hiệu ứng động

Phần mở rộng của plan E2E phase 03 (T010, dựng trên server). Chờ video thử ở plan E2E phase 00 (G1) đạt.
Căn cứ: `plans/reports/research-261110-2221-server-video-pipeline-options.md` và quyết định của Ryan
(2026-11-10): **nhiều hiệu ứng động**, **LLM tự thiết kế hiệu ứng mỗi video**.

## Quyết định công cụ

| Thành phần | Chọn | Lý do |
|---|---|---|
| Bộ dựng | **HyperFrames** (HTML → MP4, Apache 2.0) | HTML là thứ LLM viết tốt nhất; không phí giấy phép; Remotion cần React/TSX mỗi video và có phí với nhóm ≥ 4 người |
| Giọng | VieNeu-TTS v3 Turbo **bản Apache 2.0** (CPU) | Kết quả T008 quyết định cuối |
| Phụ đề | Từ văn bản kịch bản + thời lượng từng câu TTS | Không cần nhận dạng giọng nói |
| Ghép âm thanh, kiểm định dạng | ffmpeg | Có sẵn trong HyperFrames |

## Dây chuyền dựng

```text
script.yaml ─> TTS theo câu ─> thời lượng từng cảnh (dữ liệu)
           ─> LLM vai trò `motion`: viết 1 composition HTML cho cả video từ "bộ đồ nghề thiết kế"
           ─> kiểm tra tĩnh ─> dựng thử 3 khung ─(lỗi)─> LLM sửa cảnh lỗi (≤ 2 lần) ─(vẫn lỗi)─> preset dự phòng
           ─> HyperFrames dựng trong container không mạng ─> video.mp4 + captions.srt + report.json
```

## Việc cần làm

1. **Bộ đồ nghề thiết kế** (`services/video-factory/kit/`): khung HTML gốc 1080x1920, biến CSS nhận diện
   (màu, font đủ dấu tiếng Việt đặt sẵn trong container), thư viện animation đặt sẵn (không CDN),
   5–8 cảnh mẫu (ảnh tin tức zoom + chữ bay, clip ≤ 5 giây trong khung, bản đồ, timeline, sticker pop, chuyển cảnh).
2. **Prompt `motion`:** đầu vào là kịch bản, thời lượng từng cảnh, danh sách asset local, bộ đồ nghề. Đầu ra là
   một file HTML. **Một request cho cả video**; sửa lỗi chỉ gửi đoạn của cảnh lỗi kèm thông báo lỗi.
   Thêm vai trò `motion` vào `infra/models.example.yaml` (model mạnh về code, free trước).
3. **Kiểm tra tĩnh:** chặn `http(s)://`, `fetch`, `XMLHttpRequest`, `WebSocket`, `iframe`, `url()` trỏ ra ngoài,
   font/thư viện ngoài bộ đồ nghề; thời lượng composition khớp tổng thời lượng TTS.
4. **Cách ly:** container `video-factory` chạy `network_mode: none`, chỉ đọc `/packages/<id>/`, ghi vào thư mục
   output, có giới hạn thời gian, CPU và `mem_limit` theo số đo G1; không có key, không Docker socket.
5. **Preset dự phòng:** 2–3 cảnh đơn giản (thẻ chữ, ảnh zoom, clip trong khung) dựng bằng template cố định.
6. `report.json` thêm: số lần sửa, cảnh dùng preset, request/token của vai trò `motion`, thời lượng và tỷ lệ
   nội dung bên thứ ba, tài nguyên theo loại giấy phép, cảnh `fair-use-claim`.

## Tiêu chí nghiệm thu

- [ ] Kịch bản mẫu kể chuyện (phase 01) ra video 1080x1920 có hiệu ứng động và phụ đề, dựng trên server
- [ ] Test: HTML có `fetch`/URL ngoài/font ngoài bị chặn trước khi dựng
- [ ] Test: HTML lỗi 3 lần → cảnh đó dùng preset, video vẫn xong, `report.json` ghi rõ
- [ ] Test: container dựng không truy cập được mạng (kiểm bằng một trang gọi mạng → thất bại)
- [ ] Hình và tiếng khớp: lệch giữa cảnh và câu TTS ≤ 0,2 giây
- [ ] Clip > 5 giây hoặc vượt ngưỡng bên thứ ba → dừng trước khi dựng (`scene_script.py`)
- [ ] Test tự động trong CI dùng LLM giả (trả HTML mẫu) và TTS giả; không tài nguyên có bản quyền trong repo
- [ ] Không commit media sinh ra; không bí mật trong code

## Kiểm tra

Test của `services/video-factory`, kiểm Docker Compose, `python3 scripts/check_repo.py`, `git diff --check`;
sau deploy `scripts/verify-hermes.sh`.
