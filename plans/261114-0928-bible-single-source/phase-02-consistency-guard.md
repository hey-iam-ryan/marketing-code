---
phase: 2
title: "Test chặn Bible lệch lại"
status: done
repo: marketing-code
---

# Phase 02: Test chặn lệch

## File

- Mới: `scripts/test_bible_single_source.py` (chạy trong CI qua `python3 -m unittest discover -s scripts`).

## Test

| Test | Thất bại khi |
|---|---|
| Không còn bản thứ hai | Bất kỳ file nào ngoài `plans/` nhắc `marketing-hq/channel-bible` |
| Khung Planner khớp Bible | Mã khung trong từ khóa Planner không có trong mục 6 của Bible, hoặc Bible có khung Planner không có từ khóa |
| Mục định kỳ khớp | Tên/ngày mục định kỳ của Planner khác mục 7 |
| Bible đã chốt | File còn nhãn `(đề xuất)` hoặc trường `<…>` ở mục 1–8 (khớp tiêu chí T027) |

## Kiểm tra

`python3 -m unittest discover -s scripts -p 'test_*.py'` (Python 3.12 nếu máy local là 3.9); `bash scripts/test-pre-push.sh` nếu đụng hook.

## Lý do

Hai bản chắc chắn sẽ lệch nếu chỉ dựa vào người nhớ. Test này biến "một nguồn" thành điều kiện CI: ai thêm lại bản sao hoặc đổi khung ở một nơi sẽ thấy CI đỏ ngay trong PR.
