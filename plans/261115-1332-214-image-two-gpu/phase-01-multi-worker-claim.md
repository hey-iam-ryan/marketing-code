---
phase: 1
title: "Claim nguyên tử cho nhiều worker image"
status: completed
---

# Phase 01 — Claim nguyên tử cho nhiều worker image

## Bối cảnh

`protocol.acquire_inprogress` (`services/video-factory/protocol.py:160`) giả định mỗi loại worker chỉ có một
tiến trình: marker cũ bị coi là stale và xoá. Hai worker image (GPU0, GPU1) sẽ cướp việc của nhau. Video Factory
(`services/video-factory/worker.py:346`, `:564`) vẫn dùng hàm cũ; **không đổi hành vi hàm cũ**.

## File được sửa

- `services/video-factory/protocol.py`: thêm hàm mới, không sửa `acquire_inprogress`.
- `services/image-factory/worker.py`
- `services/image-factory/tests/test_worker.py` (và test protocol hiện có nếu cần).

## Yêu cầu

1. `claim_inprogress(directory, name, owner, stale_after_s) -> (marker, resumed) | None`:
   - Tạo marker bằng `os.open(O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW)`, nội dung JSON `{"owner", "pid"}`.
   - Marker đã tồn tại: là thư mục hoặc symlink → `UnsafePathError` (như hàm cũ). Chủ marker trùng `owner`
     (worker tự khởi động lại) hoặc `mtime` cũ hơn `stale_after_s` → xoá rồi thử tạo lại **một lần**, trả
     `resumed=True`. Ngược lại trả `None` (worker khác đang làm).
   - Đọc marker hỏng (JSON lỗi) → coi như chủ khác; chỉ lấy lại khi quá hạn.
2. `touch_inprogress(marker)`: cập nhật mtime (heartbeat); `release_inprogress` chỉ xoá khi chủ marker vẫn là
   `owner` của mình (thêm tham số tùy chọn, giữ tương thích chữ ký cũ cho Video Factory).
3. Worker image:
   - `owner` lấy từ `IMAGE_WORKER_ID` (mặc định `socket.gethostname()`), `stale_after_s` từ
     `IMAGE_CLAIM_STALE_SECONDS` (mặc định 900).
   - `run_once` thử lần lượt các gói pending; gói bị worker khác giữ thì bỏ qua sang gói sau, hết gói thì `idle`.
   - **Sau khi giữ marker, kiểm lại gói còn pending** (worker kia có thể vừa ghi `images.done`); hết pending thì
     nhả marker, không làm lại.
   - Heartbeat sau mỗi hình.
   - `images.json` thêm `worker_id`.

## Tiêu chí nghiệm thu

- Test: hai `ImageWorker` (owner khác nhau, bộ tạo hình giả) trên cùng thư mục, một yêu cầu → chỉ một lần sinh
  hình; worker B bỏ qua gói A đang giữ và nhận gói kế tiếp; marker quá hạn → B nhận lại; cùng owner khởi động lại
  → nhận lại ngay; gói đã `images.done` sau khi claim → không sinh lại.
- Test cũ của Video Factory và Ops vẫn đạt.

## Kiểm tra

```sh
python3 -m unittest discover -s services/image-factory -p 'test_*.py'
python3 -m unittest discover -s services/video-factory -p 'test_*.py'
python3 -m unittest discover -s services/ops -p 'test_*.py'
```
