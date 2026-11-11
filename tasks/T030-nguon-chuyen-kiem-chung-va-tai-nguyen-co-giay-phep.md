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
- [ ] Test: nội dung nguồn chứa chỉ dẫn không đổi định dạng đầu ra
- [ ] Test: tình tiết 1 nguồn bị loại
- [ ] Test: danh sách tên miền cấm tải (YouTube, TikTok, Facebook, X) được chặn
- [ ] Chạy thật: 10 ứng viên → top 5 có ≥ 3 chuyện Giám đốc chấp nhận
- [ ] Không bí mật trong code; key mới chỉ ghi tên

Nguồn: `plans/261110-2211-storytelling-channel-direction/phase-02-story-and-asset-sourcing.md`.
