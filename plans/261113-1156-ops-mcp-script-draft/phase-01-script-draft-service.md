# Phase 01 — Mã dịch vụ kịch bản nháp và MCP server

## File được sửa hoặc tạo

- `services/ops/content/run_text.py` (tách hàm điều phối dùng chung, giữ nguyên CLI)
- `services/ops/script_review.py`, `services/ops/test_script_review.py` (mới)
- `services/ops/script_drafts.py`, `services/ops/test_script_drafts.py` (mới)
- `services/ops/mcp_server.py`, `services/ops/test_mcp_server.py` (mới)
- `services/ops/requirements.txt` (mới: `mcp==2.3.0`, `PyYAML==6.0.3`)
- `services/ops/content/test_run_text.py` (chỉ thêm ca nếu cần cho hàm mới)

Không sửa `text_pipeline.py`, `llm.py`, `package.py`, `telegram_channel.py` trừ khi có lỗi chặn;
nếu phải sửa thì nêu lý do trong báo cáo.

## Yêu cầu

### `run_text.py`

- Tách phần từ `load_repo_tools` tới `run_text_pipeline` trong `main` thành một hàm công khai trả
  `TextRunResult` và ném nguyên các ngoại lệ hiện có. `main` gọi hàm đó; thông điệp và mã thoát
  (`EXIT_*`) không đổi. Toàn bộ `content/test_run_text.py` hiện có phải đạt mà không sửa kỳ vọng.
- `_default_repo_root()` dùng `parents[3]`, sẽ lỗi khi mã nằm ở `/app/content/`. Hàm mới nhận
  `repo_root` tường minh; không đổi mặc định của CLI.

### `script_review.py`

- `format_script_review(script: Mapping, report: Mapping) -> list[str]`: dòng đầu ghi rõ đây là
  **bản nháp chưa duyệt**; gồm id, khung, tiêu đề, hook, giá trị riêng, model writer/reviewer,
  từng cảnh (id, thời lượng, lời đọc, chữ trên màn hình), tổng thời lượng, nhãn minh bạch AI,
  điểm Brand Guard so với ngưỡng, từng tiêu chí đạt/chưa đạt kèm ghi chú, danh sách nguồn.
  Tham khảo cấu trúc dữ liệu trong `content/text_pipeline.py` (`write_package`, `_grade`) và
  `scripts/scene_script.py`; trường thiếu thì bỏ dòng tương ứng, không ném `KeyError`.
- Tách thành nhiều tin theo dòng, mỗi tin ≤ 4096 đơn vị UTF-16 (`telegram_channel.utf16_length`,
  `MAX_TEXT_LENGTH`). Một dòng đơn dài hơn giới hạn thì cắt cứng theo đơn vị UTF-16, không cắt
  giữa cặp surrogate.
- `send_script_review(package_dir, send) -> int`: đọc `script.yaml` và `report.json` trong gói,
  gọi `send(text)` cho từng tin theo thứ tự, trả số tin. Lỗi gửi giữa chừng ném ngoại lệ nêu đã
  gửi được mấy tin; không nuốt lỗi.
- Gửi dạng chữ thuần, không `parse_mode`, để nội dung model không bị diễn giải thành định dạng.

### `script_drafts.py`

- Cấu hình đọc từ một `Mapping` môi trường truyền vào (không đọc `os.environ` trực tiếp trong
  logic): `PACKAGES_ROOT`, `BRIEFS_DIR` (mặc định `/briefs`), `OPS_REPO_ROOT` (mặc định `/app`),
  `SCRIPT_REVIEW_TELEGRAM_CHAT_ID`, `SCRIPT_REVIEW_TELEGRAM_THREAD_ID`, `TELEGRAM_CHANNEL_BOT_TOKEN`,
  `SCRIPT_DRAFT_DAILY_LIMIT` (số nguyên 1–50, mặc định 5), `SCRIPT_DRAFT_STATE_DB`,
  `REPORT_TIMEZONE` (mặc định `Asia/Saigon`).
