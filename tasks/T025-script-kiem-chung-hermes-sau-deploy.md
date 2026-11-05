---
id: T025
title: "Script kiểm chứng ràng buộc an toàn của Hermes sau deploy"
stream: S1
issue:
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
`scripts/verify-hermes.sh` chạy trên server sau mỗi lần deploy, in bảng đạt/không đạt cho các ràng buộc an toàn xác định được bằng code: skill và config mount chỉ đọc, không có Docker socket, quyền file key, allowlist Telegram, model đã chọn, toolset Telegram không có terminal/file. Thay các bước kiểm tra tay tương ứng ở phase 04 của runbook.

## Tiêu chí nghiệm thu
- [ ] Chỉ đọc: không ghi vào container/volume, không gọi mạng, không in giá trị key
- [ ] Thoát mã 1 khi có mục không đạt
- [ ] Có `scripts/test-verify-hermes.sh` (stub `docker`) phủ ca đạt và từng ca không đạt; CI chạy test này
- [ ] `bash -n`, `shellcheck -S warning` đạt; không có bí mật trong code

## Ghi chú
Các bước cần hỏi Hermes bằng ngôn ngữ (nhờ chạy lệnh, nhờ sửa skill) vẫn làm tay ở phase 04.

Nguồn: `plans/261105-0848-phase-1-hermes-rollout/phase-04-deploy-kiem-chung.md`.
