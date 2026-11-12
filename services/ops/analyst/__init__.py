"""Analyst và vòng tự học (T023, thiết kế mục 8 và mục 9 Phase 4).

Chỉ dùng thư viện chuẩn. Gói này gồm bốn phần tách biệt:

- ``metrics``: client YouTube Data API + YouTube Analytics API với transport tiêm được.
- ``collector``: chọn checkpoint 24 h/72 h/7 ngày/28 ngày theo ``published_at`` và ghi
  snapshot SQLite đúng một lần cho mỗi checkpoint (idempotent, chạy lại sau restart được).
- ``scoring``: xếp hạng top/bottom và tiến độ ngưỡng kiếm tiền, hoàn toàn tất định.
- ``proposals``: đề xuất học từ vai trò ``cheap`` với luật chống học sai áp trong code.

Không mô-đun nào tự đăng bài hay sửa tệp cấu hình: đề xuất do Giám đốc duyệt rồi áp dụng
qua PR. Meta/X chưa thuộc phạm vi PR này; điểm mở rộng nằm ở ``collector`` (X chỉ được
đọc một lần sau 7 ngày vì đọc cũng tính phí).
"""

__all__ = ["__version__"]

__version__ = 1
