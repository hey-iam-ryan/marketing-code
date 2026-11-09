---
phase: 1
title: "Đồng bộ cấu hình còn lệch trước khi deploy"
status: pending
priority: P1
effort: "1h"
dependencies: []
---

# Phase 01: Đồng bộ cấu hình còn lệch trước khi deploy

## Mục tiêu
Sửa các chỗ còn ghi trần 0.5 USD, "máy cá nhân" hoặc "nạp 10 USD" mà PR #33 chưa sửa. Quan trọng nhất là skill mà Hermes đọc khi vận hành, để Hermes không tự cho phép chi tiền trái với Q1.

## Bằng chứng (đã kiểm tra 05/11/2026)
- `skills/truong-phong/phan-quyen.md:17`: "mặc định **0.5 USD**". Đây là luật Hermes đọc trực tiếp nên nghiêm trọng nhất.
- `infra/models.example.yaml:15-16` (`openrouter_credit_usd: 10`, `paid_fallback_usd_per_day: 0.50`) và dòng 36.
- `scripts/deploy.sh:2`: comment "máy cá nhân ở Phase 1–2, Oracle/VPS từ Phase 3".
- `docs/design-phong-marketing-ai.md:292`: "Chọn thêm **1 model trả phí rẻ làm dự phòng**", chưa khớp B3 đã sửa ở #12.

## File sửa
- Modify: `skills/truong-phong/phan-quyen.md`: trần 0 USD/ngày (Q1, #1). Hết free thì dừng và báo 🔴, không tự chuyển sang model trả phí.
- Modify: `infra/models.example.yaml`: Phase 1–4 đặt `paid_fallback_usd_per_day: 0`, `openrouter_credit_usd: 0`, kèm comment trỏ tới ngưỡng ở Phụ lục A.4. Khối `expansion` giữ giá trị đích, thêm ghi chú "chốt lại khi mở rộng".
- Modify: `scripts/deploy.sh`: comment dòng 2 đổi thành "server 24/7 do người vận hành quản lý".
- Modify: `docs/design-phong-marketing-ai.md`: dòng 292 sửa cho khớp B3 (ghi tên model trả phí, chưa bật).

## Các bước
1. `git switch main && git pull --ff-only && git switch -c fix/phase-1-budget-drift`.
2. Sửa 4 file như trên. Ngoài comment, không đổi hành vi code.
3. Chạy các kiểm tra bên dưới. Commit `fix(skills): align Hermes budget rule with zero daily cap`, body nêu Q1 và có `Refs: #1`.
4. Push, mở PR theo `.github/pull_request_template.md`, chờ CI xanh. Skill thay đổi phải qua PR và được Ryan duyệt merge.

## Kiểm tra
- `python3 scripts/check_repo.py` in `✅ OK`.
- `git diff --check` không báo lỗi.
- `bash -n scripts/deploy.sh && shellcheck -S warning scripts/deploy.sh` không báo lỗi.
- `grep -rn --include='*.md' --include='*.yaml' -E '0\.5 USD|0\.50' skills infra docs/design-phong-marketing-ai.md` chỉ còn kết quả trong khối `expansion` có ghi chú.
- CI của PR: "Kiểm tra repo" và "Quét bí mật" đều pass.

## Rollback
Revert merge commit của PR.

## Tiêu chí xong
- [ ] PR đã merge vào `main`, CI xanh.
- [ ] Skill `truong-phong` ghi trần 0 USD/ngày.
