---
title: Giãn nhịp gọi Wikimedia API và lấy 3 kết quả đối chiếu cho ứng viên RSS
issue: 85
status: in-progress
level: vừa
branch: fix/85-wikipedia-rate-limit
---

# Giãn nhịp gọi Wikimedia API và lấy 3 kết quả đối chiếu cho ứng viên RSS

## Bối cảnh

Lượt chạy thật T030 (run f, ghi ở #85) chỉ ra 2 chuyện vì hai lỗi:

1. **HTTP 429 từ Wikimedia.** User-Agent hiện tại (`content/http.py::USER_AGENT`) không có
   thông tin liên hệ nên Wikimedia xếp vào nhóm *unidentified*: 10 request/phút. Đo thật:
   request thứ 11 trong vòng 1 phút trả 429 (`Retry-After: 49`). Một lượt `stories --limit 10`
   gọi ~13 request Wikimedia (onthisday, featured, random, 10 lần đối chiếu) liên tiếp không
   giãn nhịp, nên Random và đối chiếu của c9/c10 bị 429 và ứng viên mất nguồn thứ hai.
   Không thêm email/URL dự án vào User-Agent (thông tin cá nhân/dự án gửi ra ngoài cần người
   dùng cho phép riêng); sửa bằng cách giãn nhịp và thử lại.
2. **Đối chiếu ứng viên RSS chỉ lấy kết quả tìm kiếm đầu tiên** (`srlimit=1`), thường lạc đề
   nên model chỉ trích được 1 nguồn. Người dùng chọn lấy 3 kết quả.

Tài liệu Wikimedia (mediawiki.org/wiki/Wikimedia_APIs/Rate_limits): client phải tôn trọng
`Retry-After` khi bị 429, nếu không thì chờ ≥5 s và lùi dần; tối đa 3 request đồng thời.

## Outcome

Một lượt chạy thật `python3 -m content stories --limit 10 --top 5` không mất ứng viên nào vì
Wikimedia 429, và ứng viên RSS có tới 3 bài Wikipedia làm nguồn đối chiếu để model chọn.

## Constraints

- Không thêm LLM request, không dependency mới, test không gọi mạng (FakeTransport, `sleep` và
  `clock` giả). Không đổi chữ ký `Transport` (không trả header); không đổi hợp đồng
  `stories --json`.
- Chỉ giãn nhịp request tới Wikimedia API; request LLM và các host khác đi thẳng.
- Không tạo module mới trong `content/` (nếu có thì phải thêm vào dòng COPY của
  `services/ops/Dockerfile`, test `test_mcp_configuration.py` sẽ bắt).

## Non-goals

- Thêm thông tin liên hệ vào User-Agent; gộp nhiều tiêu đề trong một request extlinks;
  song song hoá request; đổi model, prompt hay `parse_scores`; lệnh Telegram (T036).

## Thiết kế

### 1. `content/http.py`: transport giãn nhịp cho Wikimedia API

Thêm `wikimedia_throttled(transport, *, min_interval=WIKIMEDIA_MIN_INTERVAL_SECONDS,
retry_delays=WIKIMEDIA_RETRY_DELAYS_SECONDS, sleep=time.sleep, clock=time.monotonic) -> Transport`.

- Request "Wikimedia API" khi host (chữ thường) là `api.wikimedia.org`, hoặc host kết thúc
  bằng `.wikipedia.org`/`.wikimedia.org` và path là `/w/api.php`. Mọi request khác gọi thẳng
  `transport` gốc, không sleep.
- Với request Wikimedia API: nếu lần gửi trước (của cùng wrapper) cách chưa đủ `min_interval`
  thì `sleep` phần còn thiếu rồi mới gửi. Hằng số `WIKIMEDIA_MIN_INTERVAL_SECONDS = 6.5`
  (dưới 10 request/phút).
- Nếu transport trả status 429: `sleep(retry_delays[i])` rồi gửi lại; hết danh sách thì trả
  nguyên (429, body) để `fetch_bytes` báo lỗi như cũ. `WIKIMEDIA_RETRY_DELAYS_SECONDS = (20.0, 60.0)`.
  Lần gửi lại cũng tính vào nhịp. Các status khác trả ngay, không thử lại.
- Ngoại lệ từ transport gốc lan ra nguyên vẹn (không nuốt, không thử lại).
- Wrapper không in, không log, không giữ header.

### 2. `content/__main__.py`: chỉ bọc transport thật

Trong `main`, khi `transport is None` thì dùng `wikimedia_throttled(default_transport())`.
Transport do test truyền vào giữ nguyên, nên test hiện có không sleep thật.

### 3. `content/corroborate.py`: 3 kết quả tìm kiếm cho ứng viên không phải Wikipedia

- `srlimit="3"`. Mỗi kết quả hợp lệ (dict, `title` là chuỗi không rỗng) thành một `Evidence`
  (URL bài Wikipedia, tiêu đề, snippet ≤300 ký tự). Kết quả không hợp lệ: bỏ qua kết quả đó
  thay vì ném lỗi cả ứng viên (ném `SourceError` chỉ khi `search` không phải list).
- Bộ lọc cuối: với nhánh tìm kiếm, **không** loại các URL trùng host `wikipedia.org` với nhau
  (vẫn loại host trùng với host của ứng viên, URL không an toàn/bị chặn, URL trùng hệt).
  Nhánh extlinks giữ nguyên quy tắc một URL mỗi tên miền.

### 4. Tài liệu

Cập nhật `docs/story-sourcing-runbook.md` (và `services/ops/README.md` nếu có mô tả nguồn đối
chiếu): lượt chạy giãn nhịp Wikimedia ~6,5 s/request nên `--limit 10` mất thêm ~1,5 phút; 429
được thử lại 2 lần; ứng viên RSS có tới 3 bài Wikipedia đối chiếu.

## File được sửa

- `services/ops/content/http.py`, `services/ops/content/__main__.py`,
  `services/ops/content/corroborate.py`
- `services/ops/content/test_http.py` (hoặc file test http hiện có),
  `services/ops/content/test_corroborate.py`, test CLI liên quan nếu cần
- `docs/story-sourcing-runbook.md`, `services/ops/README.md`

## Acceptance criteria

1. Test wrapper (sleep/clock giả): hai request Wikimedia liền nhau → sleep đúng phần còn thiếu
   của 6,5 s; request tới host khác (vd `openrouter.ai`, `opencode.ai`, `example.com/w/api.php`)
   không sleep; 429 rồi 200 → thử lại sau 20 s và trả 200; 429 ba lần → trả 429 sau đúng 2 lần
   thử lại; status 500 không thử lại; ngoại lệ transport lan ra.
2. Test `main` không truyền transport dùng wrapper (vd patch `default_transport`), truyền
   transport thì không bọc.
3. Test đối chiếu: ứng viên RSS với 3 kết quả search → 3 `Evidence` wikipedia.org khác URL,
   có snippet; URL search có `srlimit=3`; một kết quả hỏng bị bỏ qua, các kết quả còn lại giữ.
   Nhánh extlinks vẫn một URL mỗi tên miền.
4. `cd services/ops && python3 -m unittest discover -s . -t . -p 'test_*.py'` đạt;
   `python3 scripts/check_repo.py`, `python3 scripts/roadmap.py check`, `git diff --check` đạt.
5. Master chạy thật lại T030 sau merge: không có cảnh báo 429; kết quả ghi lên #85.

## Rủi ro

- Lượt chạy chậm hơn (~85 s cho 13 request Wikimedia). Chấp nhận; MCP/Telegram chưa gọi
  `stories` (T036 là phase sau).
- Server dùng chung IP với tiến trình khác gọi Wikimedia vẫn có thể bị 429; thử lại 20 s/60 s
  giảm rủi ro này.
