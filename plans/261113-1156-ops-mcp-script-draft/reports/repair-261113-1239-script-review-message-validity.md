# Sửa tiếp: tin duyệt kịch bản phải là chữ Telegram hợp lệ — 2026-11-13

Kết quả: **đã sửa và kiểm chứng trong phạm vi mã**. Giữ nguyên các ca dòng trống thường đã sửa ở
`a681ae5`, giữ giới hạn 4096 UTF-16 và hành vi dòng nguyên vẹn; đầu vào không biểu diễn được thì
bị **từ chối trước khi gửi** thay vì âm thầm đổi nội dung hoặc phát tin chỉ có khoảng trắng.
Docker Compose/build và lần chạy thật Hermes/Telegram vẫn chưa kiểm chứng; gate Video Factory
không ổn định có từ trước vẫn để nguyên.

Nguồn: nhánh `feat/ops-mcp-script-draft`, từ `a681ae5` cộng commit của báo cáo này. Báo cáo này
đính chính và thay thế các tuyên bố tương ứng trong
`reports/repair-261113-1229-script-review-blank-lines.md`; báo cáo review trước
(`reports/test-review-261113-1212-ops-mcp.md`) được giữ nguyên. Graph dự án chỉ index primary
`main`; file của nhánh này có `freshness=missing`, nên kết luận dựa trên source đọc trực tiếp tại
commit trên, không phải coverage graph.

## Đính chính báo cáo trước

1. **Sai: "không phát tin rỗng".** Bản sửa `a681ae5` chỉ loại bỏ tin là chuỗi `""`; tin chỉ gồm
   dòng trống vẫn được phát. Tái hiện: dòng đầu điền đúng 4096 đơn vị rồi tới 4097 dòng trống và
   `end` cho ra các tin dài `[4096, 4096, 3]`; tin giữa chỉ có ký tự xuống dòng. Đoạn đường ống
   này còn tệ hơn "tin rỗng": `TelegramSender.send` từ chối `not text.strip()` bằng
   `ValueError('text không được rỗng')` tại `services/ops/telegram_channel.py:254` **trước khi**
   gọi transport, nên `send_script_review` sẽ gửi tin đầu rồi dừng giữa chừng trên một lỗi định
   dạng có thể phát hiện cục bộ. "Chuỗi khác rỗng" không đồng nghĩa "chữ Telegram hợp lệ".
2. **Sai: các đánh đổi được coi là đã chấp nhận.** `_chunks(['x'*4096, '', 'y'*4096])` cắt dòng
   đúng 4096 thành 4095+1 và thêm dấu xuống dòng khi ghép lại; `_chunks(['x'*4096, ''])` bỏ dòng
   trống cuối. Cha/người dùng chưa chấp nhận việc đổi văn bản kịch bản hoặc phá quy tắc dòng
   nguyên vẹn, nên hai hành vi này bị thay bằng từ chối có kiểm soát.
3. **Sai: "format_script_review luôn kết thúc bằng nội dung".** Các trường là tùy chọn
   (`add()` bỏ qua giá trị rỗng) và tiêu đề/lời đọc có thể kết thúc bằng ký tự xuống dòng, nên
   dòng cuối có thể là dòng trống. Ghi chú "kiểm tra ngẫu nhiên" trước đây cũng bỏ qua khác biệt
   về dấu xuống dòng, nên không chứng minh bảo toàn nguyên văn.

## Nguyên nhân và cách sửa

- Hợp đồng mỗi tin nay là: `message.strip()` khác rỗng **và** `utf16_length(message) <= 4096`.
  `_checked(messages)` thực thi hợp đồng này trên **toàn bộ** danh sách trước khi trả về; đây là
  điểm kiểm tra của `format_script_review`, không phải kiểm tra rải rác trong vòng gửi.
- `_chunks` vẫn giữ `None` cho "chưa có nội dung" và `""` cho "dòng trống đang chờ" như bản sửa
  trước, nên các ca dòng trống thường vẫn qua ranh giới tin mà không mất dấu xuống dòng.
- Chỗ thật sự không biểu diễn được thì ném `ScriptReviewFormatError` (lớp con `ValueError`), thông
  điệp ngắn, không chứa nội dung kịch bản: *"Bản nháp có dòng trống sát giới hạn 4096, không chia
  được thành tin hợp lệ"*. Ba trường hợp:
  1. buffer đang chờ chỉ có dòng trống/khoảng trắng mà dòng kế tiếp không ghép vừa (phải cắt một
     dòng ≤ 4096 hoặc phát tin chỉ có khoảng trắng);
  2. dãy dòng trống tự nó vượt quá 4096 đơn vị;
  3. dòng trống (hoặc phần còn lại chỉ có khoảng trắng) ở cuối đầu vào không còn chỗ để ghép.
- Nhánh cắt cứng dòng > 4096 giữ nguyên hành vi đã nghiệm thu; chỉ thêm điều kiện phần đầu cắt ra
  phải có ký tự không phải khoảng trắng, nếu không thì từ chối thay vì gửi tin vô nghĩa.
- `send_script_review` chuẩn bị và kiểm tra **toàn bộ** danh sách tin trước vòng gửi, nên lỗi định
  dạng dự đoán trước không bao giờ gửi dở kịch bản. Lỗi transport thật vẫn được báo kèm số tin đã
  gửi như cũ (`Gửi Telegram thất bại sau N tin`), và không lộ nội dung ngoại lệ gốc.
- Không đổi `telegram_channel.py`, `script_drafts.py`, định dạng tin, hay đường gửi. Ở tầng MCP,
  `script_drafts._send` vốn bắt `Exception` và trả `DraftError("Kịch bản hoặc báo cáo không hợp
  lệ")`, nên lỗi mới cũng được làm sạch như các lỗi định dạng khác.

