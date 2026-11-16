---
id: T061
title: "[Hậu] Dọn lỗi nhỏ của mục Việc dev trong báo cáo sáng"
stream: S4
status: ready
wait: []
---
## Mục tiêu và đầu ra
Ba điểm review của PR #262 trong `services/ops/dev_progress.py`.

## Tiêu chí nghiệm thu
- [ ] Bỏ qua file không phải file thường (FIFO, thiết bị) trong `tasks/`
- [ ] Sắp xếp mã task theo số (T999 trước T1000)
- [ ] Test cho symlink và file lớn hơn 256 KB

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
