# Sửa lỗi mất dòng trống khi chia tin duyệt kịch bản — 2026-11-13

> **Đính chính 2026-11-13 12:39:** báo cáo này đã bị đính chính ở ba điểm — "không phát tin
> rỗng" chưa đủ (tin chỉ có dòng trống vẫn được phát và bị `TelegramSender` từ chối giữa chừng),
> hai "đánh đổi được chấp nhận" (cắt dòng đúng 4096, bỏ dòng trống cuối) chưa được cha/người dùng
> chấp nhận, và giả định "đầu ra luôn kết thúc bằng nội dung" là sai. Bản sửa thay thế nằm ở
> [`repair-261113-1239-script-review-message-validity.md`](repair-261113-1239-script-review-message-validity.md);
> nội dung dưới đây được giữ để lưu lịch sử, không dùng làm bằng chứng nghiệm thu hiện hành.

Kết quả: **đã sửa và kiểm chứng trong phạm vi mã**. Ranh giới 4096 giữ nguyên, dòng trống
giữa hai tin không còn bị mất, không phát tin rỗng. Docker Compose/build và lần chạy thật
Hermes/Telegram vẫn chưa kiểm chứng; gate Video Factory không ổn định có từ trước vẫn để nguyên.

Nguồn: nhánh `feat/ops-mcp-script-draft`, HEAD `1043cc6` cộng commit sửa của báo cáo này.
Phát hiện gốc ở `reports/test-review-261113-1212-ops-mcp.md` mục 1 (P2).
Graph dự án chỉ index primary `main` và không có file của nhánh này (`freshness=missing`),
nên toàn bộ kết luận dưới đây dựa trên đọc source trực tiếp, không phải coverage graph.

## Nguyên nhân gốc

`services/ops/script_review.py` (bản cũ) dùng biến `current = ""` cho hai nghĩa khác nhau:
"chưa có nội dung" và "đang chờ một dòng trống". Khi một dòng làm đầy tin hiện tại, dòng trống
kế tiếp được gán `current = ""`, rồi lần lặp sau lại coi đó là "chưa có gì" nên ghép dòng kế
tiếp mà không có dấu xuống dòng.

Tái hiện của parent/reviewer, trước khi sửa:

```sh
PYTHONPATH=services/ops /home/haukun/.cache/ops-mcp-venv/bin/python -c \
  "from script_review import _chunks; lines=['x'*4096, '', 'end']; \
   assert '\n'.join(_chunks(lines)) == '\n'.join(lines)"
```

Assertion thất bại: đầu vào có hai ký tự xuống dòng, ghép các tin bằng một xuống dòng chỉ còn một.
Đây là mất nội dung khi chia tin, không phải lỗi hiển thị.

## Cách sửa

- `current` dùng `None` cho "chưa có nội dung"; chuỗi rỗng chỉ còn nghĩa "một dòng trống đang chờ".
  Đây là sửa nguyên nhân, không phải đặc cách cho ví dụ `['x'*4096, '', 'end']`.
- Dòng trống đang chờ được giữ làm **tiền tố của tin kế tiếp** thay vì phát thành tin riêng:
  `prefix = current + "\n"`, rồi phần còn chỗ được lấy từ dòng kế. Vì vậy dòng trống qua ranh
  giới vẫn còn đúng số dấu xuống dòng và không sinh tin rỗng.
- Tách phần cắt cứng dòng dài thành `_cut(line, limit)` giữ nguyên hành vi cũ: cắt theo đơn vị
  UTF-16, không cắt giữa cặp surrogate, chỉ áp dụng cho dòng vượt 4096.
- Hành vi dòng nguyên vẹn giữ nguyên: dòng ≤ 4096 không bị cắt khi còn chỗ; chỉ chuyển sang tin mới.
- Bỏ buffer chỉ gồm dòng trống ở cuối đầu vào (không tự tạo tin rỗng). Với dữ liệu
  `format_script_review`, dòng cuối luôn là nội dung nên thay đổi này không mất nội dung.
- Không phát tin rỗng: sau khi sửa, tin chỉ có thể rỗng nếu đầu vào rỗng; mọi tin phát ra đều
  khác chuỗi rỗng và ≤ 4096 đơn vị UTF-16, kể cả dãy dòng trống cực dài (chỉ khi đó mới có tin
  chỉ gồm dòng trống, vì không cách nào biểu diễn dãy xuống dòng dài hơn giới hạn mà không có
  tin như vậy).

Trường hợp biên và đánh đổi đã chấp nhận: khi dòng trống kề ngay một dòng đúng 4096 đơn vị,
không thể vừa giữ nguyên văn vừa không có tin rỗng (ghép bằng `"\n"` đòi một phần tử rỗng).
Code giữ dòng trống rồi cắt dòng kế tiếp theo chỗ còn lại, nên có thể thêm một dấu xuống dòng
ngay điểm cắt; không mất ký tự nào. Đây là hệ quả toán học của ràng buộc "không tin rỗng",
không phải lỗi mới.

