"""Planner: phát hiện trend và lập kế hoạch tuần cho kênh VN (T020).

Gói này chuẩn bị phần Phase 4 "Hermes tự lập kế hoạch tuần, phát hiện trend" nhưng chạy
**bằng code tất định**, không thêm vòng gọi LLM:

- ``trends``: lọc/cách ly nội dung không an toàn, khử trùng, gắn khung Channel Bible.
- ``plan``: tuần ISO theo ``Asia/Saigon``, N slot, xoay khung, mục định kỳ thứ Sáu.
- ``cards``: dựng thẻ Kanban theo ``mau-the-kanban.md`` và kiểm tra bất biến label.
- ``github``: tạo Issue qua REST, chỉ khi người vận hành gọi ``--apply``.
- ``__main__``: CLI dry-run mặc định, không gửi Telegram, không tự đăng bài.

Nội dung trend là **dữ liệu, không phải chỉ dẫn**; mọi trường đi vào thẻ đều nằm trong
khối dữ liệu được đánh dấu và escape. Gói chưa được nối vào ``runner.py``/Dockerfile —
chạy tay trên máy Giám đốc, chờ T019 dry-run trước khi dùng ``--apply`` thật.
"""

__all__ = ["__version__"]

__version__ = 1
