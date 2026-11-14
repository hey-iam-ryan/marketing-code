---
id: T008
title: "POC giọng đọc: VieNeu vs Kokoro vs tự thu âm"
stream: S2
issue: 16
status: xong
wait: []
---
## Mục tiêu và đầu ra
So sánh chất lượng giọng đọc tiếng Việt cho Shorts. Đầu ra: bảng so sánh và đề xuất chọn một phương án.

## Tiêu chí nghiệm thu
- [x] Có mẫu âm thanh của từng phương án cùng đoạn văn
- [x] Ghi kết luận và phương án chọn vào Issue
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
Giám đốc tự thu âm ở #13; thẻ này chỉ đánh giá phương án kỹ thuật.

Kit POC: `services/video-factory/voice_poc.py` + `scripts/voice-poc.sh` (chạy trên server bởi Hậu);
mẫu âm thanh và kết luận chờ chạy thật rồi Giám đốc nghe và chốt vào Issue #16.
Kokoro bị loại có chủ đích vì không hỗ trợ tiếng Việt chính thức; tiêu chí "Có mẫu âm thanh
của từng phương án" sẽ đáp ứng bằng VieNeu + tự thu âm, chờ Giám đốc xác nhận.

Kết luận (14/11): chọn **VieNeu-TTS v3 Turbo**. Mẫu là hai video thử T028 dựng trên server bằng giọng VieNeu,
Giám đốc đánh giá đạt; Kokoro loại vì không hỗ trợ tiếng Việt; tự thu âm vẫn là lựa chọn qua #13. Giấy phép
model, tokenizer và giọng preset: Apache-2.0, cho phép dùng thương mại. Chi tiết trên Issue #16.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 2).
