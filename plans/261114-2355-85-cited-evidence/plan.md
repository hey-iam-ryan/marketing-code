---
title: Đưa câu trích và tiêu đề tham chiếu Wikipedia, đối chiếu chéo tin RSS giữa các báo
issue: 85
status: in-progress
level: vừa
branch: fix/85-cited-evidence
---

# Đưa câu trích và tiêu đề tham chiếu Wikipedia, đối chiếu chéo tin RSS giữa các báo

## Bối cảnh

Lượt chạy thật g (sau PR #210, ghi ở #85) hết lỗi 429 nhưng chỉ có 2/5 chuyện đạt. Chẩn đoán
cùng cấu hình: model không trích URL nào ngoài danh sách được phép, nhưng 8/10 ứng viên chỉ có
tình tiết 1 nguồn vì:

1. **Ứng viên Wikipedia** nhận 1–8 URL từ `prop=extlinks` nhưng không có tiêu đề hay câu trích
   (`Evidence(url, "", "")`). Model không biết URL nào hỗ trợ tình tiết nào nên chỉ trích
   wikipedia.org.
2. **Ứng viên RSS** chỉ có kết quả tìm kiếm Wikipedia theo tiêu đề tin. Tin mới chưa có bài
   Wikipedia nên kết quả lạc đề, trong khi các feed khác (BBC, Guardian, NPR) thường đưa cùng
   sự kiện.

Người dùng chọn sửa cả hai hướng.

## Outcome

Một lượt chạy thật `python3 -m content stories --limit 10 --top 5` có ≥5 chuyện đạt quy tắc
≥2 nguồn khác tên miền, nguồn thứ hai đều do code lấy và có tiêu đề/đoạn trích để model đối chiếu.

## Constraints

- Giữ quy tắc thiết kế 6.3 và bộ lọc `verified_facts(..., allowed_sources=...)`: model chỉ được
  trích URL ứng viên hoặc URL evidence do code lấy.
- Không thêm LLM request; không dependency mới (chỉ stdlib, `re`); không thêm request Wikimedia so
  với hiện tại (vẫn 1 request đối chiếu cho mỗi ứng viên, đi qua `wikimedia_throttled`).
- Test không mạng (FakeTransport). Nội dung nguồn là dữ liệu, vẫn nằm trong `<untrusted_data>`
  đã escape. Không đổi hợp đồng `stories --json`.
- Không tạo module mới trong `content/` (nếu tạo thì phải thêm vào dòng COPY của
  `services/ops/Dockerfile`; test `test_mcp_configuration.py` sẽ bắt).

## Non-goals

- Tải nội dung trang đích của tham chiếu; đổi danh sách feed mặc định; đổi model, `parse_scores`
  hay số request model; lệnh Telegram (T036).

## Thiết kế

### 1. Ứng viên Wikipedia: câu + tham chiếu từ wikitext (`content/corroborate.py`)

- Thay `prop=extlinks&ellimit=50` bằng
  `prop=revisions&rvprop=content&rvslots=main` (cùng `titles=`, `formatversion=2`). Đọc
  `pages[0].revisions[0].slots.main.content`; thiếu hoặc sai kiểu → `SourceError`
  ("Wikipedia đối chiếu: ..."), trang `missing` → trả `()`.
- Hàm thuần `_wikitext_references(text) -> list[(url, title, context)]`:
  - Tìm `<ref ...>...</ref>` và `<ref name=... />`. Nội dung ref: lấy `url=` và `title=` của
    template `{{cite ...}}` (không phân biệt hoa thường, tham số tách bằng `|`), hoặc link ngoài
    dạng `[http(s)://url tiêu đề]`, hoặc URL trần đầu tiên. Ref có `name=` định nghĩa một lần
    rồi tái dùng; `<ref name=x />` dùng lại url/title của tên đó.
  - `context`: câu chứa ref, tức đoạn văn bản từ ranh giới câu trước (`. `, xuống dòng, ref
    trước) tới vị trí ref, đã bỏ markup: `[[a|b]]` → `b`, `[[a]]` → `a`, bỏ `{{...}}`, `'''`,
    `''`, thẻ HTML, ref khác; gộp khoảng trắng; tối đa 300 ký tự (cắt từ đầu, giữ phần cuối gần ref).
  - Bỏ qua ref không có URL. Không đệ quy sâu, không eval; regex có giới hạn để không chậm với
    wikitext 2 MB (chỉ xử lý tối đa 500 ref đầu).
- Xếp hạng tham chiếu theo số từ chung (chữ thường, ≥4 ký tự, bỏ stopword tiếng Anh ngắn) giữa
  `context` và `candidate.title + candidate.summary`; hoà điểm giữ thứ tự xuất hiện. Sau đó qua
  bộ lọc hiện có (URL an toàn, ≤500 ký tự, không bị chặn, không thuộc `_WIKIMEDIA_DOMAINS`,
  một URL mỗi tên miền, tối đa `MAX_EVIDENCE_PER_CANDIDATE = 8`).
- `Evidence(url, title=<title của cite>, snippet=<context>)`.

### 2. Ứng viên RSS: đối chiếu chéo giữa các feed (`content/sources.py`, `content/corroborate.py`, `content/pipeline.py`)

- `FetchResult` thêm trường `pool: tuple[Candidate, ...] = ()`: mọi mục RSS đã đọc từ mọi feed
  (tối đa `MAX_ITEMS_PER_SOURCE` mỗi feed, đã qua `_candidate`), không chỉ các ứng viên được chọn.
  `fetch_candidates` điền trường này; không thêm request.
- `evidence_for(..., pool=())`: với ứng viên không phải Wikipedia, trước tiên tìm trong `pool`
  các mục **khác tên miền** (`source_host`) với ứng viên có tiêu đề cùng sự kiện:
  - Token tiêu đề: từ chữ/số, chữ thường, ≥3 ký tự, bỏ stopword tiếng Anh ngắn.
  - Khớp khi có ≥2 token chung và ít nhất 1 token chung là danh từ riêng (viết hoa ở cả hai
    tiêu đề, không tính từ đầu tiên của tiêu đề). Xếp theo số token chung giảm dần; tối đa 3 mục,
    một mục mỗi tên miền.
  - `Evidence(url=item.url, title=item.title, snippet=item.summary[:300])`.
- Sau đó vẫn tìm Wikipedia `srlimit=3` như hiện tại và nối thêm; tổng vẫn tối đa 8, URL không trùng.
- `source_stories` truyền `pool=fetched.pool` vào `evidence_for`.

### 3. Prompt và tài liệu

- `content/scoring.py`: thêm một dòng vào quy tắc facts: evidence có thể là tin của báo khác hoặc
  câu trong bài Wikipedia kèm tiêu đề nguồn; trích URL evidence khi tiêu đề/snippet nói cùng tình
  tiết. Không đổi định dạng đầu ra.
- Cập nhật `docs/story-sourcing-runbook.md` và `services/ops/README.md` phần nguồn đối chiếu.

## File được sửa

- `services/ops/content/corroborate.py`, `services/ops/content/sources.py`,
  `services/ops/content/pipeline.py`, `services/ops/content/scoring.py`
- `services/ops/content/test_corroborate.py`, `services/ops/content/test_sources.py`,
  `services/ops/content/test_pipeline.py`, `services/ops/content/test_scoring.py` (nếu có test prompt)
- `docs/story-sourcing-runbook.md`, `services/ops/README.md`

## Acceptance criteria

1. Test `_wikitext_references`: cite web có url/title; link `[url title]`; URL trần; ref tên dùng
   lại; ref không URL bị bỏ; context bỏ markup và ≤300 ký tự; ref trong template lồng không làm
   treo (wikitext lớn chạy nhanh, < 1 s cho ~1 MB).
2. Test `evidence_for` Wikipedia: URL request có `prop=revisions` và không còn `extlinks`;
   evidence có title và snippet; tham chiếu có từ chung với title/summary đứng trước; Wikimedia
   domain, URL không an toàn, trùng tên miền bị loại; trang missing → `()`; payload sai → `SourceError`.
3. Test đối chiếu chéo: ứng viên BBC + pool có tin Guardian cùng sự kiện → evidence Guardian đứng
   trước các kết quả Wikipedia; tin cùng tên miền với ứng viên hoặc chỉ chung từ thường (không danh
   từ riêng) không khớp; tối đa 3 mục chéo.
4. Test `fetch_candidates` điền `pool` gồm cả mục RSS không được chọn; test pipeline truyền pool vào
   `evidence_for` và evidence chéo có trong `allowed_sources` (fact Guardian + BBC qua bộ lọc).
5. `cd services/ops && python3 -m unittest discover -s . -t . -p 'test_*.py'` đạt;
   `python3 scripts/check_repo.py`, `python3 scripts/roadmap.py check`, `git diff --check` đạt.
6. Master chạy thật lại T030 sau merge và ghi kết quả lên #85 (mục tiêu ≥5 chuyện).

## Rủi ro

- Wikitext lớn: giới hạn 2 MB của `fetch_bytes` và tối đa 500 ref giữ thời gian xử lý thấp.
- Khớp tiêu đề sai sự kiện: model vẫn phải đọc tiêu đề/snippet trước khi trích; bộ lọc chỉ cho
  URL do code lấy. Ngưỡng ≥2 token + danh từ riêng giảm khớp nhầm.
