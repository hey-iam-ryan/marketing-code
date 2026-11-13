---
id: T008
title: "POC giọng đọc: VieNeu vs Kokoro vs tự thu âm"
stream: S2
issue: 16
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
So sánh chất lượng giọng đọc tiếng Việt cho Shorts. Đầu ra: bảng so sánh và đề xuất chọn một phương án.

## Tiêu chí nghiệm thu
- [ ] Có mẫu âm thanh của từng phương án cùng đoạn văn
- [ ] Ghi kết luận và phương án chọn vào Issue
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
Giám đốc tự thu âm ở #13; thẻ này chỉ đánh giá phương án kỹ thuật.

Kit POC: `services/video-factory/voice_poc.py` + `scripts/voice-poc.sh` (chạy trên server bởi Hậu);
mẫu âm thanh và kết luận chờ chạy thật rồi Giám đốc nghe và chốt vào Issue #16.
Kokoro bị loại có chủ đích vì không hỗ trợ tiếng Việt chính thức; tiêu chí "Có mẫu âm thanh
của từng phương án" sẽ đáp ứng bằng VieNeu + tự thu âm, chờ Giám đốc xác nhận.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 2).
