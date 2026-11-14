---
phase: 1
title: "Trỏ mọi nơi về một file Bible"
status: done
repo: marketing-code
---

# Phase 01: Trỏ mọi nơi về `templates/channel-bible.vn.md`

## File sửa

| File | Thay đổi |
|---|---|
| `skills/truong-phong/SKILL.md` (dòng 44) | Channel Bible: `hey-iam-ryan/marketing-code` → `templates/channel-bible.vn.md` (đọc qua GitHub, chỉ đọc). Ghi tên repo đầy đủ `hey-iam-ryan/marketing-hq` cho thẻ nội dung. |
| `skills/truong-phong/mau-the-kanban.md` (dòng 33) | Mẫu thẻ ghi `marketing-code/templates/channel-bible.vn.md (phiên bản <x>)` |
| `docs/design-phong-marketing-ai.md` (D8, dòng 35) | Đường dẫn Bible mới; thêm một dòng "Thay đổi ở …" theo quy ước tài liệu |
| `services/ops/planner/settings.py` | `source_path` mặc định = `templates/channel-bible.vn.md`; thêm `load_bible_profile(path)` đọc `Phiên bản` trong bảng đầu file, mã khung ở mục 6, mục định kỳ ở mục 7; giữ từ khóa trong code theo mã khung |
| `services/ops/planner/plan.py` / nơi tạo settings | Dùng `load_bible_profile`; thiếu file hoặc parse lỗi thì dùng `DEFAULT_BIBLE` và ghi một cảnh báo (chỉ tên file) |
| `services/ops/README.md` | Mục Planner: nguồn Bible và hành vi khi thiếu file |

## Bước (TDD)

1. Viết test parse trên chính `templates/channel-bible.vn.md`: version `1.0`, 5 mã khung đúng mục 6, mục định kỳ thứ 6.
2. Viết test: file thiếu/hỏng → trả profile mặc định + một cảnh báo, không ném lỗi.
3. Cài `load_bible_profile`, nối vào Planner, cập nhật `source_path`.
4. Sửa skill và tài liệu.

## Kiểm tra

`uv run -q --python 3.12 --no-project --with pyyaml python -m unittest discover -s services/ops -p 'test_*.py'`; `python3 scripts/check_repo.py`; `git diff --check`.

## Lưu ý

Skill `truong-phong` mount chỉ đọc vào Hermes; thay đổi chỉ có hiệu lực sau deploy. Không sửa nội dung Bible trong phase này.
