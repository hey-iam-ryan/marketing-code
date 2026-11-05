# Stream, TODO và hook push

Việc dev của repo này được quản lý bằng **file**: `streams/` là các epic (stream), `tasks/` là các TODO.
Hai thư mục này là **nguồn sự thật**. Label `tt:*` trên GitHub Issue chỉ là **bản chiếu một chiều** từ file,
và `docs/roadmap.md` là bản xem sinh tự động. Thẻ nội dung (kênh, kịch bản, bài đăng) vẫn dùng label trên
Issue của `marketing-hq` làm trạng thái chính.

```mermaid
flowchart TD
  F["streams/ và tasks/<br/>(nguồn sự thật)"] --> R["docs/roadmap.md<br/>(bản xem, sinh tự động)"]
  F --> L["Label tt:* trên Issue<br/>(bản chiếu một chiều)"]
  I["Issue<br/>thảo luận, checklist chi tiết"] -.liên kết bằng số Issue.- F
```

## Cấu trúc file

```text
streams/S1-phase-1-telegram-hermes.md     id, title, phase, issue, status
tasks/T006-dung-hermes-docker-model.md    id, title, stream, issue, status, wait
docs/roadmap.md                            sinh bởi: python3 scripts/roadmap.py render
```

Mỗi file có frontmatter phẳng (danh sách viết `[T001, T002]`), phần thân là mô tả. Trạng thái hợp lệ:
`inbox` → `ready` → `dang-lam` → `cho-duyet` → `xong`, và `bi-chan`. Thân file giữ mục tiêu/tiêu chí nghiệm
thu của việc mới; với việc cũ, thân chỉ trỏ tới Issue chứa checklist chi tiết và thảo luận.

`python3 scripts/roadmap.py check` kiểm tra: id duy nhất và đúng tên file, trạng thái hợp lệ, stream và
`wait` tồn tại, không có vòng phụ thuộc, một Issue chỉ gắn một việc, việc `ready`/`dang-lam` không chờ
việc chưa `xong`, và `docs/roadmap.md` còn mới. CI và hook push đều chạy lệnh này.

## Quy trình

| Việc | Cách làm |
|---|---|
| Thêm việc mới | Tạo Issue bằng form, thêm `tasks/Txxx-<mô-tả>.md` (điền `issue:`), chạy `render`, mở PR |
| Bắt đầu / xong việc | Sửa `status:` trong file ngay trong PR của việc đó, chạy `render` |
| Xem còn gì | Mở `docs/roadmap.md`, hoặc `gh issue list --label tt:dang-lam` |
| Thêm stream | Form "Epic (stream)" + `streams/Sx-<mô-tả>.md` |

Nên đổi trạng thái trong cùng PR với công việc, để lịch sử git ghi lại ai đổi và khi nào.

### Chiếu sang Issue

```sh
python3 scripts/roadmap.py sync            # chỉ in kế hoạch
python3 scripts/roadmap.py sync --apply    # ghi label tt:* lên Issue
```

Workflow `.github/workflows/roadmap-sync.yml` chạy lệnh `--apply` sau mỗi push vào `main` có đổi
`streams/` hoặc `tasks/`. Nó **tắt mặc định**: chỉ chạy khi đặt biến repo `ROADMAP_SYNC_ENABLED=true`.
Lệnh chỉ đụng label `tt:*` (mỗi Issue giữ đúng một), không đóng/mở Issue và không đọc ngược từ Issue.

## Stream hiện có

Nhập từ các Issue đã có; xem bảng đầy đủ và tiến độ ở `docs/roadmap.md`.

| Stream | Epic | Task |
|---|---|---|
| S1 Phase 1: Telegram + Hermes | #2 | T001–T007 |
| S2 Phase 2: AI xử lý nội dung | #8 | T008–T012 |
| S3 Phase 3: tích hợp nền tảng | #9 | T013–T019 |
| S4 Phase 4: tự động hóa toàn bộ | #10 | T020–T024 |

Thẻ nội dung của Phase 2 (chọn chủ đề, Channel Bible, đăng tay, báo cáo) thuộc `marketing-hq`, không có
file ở đây. Phần "Mở rộng theo tín hiệu" của #10 chưa có task vì chưa có tín hiệu kích hoạt.

## Hook khi push

Bật một lần sau khi clone:

```sh
scripts/install-hooks.sh        # đặt core.hooksPath=.githooks
```

Hook `.githooks/pre-push` chặn sớm những gì CI sẽ chặn, và bảo vệ quy ước nhánh/commit:

| Kiểm tra | Hành vi khi vi phạm |
|---|---|
| Push hoặc xóa trực tiếp `main` | Chặn. Chỉ qua khi đặt `ALLOW_MAIN_PUSH=1` cho lần push đó (quyết định có chủ đích) |
| Tên nhánh theo `<type>/<short-description>` | Chặn |
| Commit mới theo Conventional Commits, tiêu đề ≤ 72 ký tự, không dấu chấm cuối | Chặn (chỉ xét commit chưa có trên remote; bỏ qua merge commit) |
| `git diff --check` | Chặn |
| `bash -n` (và `shellcheck -S warning` nếu có) cho file `.sh` đã đổi | Chặn |
| `scripts/check_repo.py` | Chặn. Cần `pip install pyyaml` |
| `scripts/roadmap.py check` | Chặn |
| `gitleaks` trên commit chưa push | Chặn nếu phát hiện; cảnh báo và bỏ qua nếu chưa cài (CI vẫn quét) |

Không có cờ bỏ qua kiểm tra. Hook lỗi thì sửa nguyên nhân, không dùng `--no-verify`. Hook là lớp kiểm tra cục bộ
và có thể bị tắt trên máy khác, nên **CI vẫn là cổng bắt buộc**.

## Kiểm thử

```sh
bash scripts/test-pre-push.sh                              # hook trên repo tạm có remote bare
python3 -m unittest discover -s scripts -p 'test_*.py'     # nạp, kiểm tra, render, kế hoạch đồng bộ roadmap
```

## Giới hạn và rủi ro đã biết

- **Lệch với thiết kế mục 4.3.** Mục 4.3 coi label trên Issue là nguồn sự thật ở Phase 1–3 và để Hermes ghi
  label. Với việc dev ở repo này, nguồn sự thật nay là file; nếu Hermes đổi `tt:*` của một thẻ dev trực tiếp
  trên Issue, lần `sync --apply` kế tiếp sẽ ghi đè. Cần quyết định có sửa mục 4.3 hay để Hermes đổi trạng thái
  qua PR.
- Không có đường ngược: đóng Issue hay đổi label bằng tay không cập nhật file.
- Việc tạo Issue từ file chưa tự động: tạo Issue bằng form rồi điền `issue:` vào file (task không có `issue:` vẫn hợp lệ).
- `sync` mới được chạy thử (dry-run) trên dữ liệu thật; `--apply` và workflow chưa chạy thật.
- Hook không thể ép buộc: ai không chạy `install-hooks.sh` thì không có lớp cục bộ. Muốn ép trên remote cần
  branch protection của GitHub, ngoài phạm vi repo này.
