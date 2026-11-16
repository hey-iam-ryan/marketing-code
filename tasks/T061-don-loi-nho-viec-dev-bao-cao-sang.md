---
id: T061
title: "[Hậu] Dọn lỗi nhỏ của mục Việc dev trong báo cáo sáng"
stream: S4
issue: 292
status: xong
wait: []
---
## Mục tiêu và đầu ra
Ba điểm review của PR #262 trong `services/ops/dev_progress.py`.

## Tiêu chí nghiệm thu
- [x] Bỏ qua file không phải file thường (FIFO, thiết bị) trong `tasks/`
- [x] Sắp xếp mã task theo số (T999 trước T1000)
- [x] Test cho symlink và file lớn hơn 256 KB

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
