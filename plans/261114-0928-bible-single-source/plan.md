---
title: "Channel Bible: một nguồn duy nhất"
description: "Gộp ba bản Channel Bible về templates/channel-bible.vn.md trong marketing-code, thêm kiểm tra để không lệch lại"
status: completed
priority: P1
effort: "~0,5 ngày"
branch: fix/bible-single-source
tags: [content, bible, consistency]
blockedBy: []
blocks: []
created: 2026-11-14
---

# Channel Bible: một nguồn duy nhất

## Vấn đề (đã kiểm trong repo, 2026-11-14)

Hiện có **ba** nơi giữ nội dung Channel Bible, và chúng đã lệch nhau:

| Nơi | Ai đọc | Trạng thái |
|---|---|---|
| `marketing-code/templates/channel-bible.vn.md` | Dây chuyền chữ (`content/text_pipeline.py` `DEFAULT_BIBLE`), Brand Guard, Dispatcher (compose mount `/app/templates/channel-bible.vn.md`), test | **1.0, đã chốt (D1, PR #129)** |
| `marketing-hq/channel-bible/vn.md` | Hermes (skill `truong-phong/SKILL.md:44`, `mau-the-kanban.md:33`), thiết kế D8 | Khung trống 0.1 ngày 01/11, còn `<…>` |
| `services/ops/planner/settings.py` `DEFAULT_BIBLE` | Planner (xoay khung, ghép trend) | Chép tay version `"0.1"`, 5 khung + từ khóa; `source_path` trỏ `marketing-hq/...` |

## Quyết định (Giám đốc chốt 2026-11-14): nguồn duy nhất là `marketing-code/templates/channel-bible.vn.md`

Lý do (so với chọn `marketing-hq`):
- Mọi code đọc Bible đã dùng file này, có test và CI; Ops trên server đọc qua mount, không cần gọi GitHub API lúc chạy.
- Sửa Bible đã đi qua PR có review và CI; Analyst đề xuất sửa Bible "qua PR" ở chính repo này.
- Bible do Giám đốc viết, không phải dữ liệu thô từ Internet, nên không vi phạm quy tắc tách repo (D4).
- Token của Hermes đã có quyền Contents R trên `marketing-code` (`docs/credentials.md:85`) [Kiểm chứng trên server].
- Chọn `marketing-hq` sẽ buộc Ops tải Bible qua API bằng token có quyền Contents (token Planner hiện chỉ có Issues), thêm một phụ thuộc mạng vào mỗi bước viết.

**Đích:** chỉ còn một file có nội dung Bible. `marketing-hq/channel-bible/` chỉ còn README trỏ sang file đó. Planner lấy version và danh sách khung từ file; từ khóa ghép trend (không có trong Bible) ở lại trong code nhưng bị test ràng buộc với file.

## Phase

| # | Phase | Repo | Trạng thái |
|---|---|---|---|
| [01](phase-01-point-everything-to-one-file.md) | Trỏ skill, tài liệu và Planner về một file; Planner đọc version + khung từ file | marketing-code | xong |
| [02](phase-02-consistency-guard.md) | Test chặn lệch: không còn tham chiếu `marketing-hq/channel-bible`, khung Planner ⊆ khung Bible | marketing-code | xong |
| [03](phase-03-retire-marketing-hq-copy.md) | Thay `marketing-hq/channel-bible/vn.md` bằng README trỏ sang file chính | marketing-hq | done (marketing-hq#2, 2026-11-14) |

Thứ tự: 01 + 02 cùng một PR trong `marketing-code` (#143); 03 là PR riêng trong `marketing-hq` (#2). Giám đốc chốt merge 03 ngay (2026-11-14) thay vì chờ deploy Hermes: Hermes chạy skill cũ đang đọc khung trống, nên README trỏ sang bản 1.0 tốt hơn. Còn lại: Hậu deploy lại Hermes và xác nhận Hermes đọc Bible 1.0.

## Done means

- `rg "marketing-hq/channel-bible" --glob '!plans/**'` trong `marketing-code` không còn kết quả.
- `marketing-hq/channel-bible/vn.md` không còn; `channel-bible/README.md` trỏ tới `marketing-code/templates/channel-bible.vn.md`.
- Planner báo `bible_version` = version trong file Bible (hiện `1.0`), không còn chép tay `"0.1"`.
- Test mới thất bại nếu: thêm lại tham chiếu tới bản `marketing-hq`, Planner có khung không có trong Bible, hoặc mục định kỳ Planner khác Bible.
- Bộ test ops và scripts đạt (Python 3.12 + PyYAML); `check_repo.py`, `roadmap.py check`, `git diff --check` đạt.
- Hermes trên server đọc được file Bible ở `marketing-code` bằng token hiện có (Hậu xác nhận một lần).

## Ngoài phạm vi

Đổi nội dung Bible; Bible tiếng Anh; chuyển Bible sang GitHub Projects; đồng bộ tự động hai chiều giữa hai repo.

## Rủi ro

| Rủi ro | Giảm thiểu |
|---|---|
| Token Hermes không đọc được `marketing-code` | Phase 03 chỉ merge sau khi Hậu xác nhận Hermes đọc được file; nếu không, cấp thêm Contents R (Giám đốc làm) |
| Planner đọc file Bible lỗi trên server (thiếu mount) | Fail closed: thiếu/hỏng file thì Planner dùng profile mặc định và ghi một cảnh báo, như cách Dispatcher tự tắt |
| Định dạng bảng khung trong Bible đổi làm parser hỏng | Test parse trên chính file Bible chạy trong CI |
