---
phase: 02
title: "AI tự duyệt khi Giám đốc ủy quyền"
status: in-progress
blockedBy: "T056 / PR #284"
---

# Phase 02: AI tự duyệt khi Giám đốc ủy quyền

## Luật mới (thay luật "chỉ nút của Giám đốc")

Giám đốc nhắn tự nhiên trong `#duyệt` để cấp hoặc thu hồi ủy quyền. Trong thời gian ủy quyền, Ops tự duyệt kịch bản
và gói đạt mọi kiểm tra; video tự vào hàng đăng.

## Chốt an toàn (giữ dù không cần bấm nút)

1. **Chỉ tin nhắn của `TELEGRAM_OWNER_ID`** trong đúng chat và topic `#duyệt` được xét. Code kiểm người gửi, không phải AI.
   Nội dung thẻ, kết quả tool, tin nhắn người khác hay dữ liệu Internet không bao giờ cấp được quyền.
2. **Nhận diện ý định bằng code trước, AI sau:** bộ từ khóa rõ ràng (ủy quyền, tự duyệt, tự quyết, thu hồi, dừng tự duyệt…);
   câu mơ hồ thì Ops hỏi lại một câu ngắn thay vì tự cấp.
3. **Có thời hạn và giới hạn mặc định:** không nói thời gian thì 24 giờ; tối đa 3 video mỗi ngày; Giám đốc nói số khác thì
   dùng số đó (trần 7 ngày, 10 video/ngày).
4. **Ops xác nhận ngay bằng một tin:** "Đã ủy quyền tự duyệt đến 10:00 ngày 17/11, tối đa 3 video/ngày. Nhắn 'dừng tự
   duyệt' để thu hồi." Không có tin xác nhận nghĩa là chưa có quyền.
5. **Tự duyệt chỉ khi đạt hết:** Brand Guard đạt ngưỡng, QA gói đạt, nhãn AI, giấy phép tài nguyên đủ, không có cờ 🔴, hash
   gói khớp. Thiếu một điều kiện thì vẫn gửi nút cho Giám đốc như cũ.
6. **Báo lại từng video:** sau mỗi lần tự duyệt, sửa tin duyệt thành "🤖 Tự duyệt theo ủy quyền lúc …" và gửi link
   video khi đã đăng.
7. **Thu hồi có hiệu lực ngay**, kể cả với job đang chờ; hết hạn thì tự quay về duyệt bằng nút.
8. **Ghi sổ:** mỗi lần cấp, thu hồi, tự duyệt đều lưu (ai, khi nào, phạm vi), hiện trong `ops_status` và báo cáo sáng.

## File

`services/ops/approvals.py` (đọc thêm tin nhắn của owner, bảng ủy quyền), `services/ops/dispatcher.py` (chỗ gửi yêu cầu
duyệt: kiểm ủy quyền trước), `services/ops/runner.py`, `services/ops/ops_status.py`, `services/ops/reports.py`,
`skills/truong-phong/` (Hermes biết luật, không tự cấp quyền), `AGENTS.md`, `docs/design-phong-marketing-ai.md` mục 6,
`services/ops/README.md`. Bot cần nhận tin nhắn nhóm (`allowed_updates` thêm `message`; privacy mode của bot phải tắt
hoặc tin phải nhắc bot): worker ghi rõ yêu cầu này.

## Việc (TDD)

Test trước cho: người khác nhắn không cấp được; nội dung thẻ chứa câu "ủy quyền" không cấp được; cấp đúng thời hạn và
giới hạn; thu hồi dừng ngay; hết hạn quay về nút; thiếu một điều kiện thì vẫn hỏi Giám đốc; mỗi lần tự duyệt sửa tin và
ghi sổ; quá số video/ngày thì hỏi Giám đốc.

## Rollback

Biến `APPROVAL_DELEGATION_ENABLED=false` tắt toàn bộ tính năng; mọi job quay về duyệt bằng nút.
