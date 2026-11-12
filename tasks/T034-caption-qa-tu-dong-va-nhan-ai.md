---
id: T034
title: "Caption từng nền tảng, QA tự động và nhãn AI"
stream: S2
issue: 88
status: xong
wait: [T031, T010]
---
## Mục tiêu và đầu ra
Caption YouTube/Telegram/X bằng vai trò `cheap`; QA bằng code (≤ 60 giây, 9:16, âm thanh, phụ đề, ngưỡng bên thứ ba, clip ≤ 5 giây, nguồn và giấy phép); `containsSyntheticMedia` trong client YouTube (hiện chưa có).

## Tiêu chí nghiệm thu
- [x] Test QA: mỗi luật có ca đạt và trượt (`services/ops/content/test_package_qa.py`: thời lượng, tỷ lệ khung, âm thanh, phụ đề, bên thứ ba, clip, tài nguyên, caption, nhãn AI)
- [x] Test: giọng tổng hợp → payload YouTube có `containsSyntheticMedia: true` (`services/ops/test_youtube_ai_label.py::test_synthetic_voice_sets_true`)
- [x] Test caption với LLM giả; caption X ≤ 280 ký tự (`services/ops/content/test_captions.py`: `test_x_over_280_regenerated_once`, `test_x_still_over_280_is_truncated_cleanly`)
- [x] Không bí mật trong code (CI quét gitleaks đạt)

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-05-captions-qa-labels.md`.

Tiến độ: đã duyệt `xong` theo tiêu chí test (PR #104). Chưa QA trên video thật vì chờ T010; định dạng `report.json` cần đối chiếu lại khi T010 xong, kiểm ở T035 và T036.