### Ranh giới: giữ hay từ chối

| Đầu vào | Hành vi |
| --- | --- |
| Dòng trống thường qua ranh giới (`['x'*4096, '', 'end']`, nhiều dòng trống liền) | Giữ nguyên, ghép `"\n"` trả lại đúng văn bản gốc |
| Dòng trống rồi dòng 4095 đơn vị | Giữ nguyên, một tin đúng 4096 |
| Dòng trống rồi dòng đúng 4096 đơn vị | Từ chối trước khi gửi (không cắt dòng ≤ 4096) |
| Dòng trống cuối sát ranh giới (`['x'*4096, '']`) | Từ chối (không bỏ dòng trống, không phát tin trống) |
| Dãy 4097 dòng trống | Từ chối (không phát tin chỉ có xuống dòng) |
| Dòng > 4096 đơn vị | Cắt cứng theo UTF-16 như cũ; không cắt giữa cặp surrogate |
| Dòng > 4096 chỉ toàn khoảng trắng | Từ chối (mọi mảnh đều là tin không hợp lệ) |

Từ chối là đường dự phòng cho đầu vào không biểu diễn được, không phải chuẩn hóa dòng trống
thường; các ca thường vẫn giữ nguyên văn.

## Test

Thêm 6 test vào `services/ops/test_script_review.py` (tổng 14 test trong file):

1. `test_blank_run_longer_than_a_message_is_rejected_before_sending` — đúng ca `[4096, 4096, 3]`
   của reviewer: `format_script_review` ném lỗi, `send_script_review` ném lỗi với **0** lần gọi
   `send`, thông điệp lỗi không chứa nội dung kịch bản.
2. `test_blank_before_full_line_is_rejected_not_split` — `['x'*4096, '', 'y'*4096]` từ chối thay
   vì cắt dòng 4096; bản format cũng từ chối.
3. `test_trailing_blank_line_at_boundary_is_rejected_not_dropped` — `['x'*4096, '']` từ chối thay
   vì bỏ dòng trống.
4. `test_blank_before_almost_full_line_is_kept` — `['x'*4096, '', 'y'*4095]` vẫn giữ nguyên văn;
   chứng minh không từ chối tràn lan.
5. `test_all_messages_pass_telegram_sender_validation` — dựng bản nháp có dòng trống và lời đọc
   dài, gửi từng tin qua `TelegramSender` thật với transport giả; mọi tin qua `not text.strip()`
   và giới hạn 4096, transport nhận đủ số tin.
6. `test_whitespace_only_text_is_not_valid_telegram_text` — ghi lại quy tắc thật của sender:
   `'\n'*10` bị `ValueError('text không được rỗng')`, transport không được gọi.

Bốn test hồi quy của bản sửa trước và test dòng dài Unicode vẫn đạt, không nới lỏng kỳ vọng nào.
Bằng chứng hỏng-trước/đạt-sau: khi mới thêm lớp lỗi (chưa sửa thuật toán) trên `a681ae5`, ba test
1–3 thất bại (`Ran 14 tests, FAILED (failures=3)`); sau khi sửa, 14/14 đạt. Test 4–6 là test hợp
đồng, đạt trước và sau.

## Kiểm chứng đã chạy

| Lệnh | Kết quả |
| --- | --- |
| `/home/haukun/.cache/ops-mcp-venv/bin/python -m unittest services/ops/test_script_review.py` | 14 test đạt (trước sửa thuật toán: 3 lỗi mới) |
| `/home/haukun/.cache/ops-mcp-venv/bin/python -m unittest discover -s services/ops -p 'test_*.py'` | `Ran 819 tests ... OK` |
| `python3 scripts/check_repo.py` | `✅ OK: 1 skill, YAML hợp lệ, không thấy bí mật` |
| `git diff --check` | không lỗi |
| Bộ `scripts` (146 test) | Dùng lại kết quả đạt trước đó; lần sửa này không chạm `scripts/` hay module dùng chung |

Không chạy Docker Compose/build, `shellcheck`, `actionlint`, `gitleaks`, Hermes/Telegram thật.
Không gọi LLM/API trả phí, không gửi Telegram thật, không push/PR/deploy/merge.

## Vấn đề có từ trước, không sửa trong phạm vi này

- Gate Video Factory không ổn định tại `services/video-factory/tests/test_worker.py:411`
  (`second` là `None`), tái hiện cả trên `origin/main`; không sửa và không chạy lại để đạt xanh.
- Docker/Compose và "chạy thật một lần trên server" trong `plan.md` vẫn để trống; toàn bộ feature
  chưa được coi là deploy hoặc nghiệm thu đầy đủ. `plan.md` không cần sửa checkbox: tiêu chí tách
  tin đã `[x]` và vẫn đúng, các tiêu chí Docker/chạy thật vẫn chưa có bằng chứng.

## Giới hạn

- Từ chối là thay đổi hành vi cho nhóm đầu vào hiếm (dòng trống sát dòng đúng 4096, dãy dòng
  trống dài hơn một tin, dòng trống cuối sát ranh giới). Báo cáo này coi đó là hành vi đúng theo
  yêu cầu, không phải lỗi; chưa có quyết định sản phẩm nào cho việc cắt/nối các ca đó.
- Test chứng minh các hợp đồng đã nêu, không chứng minh coverage toàn bộ nhánh.
- Tin bắt đầu bằng dấu xuống dòng (dòng trống đi kèm tin kế tiếp) hợp lệ với `TelegramSender`,
  nhưng cách Telegram hiển thị thực tế chưa được kiểm chứng trên server.