- `brief_id` khớp `^[a-z0-9][a-z0-9._-]{0,63}$`, không chứa `..`; file thật sau `resolve()` phải
  nằm trong `BRIEFS_DIR`. `content_id` kiểm bằng `package.validate_content_id` và phải có trong
  `package.list_packages`.
- `list_briefs`: trả `brief_id`, `content_id`, `title`, `frame` của các file nạp được bằng
  `content.brief.load_brief`; file không hợp lệ bị bỏ qua và đếm vào `skipped`.
- `list_script_drafts`: gói có `script.yaml` và `report.json`; trả `content_id`, `state`, điểm
  Brand Guard, `passed`. Không trả nội dung kịch bản.
- `create_script_draft(brief_id)`:
  1. kiểm tra cấu hình đích gửi và token **trước** khi gọi model, để không tốn request khi
     không gửi được;
  2. lấy khóa một job không chờ (`threading.Lock().acquire(blocking=False)`); bận thì báo lỗi;
  3. kiểm và ghi trần ngày trong SQLite trước khi gọi model (đếm cả lượt thất bại sau khi đã
     gọi model; lượt bị từ chối trước khi gọi model không đếm);
  4. chạy hàm dùng chung của `run_text`;
  5. gửi bằng `send_script_review`;
  6. trả `content_id`, `status`, điểm, `passed`, số request theo vai trò, số tin đã gửi, số lượt
     còn lại trong ngày.
  Gói `needs_director` (điểm dưới ngưỡng) vẫn được gửi để Giám đốc đọc.
- `send_script_draft(content_id)`: không gọi model, dùng trần gửi lại riêng (mặc định 10,
  1–50); hoàn lượt khi gửi lỗi. Gửi khi tạo không tính vào trần gửi lại.
- Lỗi trả cho tầng MCP là thông điệp tiếng Việt ngắn, không chứa token, chat id, prompt hay đầu
  ra model. Phân biệt được: sai tham số, thiếu cấu hình, đang bận, hết lượt ngày, hết hạn mức
  model (`QuotaExhausted`), kịch bản không hợp lệ, lỗi Telegram.

### `mcp_server.py`

- Dùng API server bậc cao của `mcp==2.3.0` (đọc tài liệu/mã của đúng phiên bản đã cài; không
  đoán API theo trí nhớ). Streamable HTTP, đường dẫn `/mcp`, host `0.0.0.0`, cổng `OPS_MCP_PORT`
  (mặc định 8765). Nếu SDK có chế độ stateless/JSON response thì bật để server không giữ phiên.
- Nếu SDK bật chống DNS rebinding, cho phép host `ops-mcp:8765` và `localhost:8765`.
- 5 tool, mô tả tiếng Việt ngắn nêu rõ tác dụng phụ. Ba tool đọc gắn `readOnlyHint: true`;
  `create_script_draft` mô tả rõ "gọi model trả phí, không tự gọi lại khi lỗi".
- Tool ghi chạy logic đồng bộ trong thread (không chặn event loop) để server vẫn trả lời
  `list_*` và ping khi job đang chạy.
- Thiếu cấu hình không làm server thoát: tool trả lỗi cấu hình, tiến trình vẫn sống.
- `test_mcp_server.py` bỏ qua (`skipUnless`) khi không import được `mcp`; khi có thì kiểm tra
  danh sách tool, annotation và một lời gọi tool qua lớp server với nghiệp vụ giả.

## Kiểm tra

```sh
python3 -m pip install --quiet -r services/ops/requirements.txt   # venv tạm, không cài toàn cục
python3 -m unittest discover -s services/ops -p 'test_*.py'
python3 scripts/check_repo.py
git diff --check
```

## Tiêu chí nghiệm thu

- Mọi mục test trong `plan.md` (trừ Compose và chạy thật) có ca test tương ứng và đạt.
- Không có lời gọi mạng thật trong test.
- Toàn bộ test `services/ops` hiện có vẫn đạt.

## Rủi ro

- API SDK v2 khác v1. Giảm thiểu: đọc mã gói đã cài, và giữ `mcp_server.py` mỏng.
