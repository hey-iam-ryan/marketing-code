---
phase: 01
title: "Giao diện tiếng Anh + Hermes song ngữ"
status: pending
risk: high
---

# Phase 01: giao diện tiếng Anh, Hermes song ngữ

## Mục tiêu
- Mọi chuỗi Ops gửi lên Telegram và tiêu đề thẻ Kanban hiển thị tiếng Anh.
- Hermes trả lời bằng ngôn ngữ của tin nhắn đến: tiếng Việt hoặc tiếng Anh.

## Thứ tự (theo mục tiêu ưu tiên view)
- **01a, làm trong tuần (Ryan):** SOUL và skill Hermes. Chi phí thấp và không chạm luồng duyệt.
- **01b, làm sau 2 tuần ưu tiên view:** tiêu đề Kanban (mirror), 3 cụm chuỗi Ops, báo cáo sáng, narrator, tin duyệt
  cuối cùng. Tiêu đề Kanban dời sang 01b vì tuần này Vuong sửa `mirror.py` (3 dòng view, phase 00).

## Phối hợp với T055 (#287, Max)
T055 cũng sửa `skills/truong-phong/` và `infra/hermes/SOUL.md`. Trong tuần này Ryan giữ hai file đó và làm tuần tự
(01a → hướng dẫn `revise_script` → 03); T055 rebase sau hoặc gộp phần skill vào PR của Ryan. Thống nhất với Max
trước khi mở PR.

## Thiết kế
- **Đổi trực tiếp sang tiếng Anh**, không thêm lớp i18n. Lý do: chỉ có một ngôn ngữ đích (KISS); nếu cần
  đổi lại về sau thì có thể thêm công tắc.
- **Hermes:** viết lại `infra/hermes/SOUL.md` và skill `skills/truong-phong/` bằng tiếng Anh.
  - Thêm quy tắc: "Reply in the language of the incoming message (Vietnamese or English)".
  - Bỏ cách xưng "em/anh chị" khi trả lời tiếng Anh; giữ nguyên khi trả lời tiếng Việt.
  - Giữ nguyên toàn bộ mục "Never do".
- **Kanban mirror:**
  - Tiêu đề và tên bước chuyển sang tiếng Anh, ví dụ "⏳ Taking the job · …".
  - `_waiting_title` và logic nhận thẻ phải **nhận cả tiền tố cũ tiếng Việt lẫn tiền tố mới**. Nếu không, thẻ
    đang chạy sẽ bị lồng tiền tố hoặc bị chặn lại (lỗi đã gặp ở #362).
- **Ops: chuyển theo cụm, mỗi cụm một PR nhỏ:**
  1. `reports.py`, `department_narrator.py`, `ops_status.py`, `token_expiry.py`
  2. `dispatcher.py`, `kanban_intake.py`, `script_drafts.py`, `package.py`
  3. `approvals.py`, `approval_resend.py`, `telegram_channel.py`. Đây là cụm tin duyệt, rủi ro cao, cần thêm
     review Claude Sonnet.
- **Không đổi:**
  - `callback_data` của nút, khóa DB và label GitHub `tt:*`/`loai:*`. Đây là hợp đồng máy đọc.
  - Nội dung kênh: caption, lời kể và mô tả video.

## File
- `infra/hermes/SOUL.md`
- `skills/truong-phong/*.md`
- `services/kanban-mirror/mirror.py` và test của nó
- Các file Ops ở 3 cụm trên, cùng test tương ứng

## Bước (TDD)
1. Mỗi cụm: sửa test sang chuỗi tiếng Anh, chạy để thấy test đỏ, rồi đổi code cho test xanh.
2. Mirror: thêm test cho thẻ mang tiền tố tiếng Việt cũ. Sau một nhịp tick, thẻ đó phải có đúng một tiền tố
   tiếng Anh và không bị chặn lại.
3. Hermes: chạy `scripts/test-verify-hermes.sh`. Thử trên Telegram một câu tiếng Việt và một câu tiếng Anh.

## Kiểm tra
- `uv run -q --python 3.12 --no-project --with pyyaml python -m unittest discover -s services/ops -p 'test_*.py'`
- `python3 -m unittest discover -s services/kanban-mirror -p 'test_*.py'`
- `python3 scripts/check_repo.py`
- `git diff --check`

## Rủi ro và rollback
- Rủi ro: chuỗi trong tin duyệt sai nghĩa có thể khiến Giám đốc bấm nhầm. Giảm rủi ro bằng cách làm cụm 3 cuối
  cùng, có thêm review thứ hai, và kiểm nhãn nút sau deploy.
- Rollback: revert từng PR. Callback không đổi nên các nút cũ vẫn bấm được.

## Nhân viên AI thay đổi trên server
Hermes trả lời song ngữ; kanban-mirror đặt tiêu đề tiếng Anh; Ops gửi tin, báo cáo, narrator, tin duyệt tiếng Anh (phần nặng).
