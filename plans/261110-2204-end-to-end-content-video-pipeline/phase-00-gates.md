---
phase: 0
title: "Cổng quyết định: video thử trên server, giấy phép, chủ đề, giọng đọc"
status: pending
owner: tranhau2005 + vuongnguyen-se (G1), hey-iam-ryan (G2, G3), vuongnguyen-se (G4)
---

# Phase 00 — Cổng trước khi xây phần dựng

Bốn cổng chạy song song. Phase 01 và 04 không phải chờ; phase 03 chờ cả bốn.
Bộ dựng đã đổi từ Remotion sang **HyperFrames** (xem `plans/reports/research-261110-2221-server-video-pipeline-options.md`
và plan `261110-2211` phase 03).

## G1 — Video thử trên server (Hậu đo server, Vuong làm video)

- **Việc:** một video 50–60 giây cho một câu chuyện thật, đúng hướng kênh: VieNeu-TTS theo câu, LLM vai trò
  `motion` (model free trên OpenRouter) viết composition HTML từ bộ đồ nghề tối thiểu, HyperFrames dựng trong
  container `network_mode: none`, đồng thời Hermes + Ops đang chạy. Có thể làm composition bằng một phiên
  Claude Code dùng skill `ak-hyperframes` trước, rồi thay bằng model free để so.
- **Ghi vào Issue:** CPU/RAM/kiến trúc/đĩa trống của server; RAM đỉnh khi dựng; thời gian TTS và dựng;
  số request và token của `motion`; số lần sửa; Hermes có trả lời Telegram trong lúc dựng không.
- **Đạt khi:** dựng ≤ 15 phút; RAM đỉnh trong `mem_limit` mà tổng (Hermes 2g + Ops 512m + video-factory)
  không vượt RAM máy; ≤ 2 lần sửa; ≤ 6 request LLM; **Ryan đánh giá đạt so với video mẫu**.
- **Không đạt:**
  - Thiếu RAM → Ryan chọn nâng server hoặc thuê dựng trên cloud container.
  - Model free viết HTML kém → Ryan chọn nạp tiền cho riêng `motion` (xem lại Q1, mốc A.4) hoặc chuyển sang
    preset là chính, LLM chỉ chọn tham số.

## G2 — Giấy phép (Ryan, Vuong hỗ trợ)

- Xác nhận giấy phép bản VieNeu-TTS sẽ dùng (bản 0.5B Apache 2.0; một biến thể 0.3B là CC BY-NC) và thư viện
  animation trong bộ đồ nghề (GSAP hoặc CSS/Anime.js MIT).
- Q8 (Remotion) không còn chặn v1; ghi vào thiết kế mục 11 là "không dùng ở v1, lý do".

## G3 — Q2: chủ đề và Channel Bible (Ryan)

- Q2 đã chốt hướng "kể chuyện lạ có thật" (plan `261110-2211`). Còn lại: điền Channel Bible (plan 2211 phase 00).

## G4 — T008: chọn giọng đọc (Vuong)

- Theo tiêu chí T008, thêm: chạy được trên server không GPU (đo RAM và thời gian sinh 60 giây lời đọc),
  giọng kể chuyện có nhịp và cảm xúc. Tự thu âm chỉ làm mốc so chất lượng.

## Kiểm tra

Mỗi cổng có kết luận trong Issue tương ứng và được Ryan xác nhận. Video thử và media không commit vào repo.
