---
id: T034
title: "Caption từng nền tảng, QA tự động và nhãn AI"
stream: S2
issue: 88
status: cho-duyet
wait: [T031, T010]
---
## Mục tiêu và đầu ra
Caption YouTube/Telegram/X bằng vai trò `cheap`; QA bằng code (≤ 60 giây, 9:16, âm thanh, phụ đề, ngưỡng bên thứ ba, clip ≤ 5 giây, nguồn và giấy phép); `containsSyntheticMedia` trong client YouTube (hiện chưa có).

## Tiêu chí nghiệm thu
- [ ] Test QA: mỗi luật có ca đạt và trượt
- [ ] Test: giọng tổng hợp → payload YouTube có `containsSyntheticMedia: true`
- [ ] Test caption với LLM giả; caption X ≤ 280 ký tự
- [ ] Không bí mật trong code

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-05-captions-qa-labels.md`.
