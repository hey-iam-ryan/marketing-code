# T027 — 3 kịch bản thử cho Channel Bible v1.0

Bộ thử cho tiêu chí còn lại của Issue #82: 3 kịch bản qua `scene_script.py check`,
sau đó chấm Brand Guard thật trên server và đạt >= 4 cho ít nhất 2/3.

## Ba chuyện và khung

| # | Chuyện | Khung | Trụ cột | Nguồn (tên miền) |
|---|---|---|---|---|
| 1 | Vụ cướp ngân hàng với nước chanh trên mặt (Pittsburgh, 1995) | `cu-lua` | Lừa đảo và tội phạm ngớ ngẩn | `en.wikipedia.org`, `archive.nytimes.com` |
| 2 | Xử lý cá hồi trong tình huống đáng ngờ là phạm luật (Salmon Act 1986) | `chuyen-la` | Chính trị và lịch sử kỳ lạ | `en.wikipedia.org`, `atterburypayne.co.uk` |
| 3 | Chuyến bay Air Canada 143 hết nhiên liệu, hạ cánh xuống đường đua (1983) | `cai-ket-bat-ngo` | Chính trị và lịch sử kỳ lạ | `en.wikipedia.org`, `cbc.ca` |

Không nêu tên người thường, nạn nhân hay trẻ em. Mỗi tình tiết trong brief và
`video.facts` có 2 nguồn khác tên miền; chỉ dùng URL đã mở và đối chiếu trong phiên làm việc.

## Kết quả kiểm tra tại chỗ

```text
python3 scripts/scene_script.py check plans/261113-1654-t027-test-scripts/script-1.yaml  -> 0 (51 giây)
python3 scripts/scene_script.py check plans/261113-1654-t027-test-scripts/script-2.yaml  -> 0 (51 giây)
python3 scripts/scene_script.py check plans/261113-1654-t027-test-scripts/script-3.yaml  -> 0 (52 giây)
python3 scripts/brand_guard.py prompt <script> --bible templates/channel-bible.vn.md     -> 0 (dựng prompt, không gửi)
```

Cả 3 chỉ có cảnh báo `BG-HISTORY` vì chưa truyền `--history`; không có lỗi.

## Lệnh chấm Brand Guard thật trên server

Không cần SSH: chạy workflow **Server check** (tab Actions) với `check` = `brand-guard` và
`issue` = `82`. Workflow chạy 3 brief dưới đây trong container `ops` (gói ghi vào thư mục tạm, không
vào kho gói) và comment bảng điểm lên Issue #82. Chạy tay trên server thì dùng lệnh sau.

Chạy từng brief, thay `<n>` bằng 1, 2, 3 và `<thư mục gói ngoài repo>` bằng kho gói trên server:

```sh
cd services/ops
python3 -m content.run_text \
  --card ../../plans/261113-1654-t027-test-scripts/brief-<n>.yaml \
  --bible ../../templates/channel-bible.vn.md \
  --out <thư mục gói ngoài repo>
```

- Điểm đọc ở `report.json` của gói (`brand_guard.score`) và `manifest.json`
  (`brand_guard.score`); dòng cuối trên màn hình cũng ghi `Brand Guard: x/5 (ngưỡng 4)`.
- Mỗi brief dùng khoảng 8 lượt model free (writer-vn tối đa 4, reviewer tối đa 4).
  Ba brief khoảng 24 lượt, nằm trong hạn mức 50 lượt/ngày.
- Dán điểm của 3 gói vào Issue #82. Tiêu chí đạt khi **ít nhất 2/3 gói đạt >= 4**.
  Đây là điểm của kịch bản do dây chuyền sinh từ brief, không phải điểm của 3 kịch bản viết tay ở trên.
