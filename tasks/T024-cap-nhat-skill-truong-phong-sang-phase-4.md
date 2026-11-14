---
id: T024
title: "Cập nhật skill truong-phong sang Phase 4"
stream: S4
issue: 32
status: cho-duyet
wait: [T021, T020]
---
## Mục tiêu và đầu ra
Cập nhật skill vận hành Hermes cho Phase 4.

## Tiêu chí nghiệm thu
- [x] Sửa qua Pull Request
- [x] check_repo.py đạt
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
Skill gốc mount chỉ đọc.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 4).

### Kết quả (2026-11-14)
- Skill tả đúng Phase 3 đang chạy và Phase 4 có code nhưng mặc định tắt: Hermes không
  đăng, hai nút duyệt của bot Ops trong `#duyệt` chỉ `TELEGRAM_OWNER_ID` bấm được,
  Dispatcher sở hữu `tt:dang-lam`/`tt:cho-duyet`/`tt:xong`/`tt:bi-chan`, báo cáo định kỳ
  thuộc Ops (`REPORT_MORNING_TIME`, `REPORT_WEEKLY_DAY`/`REPORT_WEEKLY_TIME`), video dựng
  trên server theo thứ tự giọng → motion → dựng, YouTube chỉ riêng tư (D2), Facebook hoãn.
- `phan-quyen.md` ghi rõ ngoại lệ duy nhất Hermes được đổi trạng thái thẻ; `mau-the-kanban.md`
  thêm khối brief YAML cho Dispatcher; `xu-ly-su-co.md` thêm 5 câu kiểm tra sau deploy.
- Kiểm tra: `python3 scripts/check_repo.py` đạt; `git diff --check` đạt;
  `python3 -m unittest discover -s scripts -p 'test_*.py'` đạt 211 test (gồm
  `test_bible_single_source`).