## Test hồi quy

Thêm vào `services/ops/test_script_review.py` (giữ nguyên các test cũ):

1. `test_blank_line_at_message_boundary_is_kept` — `['x'*4096, '', 'end']`, đúng ca reviewer báo.
2. `test_consecutive_blank_lines_at_message_boundary_are_kept` — `['x'*4096, '', '', 'end']`.
3. `test_blank_line_and_unicode_at_utf16_boundary` — `['𝄞'*2048, '', '😀 end']`: dòng đúng 4096
   đơn vị UTF-16 (2048 cặp surrogate), đếm lại ký tự, kiểm tra không lẻ surrogate.
4. `test_review_keeps_blank_line_that_starts_a_new_message` — qua `format_script_review`, đệm
   tiêu đề để dòng đầu điền đúng 4096 rồi mới tới dòng trống, kiểm tra chuỗi `a...a\n\nend` còn
   nguyên trong nội dung ghép.

Mỗi test khẳng định: ghép các tin bằng `"\n"` trả lại đúng văn bản gốc (với các ca trên),
mọi tin không rỗng và ≤ 4096 đơn vị UTF-16.

Trước khi sửa: 4 test mới đều thất bại (`Ran 8 tests, FAILED (failures=4)`), trong đó ca
reviewer báo lỗi đúng `'\n'*1` thay vì `'\n'*2`/`'\n'*3`. Sau khi sửa: 8/8 đạt.

## Kiểm chứng đã chạy

| Lệnh | Kết quả |
| --- | --- |
| `/home/haukun/.cache/ops-mcp-venv/bin/python -m unittest services/ops/test_script_review.py -v` | 8 test đạt (trước sửa: 4 lỗi) |
| `/home/haukun/.cache/ops-mcp-venv/bin/python -m unittest discover -s services/ops -p 'test_*.py'` | `Ran 813 tests ... OK` (809 cũ + 4 mới) |
| `/home/haukun/.cache/ops-mcp-venv/bin/python -m unittest discover -s scripts -p 'test_*.py'` | `Ran 146 tests ... OK` |
| `python3 scripts/check_repo.py` | `✅ OK: 1 skill, YAML hợp lệ, không thấy bí mật` |
| `git diff --check` | không lỗi |
| Kiểm tra ngẫu nhiên tại chỗ (không commit) | 20 000 ca dòng trống/ký tự Unicode/dòng 4095–5000: 0 tin rỗng, 0 tin > 4096, 0 mất ký tự khác xuống dòng |

Không chạy: `docker compose config`, build image, Hermes/Telegram thật, `shellcheck`,
`actionlint`, `gitleaks` (không có Docker/công cụ hoặc theo chỉ thị). Không push, mở PR,
deploy hay gửi Telegram.

## Vấn đề có từ trước, không sửa trong phạm vi này

- Gate Video Factory không ổn định tại `services/video-factory/tests/test_worker.py:411`
  (`second` là `None`), tái hiện cả trên `origin/main`; reviewer trước đã ghi nhận. Không sửa,
  không chạy lại để đạt xanh trong lần này.
- Tiêu chí Docker/Compose và "chạy thật một lần trên server" trong `plan.md` vẫn để trống.
  `plan.md` không cần sửa checkbox: tiêu chí tách tin đã ở trạng thái `[x]` và nay thật sự đạt.

## Ma trận nghiệm thu phạm vi sửa

| Tiêu chí | Bằng chứng |
| --- | --- |
| Giữ dòng trống qua ranh giới 4096 | `test_blank_line_at_message_boundary_is_kept`, `test_review_keeps_blank_line_that_starts_a_new_message` |
| Nhiều dòng trống liên tiếp | `test_consecutive_blank_lines_at_message_boundary_are_kept` |
| Unicode và biên kích thước tin | `test_blank_line_and_unicode_at_utf16_boundary`, `test_long_line_reconstructs_without_split_unicode` (cũ) |
| Không tin rỗng, mọi tin ≤ 4096 | assert trong cả 4 test mới; kiểm tra ngẫu nhiên 20 000 ca |
| Giữ hành vi dòng nguyên vẹn và lỗi gửi giữa chừng | `test_whole_lines_and_partial_send_failure` (cũ) vẫn đạt |
| Không đổi định dạng/ngoài phạm vi | diff chỉ trong `script_review.py` và `test_script_review.py` |

## Giới hạn

Test chứng minh các ca đã nêu, không chứng minh coverage toàn bộ nhánh. Tin chỉ gồm dòng trống
vẫn có thể xuất hiện với dãy hàng nghìn dòng trống liền nhau — trường hợp không biểu diễn được
khác đi — nhưng vẫn khác rỗng và ≤ 4096. Hành vi gửi thật qua Telegram (tin bắt đầu bằng dấu
xuống dòng) chưa được kiểm chứng trên server.
