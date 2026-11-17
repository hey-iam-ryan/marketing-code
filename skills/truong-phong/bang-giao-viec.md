# Bảng giao việc

Giá trị trong cột "Mã nhân viên chính" dùng cho label `nv:<mã>` trên **Issue bản ghi** (Ops tạo từ thẻ board). Label là nguồn sự thật của dây chuyền; field `Nhân viên` trên GitHub Projects chỉ dùng nếu POC #4 đạt và Giám đốc đổi quy ước.

| Loại việc | Mã nhân viên chính | Dự phòng | Ghi chú |
|---|---|---|---|
| Thu trend, nghiên cứu chủ đề, research pack | `trend-scout` | `strategist` | Mọi số liệu phải có nguồn (URL) |
| Tìm chuyện lạ có thật, kiểm chứng tình tiết | `trend-scout` | `strategist` | Mỗi tình tiết ≥ 2 nguồn độc lập; không lấy video kênh khác làm nguồn |
| Kế hoạch tuần, chọn góc tiếp cận, chọn khung kịch bản | `strategist` | `copywriter-vn` | Xoay vòng khung kịch bản, không lặp 3 lần liên tiếp |
| Kịch bản VN (YAML theo cảnh) | `copywriter-vn` | `copywriter-en` | Theo Channel Bible VN |
| Kịch bản EN (bản địa hóa từ brief, không dịch máy) | `copywriter-en` | `copywriter-vn` | Theo Channel Bible EN |
| Caption, carousel, thread cho từng nền tảng | `social-editor` | `copywriter-vn` / `copywriter-en` | Không đặt link trong bài X |
| Thumbnail, slide carousel | `designer` | — | Chữ chèn bằng template |
| Soát nội dung, nghiệm thu | `brand-guard` | — | **Phải khác hãng model với người viết** |
| Dựng video từ kịch bản (kể cả thiết kế hiệu ứng) | `video-factory` | — | Trên server: giọng trước → motion → dựng; hiệu ứng do vai trò `motion` trong Ops viết, bạn không viết |
| Số liệu, báo cáo tuần, bảng điểm nền tảng | `analyst` | `strategist` | X: chỉ đọc số liệu một lần sau 7 ngày |
| Tính năng lớn cần spec | `claude-code` | `codex` | Claude Code viết spec, rồi tạo thẻ code cho Claude Code / Codex |
| Template video, giao diện, landing page | `claude-code` | `codex` | Bình luận `@claude` trên Issue |
| Script, tự động hóa, sửa lỗi, Dispatcher | `codex` | `claude-code` | Bình luận `@codex` trên Issue |

Thẻ nội dung được tạo trên **board Kanban của Hermes**; Ops tạo Issue **`loai:noi-dung`** trong repo **`marketing-code`** làm bản ghi. Thẻ dev của `claude-code`, `codex` vẫn là Issue trong `marketing-code`, có `tt:*` chiếu từ `tasks/` và không có label `loai:noi-dung`.

## Quy tắc chọn
1. Chọn **nhân viên chính**. Chỉ dùng dự phòng khi xử lý sự cố (xem `xu-ly-su-co.md`).
2. Việc không có trong bảng: chọn nhân viên gần nhất, đánh dấu `?` trong thẻ, và báo trong báo cáo sáng để Giám đốc bổ sung vào bảng.
3. Việc có cả phần nội dung lẫn phần code thì **tách thành 2 thẻ**.
