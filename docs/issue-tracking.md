# Issue tracking, stream và hook push

GitHub Issue là nguồn sự thật về công việc (xem `AGENTS.md` và mục 4.3 của tài liệu thiết kế).
Tài liệu này mô tả cách repo dùng Issue làm **stream** và **TODO**, cách trạng thái tự đổi theo
Pull Request, và các hook chạy khi push. Không có `TODO.md` hay thư mục `tasks/`: thêm chúng sẽ tạo
nguồn sự thật thứ hai và dễ lệch với Issue.

## Stream và TODO

| Khái niệm | Trong repo | Cách tạo |
|---|---|---|
| **Stream** | Issue có label `epic` (một epic mỗi phase) | Form "Epic (stream)" |
| **TODO** của stream | Issue thẻ dev/POC/quyết định nằm trong checklist của epic | Form "Thẻ dev", "POC", "Quyết định cần Giám đốc" |

Các stream hiện có (theo mục 9 của tài liệu thiết kế):

| Stream | Epic | Thẻ con đã có |
|---|---|---|
| Phase 1: Telegram + Hermes | #2 | #12 (dựng Hermes), #13 (nội dung song song), POC #3 #4 #5 #6 #7 |
| Phase 2: AI xử lý nội dung | #8 | #16 #17 #18 #19 #20 (thẻ nội dung ở `marketing-hq`, chưa tạo) |
| Phase 3: tích hợp nền tảng | #9 | #21 #22 #23 #24 #25 #26 #27 |
| Phase 4: tự động hóa toàn bộ | #10 | #28 #29 #30 #31 #32 |

Thẻ con Phase 2–4 được tách từ checklist của epic theo mục 9 của thiết kế; chúng ở `tt:inbox` và chỉ chuyển
`tt:ready` khi phase trước hoàn thành. Phần "Mở rộng theo tín hiệu" của #10 chưa tách thẻ vì chưa có tín hiệu.
Thẻ nội dung (chọn chủ đề, Channel Bible, đăng tay, báo cáo) thuộc `marketing-hq` và do Giám đốc làm. Xem TODO còn lại của một stream:

```sh
gh issue list --label epic                       # các stream
gh issue list --label phase-1 --state open       # TODO đang mở của Phase 1
gh issue list --label tt:dang-lam                # đang làm
```

## Trạng thái và quy ước label

Mỗi thẻ có đúng một label trạng thái `tt:*`: `tt:inbox` → `tt:ready` → `tt:dang-lam` → `tt:cho-duyet` →
`tt:xong` (và `tt:bi-chan`). Thẻ dev còn có đúng một `nv:*` (người làm) và một `phase-*`.

### Tự động đổi trạng thái theo PR

Workflow `.github/workflows/issue-sync.yml` chạy `scripts/issue_sync.py` (xác định, không dùng LLM):

| Sự kiện PR | Issue được liên kết |
|---|---|
| Mở, mở lại, sẵn sàng review | Chuyển sang `tt:dang-lam` (trừ thẻ đã `tt:xong`) |
| Merge | Chỉ thẻ có `Closes/Fixes/Resolves: #N` sang `tt:xong`; thẻ chỉ `Refs: #N` giữ nguyên |
| Đóng không merge | Không đổi |

Quy tắc kèm theo:

- Thân PR phải có `Refs: #N` (việc chưa xong) hoặc `Closes: #N` (PR giải quyết đủ Issue). PR không liên kết
  sẽ có ghi chú trong log của workflow, không bị chặn.
- Issue có label `epic` không bao giờ bị đổi tự động: trạng thái stream do người quyết.
- Workflow chỉ chạy cho PR từ nhánh trong chính repo (PR từ fork không có quyền ghi Issue), dùng quyền
  `issues: write` và không dùng `pull_request_target`. Thân PR là dữ liệu không tin cậy: chỉ lấy số nguyên.
- Ngoài PR (`tt:inbox` → `tt:ready`, `tt:cho-duyet`, `tt:bi-chan`), người hoặc Hermes đổi label thủ công.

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
| `gitleaks` trên commit chưa push | Chặn nếu phát hiện; cảnh báo và bỏ qua nếu chưa cài (CI vẫn quét) |

Không có cờ bỏ qua kiểm tra. Hook lỗi thì sửa nguyên nhân, không dùng `--no-verify`. Hook là lớp kiểm tra cục bộ
và có thể bị tắt trên máy khác, nên **CI vẫn là cổng bắt buộc**: `ci.yml` chạy lại các kiểm tra tương đương và
chạy bộ test của hook.

## Kiểm thử

```sh
bash scripts/test-pre-push.sh                              # hook trên repo tạm có remote bare
python3 -m unittest discover -s scripts -p 'test_*.py'     # quy tắc đồng bộ label
```

## Giới hạn hiện tại

- Chưa có `docs/roadmap.md` sinh tự động; danh sách stream ở trên cập nhật bằng tay khi thêm epic.
- Hook không thể ép buộc: ai không chạy `install-hooks.sh` thì không có lớp cục bộ. Muốn ép trên remote cần
  branch protection của GitHub, ngoài phạm vi repo này.
- Workflow `issue-sync` chưa được thử trên PR thật; chỉ đã kiểm thử logic và lint workflow.
