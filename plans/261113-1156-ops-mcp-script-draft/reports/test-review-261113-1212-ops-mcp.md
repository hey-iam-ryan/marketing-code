# Kiểm thử và review MCP Ops — 2026-11-13

Kết quả: **chưa đạt toàn bộ nghiệm thu**. Bộ Ops đạt, nhưng phép thử ranh giới tìm thấy mất dòng trống khi chia tin; bộ Video Factory còn một lỗi không ổn định có sẵn trên `origin/main`. Docker và bước chạy thật chưa được kiểm chứng.

Nguồn: diff `origin/main..e11fcfe`, cộng test trong commit `de38fd8`; worktree ban đầu sạch. Python 3.12.4, venv `/home/haukun/.cache/ops-mcp-venv` có MCP 2.3.0 và PyYAML 6.0.3. Graph dự án trỏ primary `main`, không chứa nhánh này; review các file mới bằng source trực tiếp. Kết quả test không chứng minh coverage toàn bộ nhánh lỗi.

## Phát hiện

1. **P2 — mất dòng trống tại ranh giới tin**: `services/ops/script_review.py:31`–`34` bỏ dòng rỗng nếu `current` đã đầy; lần lặp tiếp theo coi `current` rỗng là chưa có nội dung. Tái hiện không dùng mạng:

   ```sh
   PYTHONPATH=services/ops /home/haukun/.cache/ops-mcp-venv/bin/python -c "from script_review import _chunks; lines=['x'*4096, '', 'end']; assert '\\n'.join(_chunks(lines)) == '\\n'.join(lines)"
   ```

   Assertion thất bại: đầu vào có hai ký tự xuống dòng, ghép các tin bằng một xuống dòng chỉ còn một. Điều này vi phạm yêu cầu không mất nội dung khi tách tin. Cần sửa logic và thêm regression test trước khi coi nghiệm thu tách tin là đạt; test dòng dài Unicode hiện chỉ chứng minh một dòng đơn.

2. **P2 — gate Video Factory không ổn định, có từ trước**: lần đầu `python -m unittest discover -s services/video-factory -p 'test_*.py'` lỗi tại `services/video-factory/tests/test_worker.py:411`, vì `second` là `None`; chạy lại bộ đầy đủ đạt 100 test, skip 1. Chạy riêng `test_worker.py` trên bản trích xuất `origin/main` cũng tái hiện cùng lỗi (28 test, 1 lỗi); diff nhánh không sửa Video Factory. `services/video-factory/protocol.py:183`–`190` chỉ nhận request có mtime lớn hơn marker lỗi, có thể gây phụ thuộc độ phân giải thời gian; chưa chứng minh đây là nguyên nhân duy nhất. Không sửa phần ngoài phạm vi.

## Ma trận nghiệm thu

