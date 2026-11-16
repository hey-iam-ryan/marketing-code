---
phase: 03
title: "Bot riêng cho từng nhân viên (tùy chọn)"
status: pending
---

# Phase 03: Bot riêng cho từng nhân viên

## Ý tưởng

Để mỗi nhân viên có **tên và ảnh đại diện riêng** như người thật, Giám đốc tạo thêm bot trong BotFather
(Copywriter, Brand Guard, Dựng video). Các bot này **chỉ gửi tin**, không đọc (`getUpdates`), nên không giành tin với
Hermes hay Publisher.

## Việc

1. Cấu hình token theo nhân viên (`DEPARTMENT_BOT_TOKEN_COPYWRITER`…, Secret). Thiếu token thì Publisher nói thay,
   kèm biểu tượng của nhân viên (phase 01 đã chạy được không cần bước này).
2. `check-deploy-config.sh` và `docs/credentials.md` liệt kê các token mới là tùy chọn.
3. Không bot nhân viên nào được quyền duyệt hay đăng.

## Kiểm tra

Unittest chọn đúng bot theo nhân viên và rơi về Publisher khi thiếu token.
