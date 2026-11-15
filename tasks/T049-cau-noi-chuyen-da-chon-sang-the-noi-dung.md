---
id: T049
title: "Cầu nối chuyện đã chọn sang thẻ nội dung cho Dispatcher"
stream: S4
issue: 221
status: xong
wait: [T030, T033]
---
## Mục tiêu và đầu ra
`services/ops/content/cards.py`: `stories --save` ghi kết quả ngoài repo; `cards --pick`
dựng thẻ `tt:inbox` trong `marketing-hq` đúng khối brief YAML mà Dispatcher đọc, mặc định
dry-run, `--apply` idempotent và chỉ dùng `planner.github.create_issue` với token đọc theo
tên. Đây là đường thay cho việc Giám đốc chép tay thẻ trước khi Dispatcher nhận.

PR: #197. Không tự đặt `tt:ready`, không tự đăng nội dung.

## Tiêu chí nghiệm thu
- [x] Test: dry-run khớp fixture; mọi thẻ parse ngược qua `dispatcher.parse_card_brief`
  với cùng claims (`services/ops/content/test_cards.py`)
- [x] Test: label đúng `tt:inbox`/`nv:copywriter-vn`/`kenh:vn`; `--apply` gọi
  `create_issue` một lần mỗi pick và chạy lại không tạo trùng
- [x] Test: `--pick` tra theo `SavedStory.index`, từ chối index lạ hoặc lặp trên file đã
  lọc/sắp xếp lại
- [x] Test: `content_id` đọc bằng parser brief và đọc lại Issue ngay trước mỗi lần tạo;
  từ chối nếu id vừa xuất hiện
- [x] Test: tiêu đề/mô tả/nguồn chỉ nằm trong khối mã dữ liệu, summary độc hại không
  render thành ảnh/mention/heading
- [x] Test: từ chối claim thiếu 2 tên miền hoặc thiếu nguồn trùng tên miền chuyện, thông
  điệp nêu đúng luật
- [x] Test: `--save` từ chối đường dẫn trong repo, kể cả biến thể chữ hoa/thường trên hệ
  tệp không phân biệt
- [x] Test: Dockerfile copy đủ module nội bộ mà `content/__main__.py` dùng; listing thẻ
  dùng `state=all`
- [x] ~~Chạy `--apply` thật lên `marketing-hq` (cần `PLANNER_REPO`/`PLANNER_GITHUB_TOKEN`~~ → chuyển sang T036 theo quyết định của Giám đốc ngày 2026-11-15
  trong `ops.env` ngoài repo)
