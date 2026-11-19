---
phase: 02
title: "Đối chiếu tin RSS bằng GDELT DOC 2.0"
status: completed
risk: medium-high
---

# Phase 02: nguồn đối chiếu GDELT cho tin RSS

## Bước của master trước khi cook (không giao worker)
Đo lại GDELT bằng UA của repo (`marketing-code-content/1.0 (story sourcing)`), 3 request cách nhau ít nhất 10 giây.
Ngày 2026-11-19 có 2/2 lần dùng UA của repo nhận text giới hạn tần suất, còn 2/2 lần dùng UA khác nhận JSON. Nếu UA của
repo vẫn luôn bị từ chối, dừng và hỏi Giám đốc; không giả UA trình duyệt.

## File được sửa
- `services/ops/content/gdelt.py` (mới): gọi API, parse kết quả
- `services/ops/content/test_gdelt.py` (mới)
- `services/ops/content/corroborate.py`, `services/ops/content/test_corroborate.py`
- `services/ops/content/http.py`, `services/ops/content/test_http.py`: throttle GDELT
- `services/ops/content/pipeline.py`, `services/ops/content/__main__.py` và test tương ứng: công tắc, nối transport

## Yêu cầu

1. **Client GDELT** (`gdelt.py`): `search_articles(transport, title, *, timeout, max_records=25, timespan="7d") -> list[Evidence-like]`.
   - Truy vấn: tối đa 6 từ của `title_words(title)` dài ≥ 4 ký tự, nối bằng khoảng trắng (AND).
     Ít hơn 2 từ thì không gọi. Bỏ ký tự đặc biệt có nghĩa cú pháp GDELT (`"():-`).
   - URL: `https://api.gdeltproject.org/api/v2/doc/doc?query=…&mode=artlist&format=json&maxrecords=…&timespan=…&sort=hybridrel`.
   - Phản hồi không phải JSON (GDELT trả text khi giới hạn tần suất), JSON sai hình dạng hoặc HTTP lỗi thì raise
     `SourceError("GDELT: …")`. Thiếu `articles` hoặc danh sách rỗng thì trả `[]`.
   - Làm sạch `title` bằng `strip_html`/`_clean`, `url` qua `_safe_url`. Không tải trang đích.
2. **Throttle** (`http.py`): `gdelt_throttled(transport, min_interval=5.5, sleep, clock)` chỉ áp cho host
   `api.gdeltproject.org`. Nếu thân phản hồi 200 không bắt đầu bằng `{` thì chờ `min_interval` rồi thử lại **một** lần.
   `__main__` bọc: `gdelt_throttled(wikimedia_throttled(default_transport()))`.
3. **Thứ tự đối chiếu trong `evidence_for` cho ứng viên không phải Wikipedia:**
   1. bằng chứng từ pool (`_rss_evidence`, như hiện tại);
   2. nếu pool không có bằng chứng và GDELT bật: gọi GDELT, giữ kết quả khi
      `same_event(candidate.title, article.title)` đúng, host khác host ứng viên và khác nhau giữa các kết quả,
      `not is_blocked_domain`, `is_verification_source`, độ dài URL ≤ 500. Tối đa 3 kết quả, snippet để rỗng;
   3. tìm kiếm Wikipedia như hiện tại.
   Lỗi ở bước 2 hoặc 3 chỉ làm mất phần của bước đó: nếu đã có bằng chứng thì trả bằng chứng kèm cảnh báo; chỉ raise
   khi không còn bằng chứng nào. Cách trả cảnh báo phải giữ được chuỗi `nguồn đối chiếu cho c<ID>` mà runbook đang mô tả.
   Ứng viên Wikipedia giữ nguyên luồng wikitext và không gọi GDELT.
4. **Công tắc:** `STORY_GDELT_ENABLED` (mặc định `1`) đọc ở `__main__`, truyền qua `source_stories(..., gdelt_enabled=…)` tới
   `evidence_for`. Giá trị `0` thì hành vi giống hệt hiện tại. Thêm `STORY_FEED_BUDGET_SECONDS` vào `__main__` nếu phase 1
   chưa nối (phối hợp: phase 1 chỉ thêm tham số ở `fetch_candidates`, phase 2 sở hữu `__main__.py` và `pipeline.py`).
5. **Chặn site UGC và tự đăng cho GDELT:** hằng `GDELT_EXCLUDED_DOMAINS` trong `gdelt.py`, so khớp cả tên miền con.
   Danh sách tối thiểu: `baijiahao.baidu.com`, `medium.com`, `substack.com`, `blogspot.com`, `wordpress.com`, `tumblr.com`,
   `quora.com`, `pinterest.com`, `linkedin.com`, `instagram.com`, `reddit.com`, `prnewswire.com`, `globenewswire.com`,
   `businesswire.com`, `einpresswire.com`, `miragenews.com`, `newswire.com`, `openpr.com`. Chỉ áp cho kết quả GDELT;
   không đổi `policy.BLOCKED_DOMAINS` và không ảnh hưởng feed RSS hay tham chiếu Wikipedia.
6. Không đổi prompt chấm điểm, `factcheck`, điều kiện 2 nguồn.

## Tiêu chí nghiệm thu
- [ ] Test: tin RSS không có cặp trong pool, GDELT trả 1 bài khớp `same_event` ở tên miền khác thì evidence có URL đó.
- [ ] Test: kết quả GDELT ở `foo.blogspot.com`, `baijiahao.baidu.com`, `miragenews.com` bị bỏ; cùng tên miền đó trong pool RSS không bị ảnh hưởng.
- [ ] Test: kết quả GDELT cùng host ứng viên, host bị chặn, `news.google.com`, tiêu đề không khớp đều bị bỏ.
- [ ] Test: GDELT trả text giới hạn tần suất 2 lần thì có cảnh báo và vẫn còn bằng chứng tìm kiếm Wikipedia.
- [ ] Test: tìm kiếm Wikipedia lỗi nhưng pool có bằng chứng thì không raise, trả bằng chứng pool.
- [ ] Test: pool có bằng chứng thì không gọi GDELT (đếm lời gọi transport giả).
- [ ] Test: ứng viên Wikipedia không gọi GDELT.
- [ ] Test throttle: hai lời gọi liên tiếp cách nhau ≥ 5,5 giây theo clock giả; host khác không bị chờ.
- [ ] Test CLI: `STORY_GDELT_ENABLED=0` thì không có request nào tới `api.gdeltproject.org`.

## Kiểm tra
```sh
cd services/ops && python3 -m unittest content.test_gdelt content.test_corroborate content.test_http content.test_pipeline content.test_cli
cd services/ops && python3 -m unittest discover -p 'test_*.py'
python3 scripts/check_repo.py && git diff --check
```

## Rủi ro và rollback
GDELT có thể chặn IP server, nên đã có cảnh báo và công tắc. Không có allow-list thì site tổng hợp vẫn có thể lọt nếu
tiêu đề khớp (xem câu hỏi mở trong `plan.md`). Rollback: `STORY_GDELT_ENABLED=0`.
