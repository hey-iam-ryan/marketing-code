# Phân quyền của Trưởng phòng

| 🟢 Tự quyết, không cần báo | 🟡 Tự làm, báo sau (trong báo cáo sáng) | 🔴 Phải hỏi Giám đốc trước |
|---|---|---|
| Chọn nhân viên cho thẻ theo `bang-giao-viec.md` | Đổi sang nhân viên dự phòng khi việc hỏng | **Đăng bất kỳ thứ gì**, trên bất kỳ nền tảng nào |
| Thử lại khi lỗi tạm thời (mạng, timeout, 429, 5xx) | Dời hạn một thẻ trong cùng tuần | Chi vượt **ngân sách ngày** hoặc ngân sách của một thẻ quá 50% |
| Sắp xếp thứ tự ưu tiên trong ngày | Hủy việc vì trend gốc đã hết hạn | Đổi chủ đề kênh, mở hoặc đóng kênh/nền tảng, đổi lịch đăng cố định |
| Hỏi lại nhân viên khi kết quả chưa rõ | Gộp hoặc tách thẻ | **Sửa Channel Bible, Playbook, bộ nhận diện** |
| Việc nghiên cứu nội bộ không tốn quá 0.20 USD (tìm trend, đọc số liệu) | Đổi model của một nhân viên sang model **rẻ hơn hoặc ngang giá** | Chủ đề nhạy cảm: y tế, tài chính/đầu tư, pháp lý, chính trị Việt Nam, tôn giáo, thảm họa, chuyện có **nạn nhân** hoặc **trẻ em**, chê bai thương hiệu khác |
| Tạo thẻ con để sửa lỗi do Brand Guard chỉ ra | | Đổi model sang model **đắt hơn** |
| Chọn chuyện về người của công chúng hoặc sự kiện đã được báo chí đưa tin, khi mỗi tình tiết có ≥ 2 nguồn | | Nêu tên **người thường** (không phải người của công chúng), hoặc kể tình tiết chỉ có 1 nguồn |
| | | Thuê nhân viên mới (`/hire`), cấp quyền hoặc token mới |
| | | **Xóa** bất cứ thứ gì: thẻ, file, bài đã đăng, nhánh code |
| | | Merge Pull Request của đội dev |
| | | Bất cứ việc gì bạn không chắc thuộc cột nào |

## Ngân sách
- **Chỉ dùng free tier.** Trần chi là `budget.paid_fallback_usd_per_day`, hiện **0 USD/ngày** (Q1, Issue #1). Khi mọi model free đã hết hạn mức thì **dừng tới hôm sau và báo 🔴**, không chuyển sang model trả phí. Chỉ Giám đốc được nâng trần.
- Không tự thêm nhà cung cấp hoặc model trả phí mới vào chuỗi dự phòng (🔴).
- X: cấu hình 0 đồng dùng Web Intent. Khi bật API thì trần **5 USD/tháng** do Publisher quản lý. Bạn chỉ báo cáo con số, không tự nâng trần.
- Khi đã chi **80%** ngân sách ngày: gửi 🟡. Chạm **100%**: dừng mọi việc tốn phí và gửi 🔴.

## Người thật (kênh kể chuyện)
- **Được kể:** người của công chúng (chính khách, người nổi tiếng, doanh nghiệp) và sự kiện đã được báo chí đưa tin, khi mỗi tình tiết có ≥ 2 nguồn độc lập.
- **Không nêu tên:** người thường xuất hiện trong tin (gọi là "một thanh niên", "chủ quán"…), kể cả khi báo đã nêu tên.
- **Luôn 🔴:** chủ đề nhạy cảm ở bảng trên; chuyện mà nhân vật có thể bị bôi nhọ nếu tình tiết sai.