| Tiêu chí | Bằng chứng và kết quả |
| --- | --- |
| Tạo gói và gửi đúng chat/thread, chữ thuần; điểm thấp vẫn gửi | `services/ops/test_script_drafts.py:34`, `:56`; transport và model giả, không gọi mạng. Kết quả đạt. |
| Chia tin ≤4096 UTF-16, không cắt cặp ký tự, giữ dòng và nội dung | `services/ops/test_script_review.py:13`, `:26`, `:44` đạt cho emoji, dòng dài và lỗi gửi giữa chừng. **Chưa đạt** trường hợp dòng trống tại ranh giới theo phát hiện 1. |
| ID sai, symlink, thiếu token/đích, bận, vượt trần ngày | `services/ops/test_script_drafts.py:69`, `:95`, `:131`, `:141`, `:175` đạt, gồm `..`, slash, backslash, đường dẫn tuyệt đối, chữ hoa và chuỗi rỗng. |
| Một job; ghi quota trước model, không tính từ chối, đổi ngày theo timezone, nhả khóa sau lỗi | `services/ops/test_script_drafts.py:95`, `:120`, `:152`, `:175`, `:189`, `:214` đạt; đồng bộ bằng event, đọc SQLite trong thời điểm giả gọi model. Đây là các nhánh lỗi được thử, không phải chứng minh mọi ngoại lệ có thể xảy ra. |
| Dữ liệu bí mật không xuất hiện trong kết quả/lỗi | `services/ops/test_script_drafts.py:34`, `:189`, `:214` và `services/ops/test_script_review.py:26` đạt với marker giả; không chứng minh mọi dữ liệu tùy ý. `python3 scripts/check_repo.py` không phát hiện bí mật trong phạm vi bộ lọc. |
| CLI giữ đầu ra và mã thoát | `services/ops/content/test_run_text.py:40` kiểm tra các đường thành công, JSON, quota, lỗi và needs-director; toàn bộ Ops đạt. Tìm lời gọi `run_text`/`main` trong `services/` và `scripts/`: nơi gọi mới là `script_drafts.py:152`, CLI tại `content/run_text.py:231`, cùng test CLI. |
| MCP 4 tool, read-only, job không chặn event loop, thiếu cấu hình không chết, DNS host | `services/ops/test_mcp_server.py:14`, `:29`, `:50`: server thật trên cổng loopback tạm, client SDK gọi `/mcp`, header `ops-mcp:<port>`, list/call thành công và thiếu cấu hình trả lỗi; tiến trình được terminate/wait. Code `mcp_server.py:42`–`48` cấu hình host, port, stateless và JSON. Chưa kiểm Docker network/Hermes thật. |
| Image, Compose và Hermes config | `services/ops/test_mcp_configuration.py:12`, `:33` đạt: mọi COPY nguồn tồn tại, không copy test/bí mật, CMD runner, YAML, healthcheck Python, không ports, dependency healthy và 4 tool. So sánh YAML `origin/main` với nhánh xác nhận service `ops` chỉ đổi `build`. Chưa build image hay chạy `docker compose config`. |
| Hermes chặn terminal/file/execute_code; settings và key tùy chọn | `bash scripts/test-verify-hermes.sh`: 17/17 đạt. `infra/settings.env.example:79`–`84` không chứa tên thuộc regex bộ lọc. `infra/secrets/ops.env.example` có key tùy chọn; `scripts/init-secrets.sh:22`–`37` xử lý theo từng key mẫu. **Chưa kiểm chứng bằng chạy init-secrets**: bộ lọc quyền riêng tư tự động chặn phép thử đọc file `ops.env` giả trong thư mục tạm; không truy cập lại. |
| CI thực sự chạy MCP | `.github/workflows/ci.yml:42`, `:57` cài requirements trước unittest; venv đã chạy 3 test MCP và Python hệ thống skip sạch 3 test. CI từ xa chưa chạy. |
| Roadmap và phạm vi | `python3 scripts/roadmap.py check` đạt, xác minh đầu ra render hiện tại; các file diff thuộc danh sách plan. Commit và test mới không có mã plan/phase trong tên. Không chạy gitleaks nên không thể xác nhận toàn bộ lịch sử không có bí mật. |
| Chạy thật trên server | Chưa chạy theo chỉ thị; master cần thực hiện sau khi Giám đốc cho phép. |

## Các lệnh và giới hạn

- Ops trong venv: 809 test đạt (`ops-final-3.log`); Python hệ thống: 809 test đạt, skip 3 MCP (`system-ops-final-2.log`).
- Scripts: 146 test đạt. Video Factory: lần đầu 100 test, 1 lỗi và 1 skip; chạy lại 100 test đạt, 1 skip. Không xóa kết quả lỗi ban đầu.
- Sáu shell test trong CI đều đạt: pre-push 15, roadmap-pr 13, roadmap-add-to-project 8, verify-hermes 17, write-hermes-env 6, deploy-ssh 5. `bash -n` cho các shell script trong CI đạt. `roadmap.py check`, `check_repo.py`, `git diff --check` đạt.
- Chưa chạy `docker compose config`, Docker build, shellcheck, actionlint, gitleaks vì không có quyền Docker/công cụ; không deploy, gửi Telegram thật hoặc gọi API trả phí theo chỉ thị. Test HTTP chỉ dùng loopback. Không đo coverage, thời gian CI, chi phí hoặc bộ nhớ.
- Lần đầu test HTTP mới lỗi do fixture unpack sai API SDK (SDK trả hai stream); đã sửa test và chạy lại đạt. Không giữ test lỗi đó trong commit.
- Log từng lần chạy nằm tạm tại `/tmp/ops-mcp-test-task-fbf317fbec44/`; đây không phải artifact bền vững. Các server con test đã được chờ dừng, dữ liệu test dùng thư mục tạm.
