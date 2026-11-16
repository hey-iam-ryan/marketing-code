---
phase: 03
title: "Chuyển thẻ, đổi Variable, archive marketing-hq"
status: done
---

# Phase 03: Chuyển thẻ, đổi Variable, archive `marketing-hq`

Chạy sau khi PR phase 01–02 merge và deploy xanh. Mỗi bước kiểm xong mới sang bước sau.

## Việc

1. **Label đích** trong `marketing-code`: tạo các label đang có ở `marketing-hq` mà `marketing-code` chưa có
   (`nv:strategist`, `nv:trend-scout`, `nv:copywriter-vn`, `nv:copywriter-en`, `nv:social-editor`, `nv:designer`,
   `nv:analyst`, `nv:brand-guard`, `nv:video-factory`) và `loai:noi-dung`.
2. **Chuyển 3 thẻ đang mở** bằng `gh issue transfer <số> hey-iam-ryan/marketing-code -R hey-iam-ryan/marketing-hq`:
   #4 (Einstein, `tt:ready`), #3 (Chữa lành, `tt:inbox`), #1 (Nhật ký thời gian). Ghi số mới. Kiểm từng thẻ còn đủ
   label `tt:*`, `kenh:*`, `nv:*`, rồi thêm `loai:noi-dung`. Thẻ đã đóng ở `marketing-hq`: giữ nguyên (archive giữ lại).
   `marketing-hq` hiện chỉ có đúng 3 Issue #1, #3, #4, tất cả đang mở; chuyển cả 3 nên mọi `content_id` đã dùng
   vẫn còn, và lời hứa trong `services/ops/content/cards.py` (không tái dùng số đã cấp kể cả khi Issue đã đóng)
   vẫn đúng.
3. **Variable**: `DISPATCHER_GITHUB_REPO` và `PLANNER_REPO` = `hey-iam-ryan/marketing-code`.
4. **Token**: Giám đốc tạo `PLANNER_GITHUB_TOKEN` fine-grained, chỉ repo `marketing-code`, **Issues: Read and write**
   (không Contents). Token của Hermes: bỏ quyền trên `marketing-hq`.
5. **Deploy lại**, chạy `bash scripts/check-deploy-config.sh` (không còn ❌) và Server check; Dispatcher log thấy thẻ
   Einstein mới; không có thẻ dev nào bị lấy.
6. **Archive `marketing-hq`** (Giám đốc duyệt bước này): sửa README trỏ sang `marketing-code`, rồi Settings →
   Archive. Không xóa.

## Kiểm tra

- `gh issue list -R hey-iam-ryan/marketing-code --label loai:noi-dung` ra đúng 3 thẻ.
- `gh issue list -R hey-iam-ryan/marketing-hq --state open` rỗng; repo `isArchived=true`.
- Log Dispatcher sau deploy: đọc repo `marketing-code`, chọn đúng thẻ `loai:noi-dung` + `tt:ready`.

## Rollback

Trước bước 6: chuyển thẻ ngược bằng `gh issue transfer`, đặt lại Variable về `marketing-hq`, revert PR.
Sau bước 6: unarchive `marketing-hq` rồi làm như trên.

## Kết quả (2026-11-16)

Thẻ #1, #3, #4 đã chuyển sang `marketing-code` (#268, #269, #270) có `loai:noi-dung`; `DISPATCHER_GITHUB_REPO` và
`PLANNER_REPO` trỏ `hey-iam-ryan/marketing-code`; `PLANNER_GITHUB_TOKEN` đã có; README của `marketing-hq` trỏ sang
`marketing-code` và repo đã được archive (chỉ đọc, không xóa).
