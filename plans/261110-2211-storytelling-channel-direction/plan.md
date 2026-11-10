---
title: "Hướng kênh Biết Thêm: kể chuyện lạ có thật, hình ảnh tin tức thật"
description: "Chốt chủ đề theo mẫu Shorts kể chuyện và điều chỉnh schema, research, Video Factory, kiểm bản quyền cho thể loại này"
status: pending
priority: P1
effort: "~2 tuần cho quyết định + schema; phần dựng nằm trong plan E2E"
branch: docs/storytelling-channel-direction
tags: [content, channel, video, copyright]
blockedBy: []
blocks: [261110-2204-end-to-end-content-video-pipeline]
created: 2026-11-10
---

# Hướng kênh: kể chuyện lạ có thật

## Mẫu tham chiếu (đã xem 2026-11-10)

Shorts `MWYZ-3NPNTw` của kênh "Khôn Như Chó" (`@KhonNhuCho`, ~500K người đăng ký):
"Mải cãi nhau trên mạng, game thủ tung luôn tài liệu mật quân sự để giành phần thắng!", 50 giây.
25 Shorts gần nhất của kênh đạt khoảng **150K–2M lượt xem/video**. Thể loại: chuyện có thật kỳ lạ, hài,
cảm động về người và sự kiện thế giới (lừa đảo, tội phạm ngớ ngẩn, văn hóa mạng, chính trị lạ, đổi đời),
tiêu đề giật mạnh kèm emoji, dưới 60 giây.

"Biết Thêm" làm **cùng thể loại, không sao chép**: không dùng tên, nhân vật, cách trình bày riêng của kênh đó,
không lấy video của họ làm nguồn; mỗi câu chuyện kể lại từ nguồn gốc với giọng riêng.

## Quyết định đã chốt (Ryan, 2026-11-10)

- **Q2 chủ đề:** kể chuyện lạ có thật (thay cho hướng số liệu/biểu đồ mà v1 đang giả định).
- **Hình ảnh:** ảnh và clip tin tức thật, kèm lớp chữ/bản đồ/timeline dựng bằng code.
- **Hiệu ứng:** nhiều hiệu ứng động; **LLM tự thiết kế hiệu ứng mỗi video** (HTML + HyperFrames), có kiểm tra
  tĩnh, sửa ≤ 2 lần, preset dự phòng, dựng trong container không mạng. Căn cứ:
  `../reports/research-261110-2221-server-video-pipeline-options.md`.

## Kết quả mong muốn

Thiết kế, schema kịch bản, Brand Guard, research và Video Factory phản ánh thể loại kể chuyện với hình ảnh
tin tức thật, **có lớp bảo vệ bản quyền và chính sách YouTube**, trước khi plan E2E làm phase 02–03.

**Done means**

1. `docs/design-phong-marketing-ai.md` ghi quyết định Q2 và chính sách hình ảnh mới; quy tắc stock ≤ 20%
   được thay bằng quy tắc mới có Ryan ký trong PR.
2. `templates/channel-bible.md` bản VN điền đủ mục 1–8 cho thể loại kể chuyện.
3. `scripts/scene_script.py` có khung và loại hình ảnh mới; test cũ và mới đạt.
4. 3 kịch bản thử của chủ đề thật qua `scene_script.py check` và Brand Guard ≥ 4 cho ≥ 2/3.
5. 5 video thử đăng **unlisted**, theo dõi 48 giờ: số video bị Content ID claim/chặn được ghi lại và Ryan
   quyết định chính sách hình ảnh giữ hay đổi.

**Ngoài phạm vi:** kênh EN; tự tải clip từ YouTube/TikTok/Facebook; video dài.

## Các phase

| # | Phase | Người | Phụ thuộc |
|---|---|---|---|
| [00](phase-00-decisions-and-bible.md) | Ghi quyết định, chính sách hình ảnh, Channel Bible | Ryan | — |
| [01](phase-01-schema-and-brand-guard.md) | Khung kể chuyện, loại hình ảnh mới, quy tắc bản quyền và sự thật | vuongnguyen-se | 00 (chính sách) |
| [02](phase-02-story-and-asset-sourcing.md) | Tìm chuyện, kiểm chứng 2 nguồn, gom tài nguyên có giấy phép | tranhau2005 | 01 |
| [03](phase-03-video-factory-news-visuals.md) | Video Factory: motion graphics do LLM thiết kế, HyperFrames | vuongnguyen-se | 01, plan E2E phase 00–01 |
| [04](phase-04-pilot-unlisted.md) | Thử 5 video unlisted, theo dõi claim, chốt chính sách | Ryan + devops-king-max | 02, 03 |

## Ảnh hưởng tới plan khác

- **Plan E2E `261110-2204`:** cổng G3 (Q2) đã chốt hướng; Channel Bible vẫn cần điền. Phase 02 E2E thay
  "không crawl web ở v1" bằng phase 02 của plan này (nguồn có API, dữ liệu bọc như dữ liệu). Phase 03 E2E
  thêm loại cảnh của phase 03 plan này. Phase 05 E2E thay luật QA "stock ≤ 20%" bằng luật mới.
- **Video Factory spec** (`docs/video-factory-spec.md` mục 1, 4): cập nhật loại cảnh v1.
- **T008 giọng đọc:** chấm thêm tiêu chí "kể chuyện có nhịp, có cảm xúc" vì thể loại dựa nhiều vào giọng.

## Rủi ro chính

| Rủi ro | Mức | Xử lý |
|---|---|---|
| Content ID claim / gỡ video vì ảnh, clip tin tức | Cao | Ưu tiên nguồn có giấy phép; clip ngắn, có biến đổi; thử unlisted (phase 04) |
| YouTube xếp "nội dung tái sử dụng" → trượt xét kiếm tiền toàn kênh (thiết kế 6.1, 6.3) | Cao | Lời kể, góc nhìn và lớp đồ họa riêng chiếm phần chính; Brand Guard chấm độ biến đổi |
| Sai sự thật / bôi nhọ người thật | Cao | Mỗi tình tiết ≥ 2 nguồn độc lập; không nêu tên người thường; Giám đốc duyệt kịch bản |
| Giống kênh mẫu | Trung bình | Không dùng video kênh khác làm nguồn; Brand Guard so hook với kênh mẫu |
| Vi phạm điều khoản nền tảng khi tải clip | Cao | Không tự tải từ YouTube/TikTok/Facebook; clip chỉ từ nguồn cho phép hoặc Ryan cung cấp |

## Câu hỏi còn mở

1. Ngưỡng nội dung bên thứ ba (ảnh + clip tin tức + stock) tối đa bao nhiêu % thời lượng? Plan đề xuất 50%,
   mỗi clip ≤ 5 giây — Ryan chốt ở phase 00.
2. Có dùng nhân vật dẫn chuyện riêng (linh vật vẽ) làm lớp nhận diện không? Giúp giảm rủi ro "tái sử dụng".
3. Tài liệu này dựa trên tiêu đề và lượt xem; chưa xem nội dung hình ảnh của video mẫu (không tải video).
