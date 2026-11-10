---
phase: 1
title: "Schema kịch bản và Brand Guard cho thể loại kể chuyện"
status: pending
owner: vuongnguyen-se
---

# Phase 01 — Schema và Brand Guard

File: `scripts/scene_script.py`, `scripts/test_scene_script.py`, `scripts/brand_guard.py`,
`scripts/test_brand_guard.py`, `docs/scene-script.md`, `templates/scene-script.example.yaml`.

## Thay đổi

1. **Khung:** thêm vào `FRAMES` các khung của Channel Bible (phase 00), giữ khung cũ để không phá kịch bản cũ.
2. **Loại hình ảnh:** thêm `news_image`, `news_clip`, `map_code`, `timeline_code`. `news_*` bắt buộc `asset`.
3. **Giấy phép có danh mục:** `asset.license` ∈ `public-domain | cc-by | cc-by-sa | licensed | press-kit |
   fair-use-claim`; `asset.source` là URL gốc. `fair-use-claim` sinh cảnh báo `BG-FAIR-USE` để hiện ở bước duyệt kịch bản.
4. **Quy tắc thay `BG-STOCK`:** `BG-THIRD-PARTY` — tổng `stock + news_image + news_clip` ≤ ngưỡng phase 00;
   `BG-CLIP-LEN` — mỗi `news_clip` ≤ 5 giây; `BG-NARRATED` — cảnh bên thứ ba phải có `narration`.
   Ngưỡng là hằng số một chỗ, ghi nguồn quyết định.
5. **Sự thật:** `BG-FACT-2SRC` — với khung kể chuyện, `video.facts` (danh sách `{text, sources[]}`) bắt buộc,
   mỗi tình tiết ≥ 2 nguồn khác tên miền.
6. **Brand Guard (model):** thêm tiêu chí `bien-doi` (lời kể/góc nhìn riêng chiếm chính, không chỉ đọc lại tin)
   và `an-toan-nguoi-that` (không bôi nhọ, không nêu tên người thường, không khai thác nạn nhân).
7. Cập nhật ví dụ `templates/scene-script.example.yaml` thành một chuyện kể mẫu.

## Tiêu chí nghiệm thu

- [ ] Mỗi quy tắc mới có test đạt và test trượt
- [ ] Kịch bản cũ (khung số liệu) vẫn qua `check` nếu hợp lệ trước đó, trừ quy tắc stock đã thay
- [ ] Phản hồi Brand Guard thiếu tiêu chí mới → lỗi định dạng (thoát 2)
- [ ] `docs/scene-script.md` cập nhật bảng quy tắc
- [ ] `python3 -m unittest discover -s scripts -p 'test_*.py'`, `check_repo.py`, `git diff --check` đạt
