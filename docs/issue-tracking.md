# Stream, TODO và hook push

Việc dev của repo này được quản lý bằng **file**: `streams/` là các epic (stream), `tasks/` là các TODO.
Hai thư mục này là **nguồn sự thật**. Label `tt:*` và trạng thái đóng/mở trên GitHub Issue được **đồng bộ
hai chiều có kiểm soát** (xem bên dưới), và `docs/roadmap.md` là bản xem sinh tự động. Thẻ nội dung (kênh,
kịch bản, bài đăng) vẫn dùng label trên Issue của `marketing-hq` làm trạng thái chính.

```mermaid
flowchart TD
  F["streams/ và tasks/<br/>(nguồn sự thật)"] -->|"render"| R["docs/roadmap.md<br/>(bản xem)"]
  F -->|"create-issues: tạo Issue<br/>sync: chiếu label tt:*"| I["GitHub Issue"]
  I -->|"pull: MỘT Issue đổi/đóng<br/>qua PR, người duyệt"| F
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
| Thêm việc mới | Thêm `tasks/Txxx-<mô-tả>.md` (bỏ trống `issue:`), chạy `render`, mở PR. Issue được tạo tự động (xem dưới) |
| Bắt đầu / xong việc | Sửa `status:` trong file ngay trong PR của việc đó, chạy `render` |
| Đóng/mở lại Issue hoặc đổi `tt:*` bằng tay | Workflow mở PR sửa `status:` trong file; duyệt PR để chấp nhận |
| Xem còn gì | Mở `docs/roadmap.md`, hoặc `gh issue list --label tt:dang-lam` |
| Thêm stream | Thêm `streams/Sx-<mô-tả>.md` (`phase:` là số 1–4), cùng cách như task |

Nên đổi trạng thái trong cùng PR với công việc, để lịch sử git ghi lại ai đổi và khi nào.

## Đồng bộ với Issue

Tất cả lệnh mặc định chỉ **in kế hoạch**; thêm `--apply` mới ghi.

### File → Issue

```sh
python3 scripts/roadmap.py create-issues --apply   # tạo Issue cho file chưa có `issue:`, ghi số vào file
python3 scripts/roadmap.py sync --apply            # chiếu status sang label tt:* (mỗi Issue giữ đúng một)
```

- `create-issues` tạo stream trước, rồi task theo thứ tự phụ thuộc, để dòng `Epic`/`Chờ` trong thân Issue
  trỏ đúng số. Nhãn gắn lúc tạo: `epic` (stream), `phase-N`, `tt:<status>`; nhãn khác (`nv:*`, `nguoi:*`) gắn tay.
- Mỗi Issue do lệnh này tạo có dấu `<!-- roadmap-id: Txxx -->`. Chạy lại không tạo trùng, và nếu lần trước tạo
  Issue xong mà chưa ghi được file thì lần sau **nhận lại** Issue đó thay vì tạo mới.
- `sync` chỉ đụng label `tt:*`; không đóng/mở Issue.

### Issue → file

```sh
python3 scripts/roadmap.py pull --issue 12 --apply   # cập nhật status của file theo Issue #12
```

`pull` chỉ xét **một Issue theo sự kiện**, không bao giờ so cả Issue với file. Lý do: một Issue chưa được
chiếu có thể cũ hơn file; so toàn bộ sẽ ghi đè nhầm file mới hơn. Quy tắc:

| Trạng thái Issue | Kết quả cho file |
|---|---|
| Đóng "completed" | `status: xong` |
| Đóng "not planned"/lý do khác | Chỉ cảnh báo, giữ nguyên (cần người quyết) |
| Mở, có đúng một label `tt:X` | `status: X` |
| Mở, không có hoặc nhiều hơn một `tt:*` | Cảnh báo, giữ nguyên |

Nếu trạng thái mới làm vi phạm quy tắc của `check` (ví dụ việc `dang-lam` mà việc nó chờ chưa `xong`),
thay đổi bị hủy và lệnh báo lỗi.

### Workflow tự động

Cả hai workflow **tắt mặc định**: chỉ chạy khi đặt biến repo `ROADMAP_SYNC_ENABLED=true`, và việc mở PR cần bật
Settings → Actions → "Allow GitHub Actions to create pull requests".

| Workflow | Khi nào | Làm gì |
|---|---|---|
| `roadmap-sync.yml` | Push vào `main` có đổi `streams/` hoặc `tasks/` | `create-issues`, `sync`, rồi mở PR ghi số Issue vào file |
| `roadmap-pull.yml` | Một Issue bị đóng, mở lại, gắn/gỡ label | `pull` cho Issue đó, rồi mở PR sửa `status:` |

Chống lặp vòng: `roadmap-pull` bỏ qua sự kiện do bot gây ra, kể cả label do `roadmap-sync` ghi; sau khi PR được
merge, `sync` chiếu lại đúng giá trị đã có nên không sinh thay đổi mới. Thay đổi tự động luôn đi qua PR
(`scripts/roadmap-pr.sh`), không đẩy thẳng vào `main`, và nhánh có hậu tố run id nên không cần force-push.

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
bash scripts/test-roadmap-pr.sh                            # script mở PR với gh giả
python3 -m unittest discover -s scripts -p 'test_*.py'     # nạp, kiểm tra, render, kế hoạch đồng bộ roadmap
```

## Giới hạn và rủi ro đã biết

- **Lệch với thiết kế mục 4.3.** Mục 4.3 coi label trên Issue là nguồn sự thật ở Phase 1–3 và để Hermes ghi
  label. Với việc dev ở repo này, nguồn sự thật nay là file. Nếu Hermes đổi `tt:*` của thẻ dev, `roadmap-pull`
  đề xuất PR đưa thay đổi đó vào file (đúng ý hai chiều), nhưng cho tới khi PR được merge, `sync --apply` kế tiếp
  có thể ghi đè label. Cần quyết định có sửa mục 4.3 hay không.
- **Chưa chạy thật trên GitHub.** Logic Python và `roadmap-pr.sh` đã có test (gh giả, remote bare cục bộ);
  hai workflow mới được lint bằng `actionlint` nhưng chưa chạy, và `create-issues --apply`/`pull --apply`
  chưa gọi GitHub thật.
- **PR do bot tạo không tự chạy CI** (hành vi của `GITHUB_TOKEN`). Đóng rồi mở lại PR, hoặc dùng một token riêng,
  để CI chạy trước khi merge.
- **Hai người cùng đổi.** Nếu file (qua PR chưa merge) và Issue (bằng tay) cùng đổi một việc sang giá trị khác nhau,
  công cụ không tự phân xử: hai PR sẽ xung đột và người duyệt quyết.
- Issue xóa hoặc chuyển repo: `sync`/`pull` báo lỗi cho Issue đó, không tự gỡ `issue:` khỏi file.
- Hook không thể ép buộc: ai không chạy `install-hooks.sh` thì không có lớp cục bộ. Muốn ép trên remote cần
  branch protection của GitHub, ngoài phạm vi repo này.
