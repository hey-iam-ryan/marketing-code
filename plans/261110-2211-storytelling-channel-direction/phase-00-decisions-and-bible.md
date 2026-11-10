---
phase: 0
title: "Ghi quyết định, chính sách hình ảnh và Channel Bible"
status: pending
owner: hey-iam-ryan (Claude soạn nháp)
---

# Phase 00 — Quyết định và Channel Bible

## 1. Cập nhật thiết kế (PR `docs`, Ryan duyệt)

- Mục 11 Q2: ✅ chủ đề "kể chuyện lạ có thật", ngày, link plan này.
- Mục 6.1: thay "ưu tiên loại hình ảnh" và "hạn chế stock ~20%" bằng **chính sách hình ảnh tin tức**:
  - Thứ tự ưu tiên nguồn: public domain / chính phủ → Creative Commons (Wikimedia Commons) → ảnh báo chí,
    press kit có giấy phép → ảnh/clip tin tức theo lập luận sử dụng hợp lý (cần Ryan duyệt từng cái).
  - Nội dung bên thứ ba ≤ **50%** thời lượng (đề xuất), mỗi clip ≤ **5 giây**, luôn có lời kể đè lên.
  - Mỗi cảnh bên thứ ba có biến đổi: crop/zoom, chữ template, khung nhận diện.
  - Không tải tự động từ YouTube, TikTok, Facebook, X.
- Mục 6.3: thêm "kể lại từ nguồn gốc, không dùng video kênh khác làm nguồn"; "không nêu tên người thường,
  không khai thác nạn nhân, trẻ em".

## 2. Channel Bible VN (`templates/channel-bible.md` → bản điền)

Nháp đề xuất để Ryan sửa:

| Mục | Đề xuất |
|---|---|
| Định vị | "Mỗi ngày một chuyện có thật nghe như bịa — kể trong 60 giây." |
| Nhân vật | Người kể tò mò, hóm, hơi châm biếm; xưng "mình – các bạn" |
| Giọng văn | Câu ngắn ≤ 15 từ; 1–2 câu đùa; kết bằng câu chốt bất ngờ |
| Trụ cột | 1. Lừa đảo & tội phạm ngớ ngẩn · 2. Chuyện mạng xã hội · 3. Đổi đời & cảm động · 4. Chính trị, lịch sử kỳ lạ |
| Khung (≥ 5) | `chuyen-la` (hook → bối cảnh → diễn biến → twist → chốt), `cu-lua`, `doi-doi`, `cai-ket-bat-ngo`, `su-that-dang-sau` |
| Mục định kỳ | Ví dụ "Tội phạm ngớ ngẩn nhất tuần" thứ 6 |
| Nhận diện | Màu, font đủ dấu, khung viền và thẻ chữ cố định cho mọi cảnh tin tức |
| Không bao giờ | Bịa tình tiết, chế giễu nạn nhân, nêu tên người thường, giật tít sai nội dung |

Giữ hai chủ đề dự phòng (cho điểm dừng bắt buộc mục 9): Ryan ghi trong #13.

## Tiêu chí nghiệm thu

- [ ] PR thiết kế có ghi rõ quy tắc stock cũ bị thay, lý do, ngưỡng mới; Ryan approve
- [ ] Channel Bible VN không còn trường `<…>` ở mục 1–8
- [ ] `python3 scripts/check_repo.py`, `git diff --check` đạt
