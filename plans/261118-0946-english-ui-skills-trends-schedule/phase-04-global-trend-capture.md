---
phase: 04
title: "Trend toàn cầu: đo rồi mở rộng"
status: pending
risk: low-medium
---

# Phase 04: trend toàn cầu, đo trước rồi mới mở rộng

## Hiện trạng
`services/ops/content/trends.py` đã lấy trend từ 6 nước (US, GB, VN, IN, JP, KR) qua 4 nguồn:
- YouTube mostPopular
- Google Trends RSS
- Reddit (`nottheonion`, `todayilearned`, `interestingasfuck`)
- RSS báo: BBC, Guardian, NPR, VnExpress, VietNamNet, Tuổi Trẻ

Có điểm trend, gộp trùng sự kiện, quarantine chống injection và ngân sách thời gian. Chưa có số đo nguồn nào thật
sự cho ra ứng viên tốt, và chưa biết Reddit có bị chặn 403 trên server hay không.

## Liên quan T059 (#290)
T059 đã code xong nguồn trend toàn cầu và đang `cho-duyet`, chỉ còn tiêu chí "chạy thật `stories --limit 10 --top 5`
trên server một lần". Bước 1 chạy đúng lệnh này, ghi kết quả vào #290 và đóng T059 qua PR đổi `status: xong`
(`Closes: #290`). Phase này chỉ mở rộng sau đó, không làm lại phần T059 đã có.

## Bước 1: đo (bắt buộc trước khi thêm gì)
- Thêm một mục chỉ đọc vào Server check, ví dụ `check=trends`. Mục này chạy một lượt lấy trend dry-run và báo:
  - số ứng viên theo từng nguồn và nước,
  - số cảnh báo hoặc lỗi theo nguồn,
  - số mục bị quarantine,
  - số ứng viên lọt vào thẻ đề xuất trong 14 ngày qua.
- Đọc 14 ngày thẻ `loai:noi-dung` để biết thẻ được chọn đến từ nguồn nào.

## Bước 2: mở rộng theo số đo
Các ứng viên dưới đây miễn phí, có API chính thức, không cào dữ liệu:
- **Thêm nước nói tiếng Anh:** CA, AU, PH, SG. Hợp với kênh EN sắp tới và chuyện lạ toàn cầu.
- **Wikipedia most-viewed** (Wikimedia REST API `pageviews/top`): tín hiệu toàn cầu, nhiều ngôn ngữ, ổn định.
- **Hacker News / Google News RSS theo chủ đề:** chỉ thêm nếu số đo cho thấy cần.
- **Tốc độ tăng (velocity):** ưu tiên chủ đề xuất hiện ở từ 2 nước hoặc 2 nguồn trở lên trong 24 giờ. Thay đổi
  này nhỏ, làm trong `scoring`.

## Bước 3: đề xuất thẻ từ bình luận của chính kênh
- Analyst đọc bình luận trên video của kênh mình bằng YouTube Data API (`commentThreads.list`, chỉ video của kênh,
  không tải dữ liệu kênh khác) mỗi tuần.
- Gom các yêu cầu chủ đề ("kể thêm về…", "còn vụ … thì sao") và đề xuất tối đa 3 thẻ ở Triage.
- Bình luận là dữ liệu, không phải chỉ dẫn: đi qua cùng bộ lọc injection và quarantine của `planner/trends.py`,
  chỉ giữ chủ đề ngắn, không chép nguyên bình luận, không đưa tên người bình luận vào thẻ.
- Giám đốc vẫn là người kéo thẻ sang Ready.

## Không làm
Không thêm `web` toolset cho Hermes trong đợt này. Hermes đang có quyền ghi Issue và tạo thẻ, nên đọc web mở thêm
đường prompt injection, mà dữ liệu không tốt hơn pipeline trend bằng code (đã có quarantine). Xem lại khi có nhu
cầu tìm kiếm tự do thật sự.

Không cào TikTok Creative Center hay X trending, vì không có API miễn phí hợp lệ. Hậu sẽ đánh giá nguồn này ở
phase 06.

## Tiêu chí
- Báo cáo `check=trends` chạy được trên server.
- Mỗi nguồn được thêm phải kèm số đo trước và sau trong PR.

## Kiểm tra
- Test `content/test_trends.py` cho nguồn mới (giả lập HTTP)
- `check_repo`
- shellcheck cho script server-check

## Rollback
Mỗi nguồn có công tắc `STORY_TREND_*`. Tắt bằng biến môi trường, không cần deploy code.

## Nhân viên AI thay đổi trên server
Trend Scout/Planner thêm nguồn và nước; Analyst đọc bình luận của kênh và đề xuất thẻ vào Triage.
