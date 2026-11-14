---
id: T030
title: "Nguồn chuyện, kiểm chứng 2 nguồn và tài nguyên có giấy phép"
stream: S2
issue: 85
status: cho-duyet
wait: [T029]
---
## Mục tiêu và đầu ra
Trong `services/ops/content/`: lấy ứng viên chuyện từ nguồn có API/RSS, chấm bằng vai trò `cheap`, chỉ giữ tình tiết có ≥ 2 nguồn; tài nguyên tự động chỉ từ Wikimedia Commons/public domain; tài nguyên khác do người đặt vào `/packages/<id>/assets/` kèm nguồn, giấy phép.

## Tiêu chí nghiệm thu
- [x] Test: nội dung nguồn chứa chỉ dẫn không đổi định dạng đầu ra (`services/ops/content/test_pipeline.py::test_injected_source_text_cannot_change_output_shape`, `test_scoring.py`)
- [x] Test: tình tiết 1 nguồn bị loại (`test_factcheck.py::test_single_source_is_dropped`)
- [x] Test: danh sách tên miền cấm tải (YouTube, TikTok, Facebook, X) được chặn (`test_domains.py`, `test_assets.py`)
- [ ] Chạy thật: 10 ứng viên → top 5 có ≥ 3 chuyện Giám đốc chấp nhận
- [x] Không bí mật trong code; key mới chỉ ghi tên (CI quét gitleaks đạt)

Nguồn: `plans/261110-2211-storytelling-channel-direction/phase-02-story-and-asset-sourcing.md`.

Tiến độ: đủ bằng chứng về test (PR #101). T030 bổ sung references xác định từ Wikipedia Action API
(tối đa 8 HTTPS/domain đăng ký, 1 request/ứng viên Wikipedia được chọn) và RSS (Jaccard ≥ 0,25,
ít nhất 3 token chung, không thêm request); fact check chỉ nhận URL đã cấp cho ứng viên. Còn lại:
chạy thật 10 ứng viên → top 5 để Giám đốc chọn.
