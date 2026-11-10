---
phase: 4
title: "Dispatcher, hai nút duyệt và nối gói vào hàng đợi đăng"
status: pending
owner: devops-king-max
---

# Phase 04 — Dispatcher và duyệt

Chờ phase 01 và T021 (cơ chế nút duyệt trên bot `mkt-ops`). Phase 02, 03 có thể merge sau; Dispatcher
gọi qua giao diện và dùng bản giả để test trước.

## Thiết kế

- **Dispatcher** trong `runner.py` (vòng lặp đã có): mỗi 1–2 phút
  1. đọc thẻ Ready có label nội dung trên `marketing-hq` (GitHub token chỉ quyền Issue của repo đó);
  2. tạo/tiếp tục job trong SQLite với máy trạng thái:

```text
new → text_done → script_review ──✅──> rendering → rendered → packaged → package_review ──✅──> queued
          │ lỗi/hết lượt: giữ trạng thái, báo 🔴, thử lại lần sau          ❌ → rejected (ghi lý do vào thẻ)
```

  3. cập nhật label/bình luận trên thẻ theo trạng thái (Chờ duyệt, Xong, Bị chặn).
- **Duyệt kịch bản (④):** gửi tóm tắt kịch bản + điểm Brand Guard vào topic `#duyệt`, nút ✅/❌. Dùng
  chung handler T021, thêm loại hành động `script`.
- **Duyệt gói (⑩):** gửi video (file) + caption + điểm vào `#duyệt`. ✅ → với mỗi `targets` gọi
  `ops_queue.approve(content_id, account, package_hash, run_at=giờ vàng)`. Chỉ đây mới tạo job đăng.
- Người bấm được: theo luật Ryan chốt ở T021.
- Mỗi bước idempotent: chạy lại job ở bất kỳ trạng thái nào không tạo bản trùng.

## Tiêu chí nghiệm thu

- [ ] Test máy trạng thái: đủ chuyển trạng thái, khởi động lại ở mọi trạng thái không lặp bước đã xong
- [ ] Test: không có đường nào từ `new` tới `queued` mà không qua 2 lần ✅ của người có quyền
- [ ] Test: ❌ ở kịch bản → không dựng; ❌ ở gói → không đăng; lý do ghi lên thẻ
- [ ] Test: file gói đổi sau ✅ → hash lần 2 chặn đăng (từ phase 01)
- [ ] GitHub token mới (nếu có) chỉ tên key trong `ops.env.example`, `docs/credentials.md`
- [ ] Không bí mật trong code hoặc log

## Kiểm tra

Test của `services/ops`, `python3 scripts/check_repo.py`, `git diff --check`, kiểm Compose; sau deploy
`scripts/verify-hermes.sh`.
