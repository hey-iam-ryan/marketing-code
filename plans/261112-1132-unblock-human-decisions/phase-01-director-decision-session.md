---
phase: 1
title: "Buổi chốt của Giám đốc (45–60 phút)"
status: done
owner: hey-iam-ryan
---

# Phase 01 — Bảng quyết định

**Kết quả (2026-11-13):** Giám đốc đồng ý toàn bộ D1–D8 theo cột Đề xuất. D6 đã xong trước buổi chốt (#107, #111, #114 đã merge).

Thứ tự theo mức mở khóa. Mỗi mục: chọn phương án, ghi một dòng vào Issue, xong.

| # | Quyết định | Phương án | Đề xuất | Mở khóa |
|---|---|---|---|---|
| D1 | Channel Bible VN (T027, #82) | a) duyệt nháp 0.1, chỉ sửa các mục *(đề xuất)*; b) viết lại | **a**: chốt nhân vật, câu cửa miệng, mục định kỳ thứ 6, màu + font đủ dấu, ngưỡng bên thứ ba 50%, clip ≤ 5 giây | T029, T032 → `xong`; T035 |
| D2 | YouTube API khóa riêng tư (POC #6, Q5) | a) nộp đơn audit ngay, trong lúc chờ đăng tay qua YouTube Studio từ gói Ops; b) chỉ đăng tay lâu dài; c) chờ | **a**: video tải bằng API trước khi audit không mở công khai được, nên T035 (unlisted) và T036 đăng tay; API chỉ dùng thử ở chế độ private | T035, T036 |
| D3 | Giấy phép (G2) | VieNeu-TTS v3 Turbo (Apache 2.0, mặc định của SDK `vieneu==3.8.4`) hay biến thể 0.3B (CC BY-NC) | **v3 Turbo** (thay cho 0.5B ghi ban đầu, vì SDK đã chuyển mặc định); bộ đồ nghề hiện chỉ dùng CSS, không cần thư viện animation bên ngoài | T008, T010 |
| D4 | Phương án khi T028 không đạt (G1) | a) preset là chính, LLM chỉ chọn tham số (0 USD); b) nâng server; c) dựng trên cloud; d) nạp tiền cho `motion` | **Chốt trước a** làm mặc định; chỉ xét b khi thiếu RAM | T010 không phải chờ thêm một vòng họp |
| D5 | Facebook (T015) | ngoài phạm vi dry-run tới khi có token, hay xin token ngay | **Ngoài phạm vi** (PR #107 đã ghi) | T019 không bị chặn |
| D6 | Thứ tự PR #107 → #111 → #114 | đồng ý / đổi | **Đồng ý** (xem phase 02) | Roadmap khớp, T023 vào main |
| D7 | 2 chủ đề dự phòng (T007, #13) | ghi 2 chủ đề | Lấy 2 khung từ Bible (ví dụ "tội phạm ngớ ngẩn", "luật lạ có thật") | T027 AC còn lại |
| D8 | POC #7 (Q10: Claude Code/Codex qua GitHub) | làm tiếp / đóng tạm | **Đóng tạm**: điều phối đang chạy local qua Orca, không cần CI agent | Bớt việc cho Hậu |

## Chuẩn bị (Claude)

- Gửi bảng này cho Giám đốc trước buổi chốt; mở sẵn `templates/channel-bible.vn.md` ở các mục *(đề xuất)*.
- Sau buổi: comment quyết định vào #82, #6, #16, #80, #13, #7; sửa Bible và status task qua một PR.

## Tiêu chí xong

- [x] D1–D8 có quyết định ghi trong Issue (2026-11-13).
- [ ] PR cập nhật Bible + status T027 (và T029/T032 nếu đủ AC) merge, `roadmap.py check` đạt.
- [ ] Nếu chọn D2a: đơn YouTube API Services Audit đã nộp (ghi ngày nộp vào #6).
