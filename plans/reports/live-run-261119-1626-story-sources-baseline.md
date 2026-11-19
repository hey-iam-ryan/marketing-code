# Chạy thật `stories --limit 10 --top 5`: số đo trước khi đổi (T081)

- Thời điểm: 2026-11-19 16:26 (Asia/Saigon), Server check `trends`, run 44494973009, bản `main` f63161b.
- Thoát mã 0 sau 130 giây; 10 ứng viên đã lấy.
- Cảnh báo: 4 ứng viên không có URL đối chiếu (c1, c5, c6, c9); bỏ 5 ứng viên vì không còn tình tiết đủ
  2 nguồn khác tên miền.
- Top 5 theo tên miền nguồn: `en.wikipedia.org` 2 (một trong hai do trend kéo lên), `theguardian.com` 1,
  `bbc.co.uk` 1, `asiaone.com` 1 (trend Google Trends SG).
- Request model: tối đa 2 theo `STORY_LLM_MAX_REQUESTS`; báo cáo không in số request thực tế.
- Báo cáo không in danh sách 10 ứng viên trước khi chấm, nên chỉ so được top 5 và số ứng viên bị loại.
