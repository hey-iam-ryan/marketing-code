---
id: T075
title: "[Max] Hẹn giờ đăng YouTube bằng publishAt (bản nhỏ)"
stream: S3
issue: 377
status: dang-lam
wait: [T072]
---
## Mục tiêu và đầu ra
Sau khi Giám đốc duyệt gói, Publisher hẹn giờ qua YouTube `status.publishAt` (private) vào khung 11:30 và 19:30 giờ Việt Nam; tin duyệt ghi giờ đăng; hủy thẻ trước giờ thì video không lên. Không đổi luồng duyệt.

Chi tiết: `plans/261118-0946-english-ui-skills-trends-schedule/phase-05-scheduled-publishing.md`.

## Tiêu chí nghiệm thu
- [ ] Chạy `ak-predict`/`ak-scenario` trước, ca biên thành test (hủy sát giờ, múi giờ, token hết hạn)
- [ ] Không đặt `PUBLISH_SLOTS_VN` thì đăng ngay như cũ
- [ ] Chạy thật 1 video hẹn giờ 20 phút, lên đúng giờ
- [ ] Review hai lớp (OpenCode + Claude Sonnet); để sau: Facebook hẹn giờ, nút đổi giờ, khung 21:00

## Ghi chú
Tuần làm việc 19–25/11/2026 theo `plans/261118-0946-english-ui-skills-trends-schedule/plan.md` (mục "Chia việc 1 tuần" và "Ranh giới file trong tuần").
