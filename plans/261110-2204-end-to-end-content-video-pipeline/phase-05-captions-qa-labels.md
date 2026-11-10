---
phase: 5
title: "Caption từng nền tảng, QA tự động, nhãn AI"
status: pending
owner: tranhau2005
---

# Phase 05 — Hoàn thiện gói (⑧–⑨)

Chờ phase 01 và 03.

## Việc cần làm

1. **Caption:** vai trò `cheap` sinh `captions/youtube.txt` (tiêu đề + mô tả + hashtag),
   `captions/telegram.txt`, `captions/x.txt` (≤ 280 ký tự) từ `script.yaml`. Kênh EN về sau thêm câu
   "Narrated with AI voice..." (thiết kế 6.3); v1 chỉ VN.
2. **QA tự động (code, không LLM):** thời lượng Shorts ≤ 60 giây, tỷ lệ 9:16, có âm thanh, phụ đề khớp
   thời lượng, nội dung bên thứ ba ≤ ngưỡng và clip ≤ 5 giây (plan `261110-2211` phase 00–01), mọi tài nguyên có nguồn và giấy phép trong `report.json`, độ dài caption hợp lệ.
   Trượt → `state` không lên `packaged`, báo lý do.
3. **Nhãn AI:** `ai_disclosure` từ kịch bản đi vào manifest; client YouTube đặt `containsSyntheticMedia`
   khi có giọng/hình tổng hợp. `services/ops/youtube_channel.py` hiện **chưa** đặt trường này (đã kiểm
   2026-11-10), cần thêm.
4. Ghi `files` và `package_hash` vào manifest (`package.py` phase 01), `state: packaged`.

Brand Guard xem khung hình (vision) không thuộc v1; ghi lại cho v2.

## Tiêu chí nghiệm thu

- [ ] Test QA: mỗi luật có ca đạt và ca trượt
- [ ] Test: video có giọng tổng hợp → payload YouTube có `containsSyntheticMedia: true`
- [ ] Test caption với client LLM giả; caption X > 280 ký tự bị cắt hoặc sinh lại
- [ ] Không bí mật trong code

## Kiểm tra

Test của `services/ops`, `python3 scripts/check_repo.py`, `git diff --check`.
