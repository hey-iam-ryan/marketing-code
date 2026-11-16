---
id: T057
title: "[Vuong] Bot riêng cho từng nhân viên (tùy chọn)"
stream: S4
issue: 288
status: inbox
wait: [T054]
---
## Mục tiêu và đầu ra
Mỗi nhân viên có bot riêng (tên, ảnh) chỉ gửi tin, không đọc. Thiếu token thì Publisher nói thay kèm biểu tượng. Chi tiết: `phase-03-persona-bots.md`.

## Tiêu chí nghiệm thu
- [ ] Token theo nhân viên là Secret tùy chọn; `check-deploy-config.sh` và `docs/credentials.md` liệt kê
- [ ] Không bot nhân viên nào gọi `getUpdates`, duyệt hay đăng; test chọn bot và rơi về Publisher

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
