---
phase: 01
title: "Nguồn xu hướng toàn cầu"
status: in-progress
---

# Phase 01: Nguồn xu hướng toàn cầu

## Mục tiêu

Ứng viên chuyện có thêm tín hiệu "đang hot" từ nhiều nước, để top 5 gửi Giám đốc ưu tiên chuyện vừa hot vừa
kiểm chứng được. Kênh vẫn kể bằng tiếng Việt.

## Nguồn (worker kiểm từng endpoint còn hoạt động trước khi viết code; nguồn nào chết thì bỏ và ghi lý do)

| Nguồn | Cách lấy | Ghi chú |
|---|---|---|
| YouTube video thịnh hành | YouTube Data API `videos.list?chart=mostPopular&regionCode=…` cho danh sách nước cấu hình (mặc định US, GB, VN, IN, JP, KR) | Dùng OAuth/API key đã có; ~1 đơn vị hạn mức mỗi lần |
| Google Trends | RSS "trending now" theo `geo` (cùng danh sách nước) | Kiểm URL hiện hành; không có API chính thức |
| Reddit | JSON công khai `r/nottheonion`, `r/todayilearned`, `r/interestingasfuck` (top/day) | User-Agent chung, không tên người dùng; tôn trọng rate limit |
| Báo | RSS mục tin lạ/khoa học của vài báo lớn (quốc tế và Việt Nam), cấu hình được | Kiểm từng RSS còn sống |

## Việc (TDD, test với transport giả, không gọi mạng trong test)

1. Mỗi nguồn trend trả `Candidate` cùng định dạng hiện có, thêm `trend_score` (0–1, chuẩn hóa theo nguồn) và `trend_sources`.
2. Gộp ứng viên trùng chủ đề giữa các nguồn (dùng `same_event` sẵn có); chủ đề xuất hiện ở nhiều nước/nguồn được cộng điểm.
3. `scoring.py`: điểm cuối = điểm phù hợp kênh (Bible, như hiện tại) + trọng số xu hướng (cấu hình, mặc định 0,3); top 5 hiển
   thị cột xu hướng và nguồn trend.
4. Kiểm chứng 2 nguồn giữ nguyên: chuyện hot mà không đủ 2 nguồn độc lập thì vẫn bị loại.
5. Dữ liệu từ Internet chỉ là dữ liệu: tiêu đề/mô tả lọc như `_clean` hiện có, không đưa vào prompt như chỉ dẫn.
6. Cấu hình: danh sách nước, bật/tắt từng nguồn, trọng số; mặc định bật tất cả nguồn miễn phí. Ghi README và
   `infra/settings.env.example`.

## Kiểm tra

Unittest `services/ops`; `python3 scripts/check_repo.py`; chạy `python3 -m content stories --limit 10 --top 5` thật một lần
trên server (Server check hoặc Hậu) và dán kết quả (không dán dữ liệu thô vào repo).

## Rollback

Tắt nguồn trend bằng cấu hình; `stories` quay về nguồn cũ.
