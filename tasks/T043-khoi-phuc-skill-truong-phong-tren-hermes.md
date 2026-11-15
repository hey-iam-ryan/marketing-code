---
id: T043
title: "Khôi phục skill truong-phong trên Hermes: tìm nguyên nhân mount/quét skill và giữ quy tắc trong SOUL"
stream: S1
issue: 201
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
`skills_list` của Hermes không còn `truong-phong` dù repo còn đủ 7 file và compose mount
`../skills/truong-phong` vào `/opt/skills` (`skills.external_dirs`). Tìm nguyên nhân trên server, sửa, và giữ
các ranh giới tuyệt đối trong `SOUL.md` để mất skill không mất quy tắc.

## Tiêu chí nghiệm thu
- [x] `SOUL.md` có đủ ranh giới (allowlist/owner, Brand Guard, cột 🔴) và hướng dẫn khi thiếu skill
- [ ] Người vận hành chạy `ls /opt/skills/truong-phong`, `hermes skills list`, `docker inspect` Mounts và gửi kết quả
- [ ] Nguyên nhân gốc ghi vào Issue; sửa bằng PR (mount, deploy hoặc cấu hình) và `truong-phong` hiện lại trong `skills_list`
- [ ] Đối chiếu `SKILL.md` mục 8 (cron dự phòng của Hermes) với `platform_toolsets` (không bật cron); sửa một bên

## Ghi chú
Phát sinh từ báo cáo của Hermes ngày 2026-11-14. Các việc POC #1/#2, bộ nhớ dài hạn và cron báo cáo cần quyết
định riêng của Giám đốc, chưa nằm trong task này.
