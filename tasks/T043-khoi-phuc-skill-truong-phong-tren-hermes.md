---
id: T043
title: "Khôi phục skill truong-phong trên Hermes: tìm nguyên nhân mount/quét skill và giữ quy tắc trong SOUL"
stream: S1
issue: 201
status: xong
wait: []
---
## Mục tiêu và đầu ra
`skills_list` của Hermes không còn `truong-phong` dù repo còn đủ 7 file và compose mount
`../skills/truong-phong` vào `/opt/skills` (`skills.external_dirs`). Tìm nguyên nhân trên server, sửa, và giữ
các ranh giới tuyệt đối trong `SOUL.md` để mất skill không mất quy tắc.

## Tiêu chí nghiệm thu
- [x] `SOUL.md` có đủ ranh giới (allowlist/owner, Brand Guard, cột 🔴) và hướng dẫn khi thiếu skill
- [x] Người vận hành chạy `ls /opt/skills/truong-phong`, `hermes skills list`, `docker inspect` Mounts và gửi kết quả
  (15/11, workflow Server check `hermes-skills`: `/opt/skills/truong-phong` rỗng, số liên kết 0; CLI không có `truong-phong`)
- [x] Nguyên nhân gốc ghi vào Issue; sửa bằng PR (mount, deploy hoặc cấu hình) và `truong-phong` hiện lại trong `skills_list`
  (nguyên nhân: mount qua symlink `current` chỉ phân giải lúc tạo container; `up -d` không tạo lại hermes; release cũ bị xoá
  theo `KEEP=5` nên thư mục mount rỗng. Sửa: `deploy.sh` dùng `--force-recreate` (#250); sau deploy `f0f9e35` (15/11),
  kiểm tra `hermes-skills` thấy đủ 7 file và `hermes skills list` có `truong-phong` external, enabled — comment trên #201)
- [x] Đối chiếu `SKILL.md` mục 8 (cron dự phòng của Hermes) với `platform_toolsets` (không bật cron); sửa một bên
  (bỏ cron dự phòng khỏi `SKILL.md`: Hermes không có cron, việc định kỳ thuộc Ops; thiếu báo cáo sáng thì nhắn Giám đốc)

## Ghi chú
Phát sinh từ báo cáo của Hermes ngày 2026-11-14. Các việc POC #1/#2, bộ nhớ dài hạn và cron báo cáo cần quyết
định riêng của Giám đốc, chưa nằm trong task này.
