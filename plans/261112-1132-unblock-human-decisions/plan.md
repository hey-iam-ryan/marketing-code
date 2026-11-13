---
title: "Gỡ các task đang chờ người duyệt và quyết định"
status: in-progress
created: 2026-11-12
owner: hey-iam-ryan
phases:
  - phase-01-director-decision-session.md
  - phase-02-owner-tasks-and-pr-order.md
---

# Gỡ các task đang chờ người

## Bối cảnh

Code AI làm được mà không phải chờ người đã gần hết: T022, T029–T032, T034, phần lõi T010 đã merge;
T023 đã merge (#114). Phần còn lại kẹt vì chờ quyết định hoặc việc thực tế của người, nằm trên hai đường găng:

- **Đăng tự động:** T019 dry-run → T021 nút duyệt → T033 dispatcher → T036 chạy thật.
- **Video:** cổng G1 (T028 đo server), G2 (giấy phép), G3 (T027 Bible), G4 (T008 giọng) → T010 → T035 → T036.

Giám đốc chọn cách xử lý: **một buổi chốt 45–60 phút** với bảng quyết định có sẵn phương án đề xuất.

## Kết quả mong muốn và tiêu chí xong

- [x] Buổi chốt xong: mỗi mục D1–D8 ở phase 01 có quyết định ghi vào Issue tương ứng (2026-11-13).
- [ ] `templates/channel-bible.vn.md` không còn mục *(đề xuất)* (xong, Bible 1.0); T027 `xong` khi 3 kịch bản thử qua Brand Guard; T029, T032 đã `xong`.
- [x] PR #107, #111, #114 xử lý theo thứ tự ở phase 02, không PR nào treo quá 24 giờ.
- [x] Mỗi việc của người (H1–H5) có người làm và định nghĩa xong trong Issue (2026-11-12). Hạn chưa đặt, chờ
  Giám đốc chốt ở buổi quyết định.

## Ngoài phạm vi

Viết code mới; AI tự chạy việc trên server; đổi quyết định đã chốt (model free, 0 USD, dựng trên server, HyperFrames).

## Phase

| Phase | Nội dung | Người |
|---|---|---|
| [01](phase-01-director-decision-session.md) | Bảng quyết định cho buổi chốt (D1–D8) | Giám đốc |
| [02](phase-02-owner-tasks-and-pr-order.md) | Việc của Hậu, Vuong, devops-king-max (H1–H5) và thứ tự merge PR | Từng người, Claude điều phối |

## Rủi ro chính

YouTube khóa video tải bằng API từ project chưa audit ở chế độ riêng tư và **không đổi được sang công khai**
(chỉ có cách tải lại bằng dịch vụ đã audit hoặc YouTube Studio). Nếu không nộp đơn audit sớm, T035/T036 không
đăng công khai bằng API được. Xem D2.
