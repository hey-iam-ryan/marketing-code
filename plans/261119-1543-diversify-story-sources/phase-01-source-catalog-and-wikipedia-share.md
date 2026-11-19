---
phase: 01
title: "Danh mục nguồn và tỉ lệ Wikipedia"
status: completed
risk: medium
---

# Phase 01: danh mục nguồn đa dạng, Wikipedia khoảng 20%

## File được sửa
- `services/ops/content/sources.py`
- `services/ops/content/test_sources.py`
- `services/ops/planner/settings.py`, `services/ops/planner/test_settings.py` (chỉ danh sách tên miền mặc định)

Không sửa `content/trends.py`, `planner/trends.py`, `content/policy.py`.

## Yêu cầu

1. **Danh mục feed có nhóm.** Thay `DEFAULT_RSS_FEEDS` bằng danh mục `(nhóm, url)`; giữ tên `DEFAULT_RSS_FEEDS` là
   tuple URL suy ra từ danh mục để `__main__._rss_feeds` và Planner không đổi. Danh mục khởi đầu (đã kiểm 2026-11-19:
   HTTP 200, có item, không redirect, UA của repo):
   - Tin quốc tế: `https://feeds.bbci.co.uk/news/world/rss.xml`, `https://www.theguardian.com/world/rss`,
     `https://feeds.npr.org/1004/rss.xml`, `https://www.aljazeera.com/xml/rss/all.xml`, `https://rss.dw.com/rdf/rss-en-all`,
     `https://www.france24.com/en/rss`, `https://www.abc.net.au/news/feed/51120/rss.xml`, `https://www.cbc.ca/webfeed/rss/rss-world`
   - Khoa học và khám phá: `https://www.nature.com/nature.rss`, `https://www.science.org/rss/news_current.xml`,
     `https://www.nasa.gov/news-release/feed/`, `https://www.sciencedaily.com/rss/top/science.xml`,
     `https://www.livescience.com/feeds.xml`, `https://phys.org/rss-feed/`, `https://www.theguardian.com/science/rss`,
     `https://feeds.bbci.co.uk/news/science_and_environment/rss.xml`
   - Lịch sử, văn hóa, chuyện lạ: `https://www.smithsonianmag.com/rss/latest_articles/`, `https://www.atlasobscura.com/feeds/latest`,
     `https://theconversation.com/global/articles.atom`
   - Báo Việt Nam: `https://vnexpress.net/rss/the-gioi.rss`, `https://vnexpress.net/rss/khoa-hoc-cong-nghe.rss`,
     `https://tuoitre.vn/rss/the-gioi.rss`, `https://thanhnien.vn/rss/the-gioi.rss`, `https://vietnamnet.vn/rss/the-gioi.rss`,
     `https://znews.vn/rss/the-gioi.rss`

   Đã loại vì lỗi khi kiểm: AP (403), National Geographic (404), BBC Future (timeout), New Scientist và History.com
   (redirect), Guardian Culture (không có item). `STORY_RSS_FEEDS` vẫn thay toàn bộ danh mục; feed tự cấu hình xếp
   chung một nhóm `custom`.

2. **Wikipedia một nhóm, có hạn mức.** Bỏ `fetch_wikipedia_random` khỏi `fetch_candidates` (giữ hàm nếu test hoặc
   module khác còn dùng; nếu không còn ai dùng thì xoá cùng test). Gộp On this day (trước) và Featured (sau) thành
   **một** nhóm, cắt còn `wikipedia_quota = max(1, round(limit * 0.2))` ứng viên. Nếu thiếu ứng viên báo thì phần
   còn trống được lấy thêm từ Wikipedia (không bỏ trống top).

3. **Xen kẽ theo nhóm và xoay theo ngày.** Sắp nhóm RSS sao cho các lĩnh vực đan xen nhau (round-robin theo nhóm
   lĩnh vực). Điểm bắt đầu trong mỗi lĩnh vực xoay theo `day.toordinal()` để mỗi ngày đứng đầu là feed khác. Kết quả
   phải xác định khi cùng `day`. Giữ ưu tiên hiện có: tin có cặp cùng sự kiện ở tên miền khác được đưa lên trước trong feed của nó.

4. **Ngân sách thời gian.** Đọc feed tuần tự, dừng khi tổng thời gian vượt `feed_budget_seconds` (tham số, mặc định 90,
   đọc từ `STORY_FEED_BUDGET_SECONDS` ở `__main__` trong phase 2 hoặc 3). Mỗi lượt đọc dùng
   `min(timeout, còn lại)`. Feed bị bỏ do hết ngân sách ghi một cảnh báo gộp. Dùng clock tiêm được để test.

5. **Hiệu năng pool.** Tính sẵn `_title_features` cho mỗi item một lần (cache theo tiêu đề) để bước sắp xếp
   `same_event` trên pool khoảng 500 item không vượt vài giây.

6. **Planner.** `planner/settings.DEFAULT_ALLOWED_DOMAINS` bao gồm tên miền gốc (`source_host`) của mọi feed trong danh mục
   (suy ra từ danh mục, không chép tay), cộng các tên miền hiện có. `PLANNER_ALLOWED_DOMAINS` khi đặt vẫn ghi đè như cũ.

## Tiêu chí nghiệm thu
- [x] Test: `limit=10`, mọi nguồn trả đủ item, thì có ≤ 2 ứng viên Wikipedia, ≥ 4 tên miền báo và ≥ 3 nhóm.
- [x] Test: hai `day` khác nhau cho thứ tự feed đầu khác nhau; cùng `day` cho kết quả giống nhau.
- [x] Test: không có RSS thì Wikipedia lấp đủ `limit` (không trả thiếu khi Wikipedia còn ứng viên).
- [x] Test: hết ngân sách thì bỏ phần feed còn lại, có cảnh báo, vẫn trả ứng viên đã đọc.
- [x] Test hiệu năng: 30 feed × 20 item thì `fetch_candidates` (transport giả) chạy dưới 5 giây.
- [x] Test Planner: tên miền của feed mới nằm trong allowed domains mặc định.
- [x] Không còn test nào khẳng định cũ "3 nhóm Wikipedia" mà chưa được cập nhật lý do.

## Kiểm tra
```sh
cd services/ops && python3 -m unittest content.test_sources content.test_pipeline content.test_cli planner.test_settings planner.test_cli
cd services/ops && python3 -m unittest discover -p 'test_*.py'
python3 scripts/check_repo.py && git diff --check
```

## Rủi ro và rollback
Feed có thể chết sau này; lỗi từng feed đã là cảnh báo. Rollback: đặt `STORY_RSS_FEEDS` về 3 feed cũ trên server
hoặc revert commit.
