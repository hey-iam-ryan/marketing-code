---
id: T005
title: "POC: Claude Code / Codex chạy qua GitHub tốn gì, có hợp điều khoản gói cá nhân không (Q10)"
stream: S1
issue: 7
status: xong
wait: []
---
## Mục tiêu và đầu ra
Kiểm chứng `@claude` và `@codex` chạy qua GitHub tốn gì và có hợp điều khoản gói cá nhân không (Q10).

## Tiêu chí nghiệm thu
- [x] ~~Thử `@claude` và `@codex` trên một Issue test; ghi cần API key hay token gói~~ → bỏ: không cần cho luồng sản xuất video (quyết định của Giám đốc ngày 2026-11-15)
- [x] ~~Ghi số phút Actions và chi phí cho một lần chạy~~ → bỏ: không cần cho luồng sản xuất video (quyết định của Giám đốc ngày 2026-11-15)
- [x] ~~Ghi kết luận về điều khoản gói cá nhân, kèm link nguồn~~ → bỏ: không cần cho luồng sản xuất video (quyết định của Giám đốc ngày 2026-11-15)
- [x] ~~Kết luận "dùng / không dùng / dự phòng giao trên máy" trong Issue #7~~ → bỏ: không cần cho luồng sản xuất video (quyết định của Giám đốc ngày 2026-11-15)

## Ghi chú
Cần Giám đốc cài GitHub App (A6b trong #13, quyền admin).

**D8 (Giám đốc, 2026-11-13): đóng tạm POC này.** Việc điều phối coding agent đang chạy
trên máy qua Orca (worker OpenCode, reviewer thứ hai là Kiro), không cần agent chạy trên
GitHub CI. Mở lại nếu cần chạy agent không phụ thuộc máy cá nhân. Task giữ `bi-chan` (tạm
hoãn, mở lại được) chứ không `xong`: các tiêu chí POC chưa nghiệm thu và `xong` sẽ đóng
Issue #7 bằng `Closes`, trong khi D8 muốn mở lại khi cần. Issue #7 vẫn mở với label
`tt:bi-chan`, cùng cách xử lý T015.

Nguồn: `plans/261110-2156-assign-remaining-tasks/phase-04-tranhau2005-hermes.md`.
