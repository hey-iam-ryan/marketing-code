# Stream, TODO và hook push

Việc dev của repo này được quản lý bằng **file**: `streams/` là các epic (stream), `tasks/` là các TODO.
Hai thư mục này là **nguồn sự thật**. Label `tt:*` và trạng thái đóng/mở trên GitHub Issue được **đồng bộ
hai chiều có kiểm soát** (xem bên dưới), và `docs/roadmap.md` là bản xem sinh tự động. Thẻ nội dung (kênh,
kịch bản, bài đăng) là Issue có label `loai:noi-dung` trong chính repo này và cũng dùng label làm
trạng thái chính. `scripts/roadmap.py` **không bao giờ** ghi vào Issue có label đó.

```mermaid
flowchart TD
  F["streams/ và tasks/<br/>(nguồn sự thật)"] -->|"render"| R["docs/roadmap.md<br/>(bản xem)"]
  F -->|"create-issues: tạo Issue<br/>sync: label tt:*, tiêu đề, mô tả"| I["GitHub Issue"]
  I -->|"pull: MỘT Issue đổi/đóng/sửa<br/>qua PR, người duyệt"| F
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
| Xung đột ở `docs/roadmap.md` khi gộp `main` | Không chọn một bên và không sửa tay. Gộp `main` bằng `git merge origin/main` (không rebase rồi force-push), chạy `python3 scripts/roadmap.py render` để ghi đè file, `python3 scripts/roadmap.py check` phải in OK, rồi `git add docs/roadmap.md` và commit |

Nên đổi trạng thái trong cùng PR với công việc, để lịch sử git ghi lại ai đổi và khi nào.

`docs/roadmap.md` là file sinh ra nhưng được commit, và `check` bắt buộc nó phải mới. Vì vậy mỗi lần một PR đổi số task `xong`, các PR khác đang mở và đổi trạng thái có thể xung đột ở các dòng tiến độ đầu file. Cả hai bên của xung đột đều có thể sai (ví dụ `1/25` và `2/24` trong khi đúng là `3/25`), nên luôn `render` lại từ `streams/` và `tasks/`. Con số phụ thuộc trạng thái trong `tasks/`: đổi trạng thái nào thì `render` lại.

## Đồng bộ với Issue

Tất cả lệnh mặc định chỉ **in kế hoạch**; thêm `--apply` mới ghi.

### File → Issue

```sh
python3 scripts/roadmap.py create-issues --apply   # tạo Issue cho file chưa có `issue:`, ghi số vào file
python3 scripts/roadmap.py sync --apply            # chiếu status, tiêu đề và mô tả sang Issue
python3 scripts/roadmap.py sync --apply --changed-since <rev>   # chỉ đẩy tiêu đề/mô tả của file đổi từ <rev>
```

- `create-issues` tạo stream trước, rồi task theo thứ tự phụ thuộc, để dòng `Epic`/`Chờ` trong thân Issue
  trỏ đúng số. Nhãn gắn lúc tạo: `epic` (stream), `phase-N`, `tt:<status>`; nhãn khác (`nv:*`, `nguoi:*`) gắn tay.
- Mỗi Issue do lệnh này tạo có dấu `<!-- roadmap-id: Txxx -->`. Chạy lại không tạo trùng, và nếu lần trước tạo
  Issue xong mà chưa ghi được file thì lần sau **nhận lại** Issue đó thay vì tạo mới.
- `sync` chiếu ba thứ: label `tt:*` (mỗi Issue giữ đúng một), tiêu đề, và **khối do công cụ quản lý** ở đầu thân
  Issue. Không đóng/mở Issue.
- Khối nằm giữa `<!-- roadmap-id: X -->` và `<!-- roadmap:end -->`: tên file nguồn, Epic/Chờ (task) hoặc
  Phase/tiến độ/danh sách task kèm trạng thái (stream), và mô tả lấy từ thân file (sau `<!-- roadmap:body -->`).
  Phần **ngoài khối** (checklist, ghi chú tay) giữ nguyên tuyệt đối. Thân file chỉ trỏ về chính Issue
  ("Chi tiết ... Issue #12") thì không chép vào Issue.
- `--changed-since` chỉ đẩy tiêu đề/mô tả của file đổi, cộng stream chứa nó (danh sách task) và task chờ nó
  (số Issue trong dòng Chờ). Label vẫn xét hết vì chỉ ghi khi lệch.

### Issue → file

```sh
python3 scripts/roadmap.py pull --issue 12 --apply                        # chỉ status (mặc định)
python3 scripts/roadmap.py pull --issue 12 --fields title,body --apply   # tiêu đề và mô tả
```

`pull` chỉ xét **một Issue theo sự kiện**, không bao giờ so cả Issue với file. Lý do: một Issue chưa được
chiếu có thể cũ hơn file; so toàn bộ sẽ ghi đè nhầm file mới hơn. Quy tắc:

| Trạng thái Issue | Kết quả cho file |
|---|---|
| Đóng "completed" | `status: xong` |
| Đóng "not planned"/lý do khác | Chỉ cảnh báo, giữ nguyên (cần người quyết) |
| Mở, có đúng một label `tt:X` | `status: X` |
| Mở, không có hoặc nhiều hơn một `tt:*` | Cảnh báo, giữ nguyên |

`sync` không đóng Issue. Vì vậy PR đưa task sang `status: xong` phải có `Closes: #N`; nếu chỉ dùng
`Refs`, file đã `xong` nhưng Issue vẫn mở và bảng GitHub Projects hiện thiếu tiến độ.

Với `--fields title,body`: tiêu đề Issue thành `title:` của file; phần mô tả trong khối (giữa
`<!-- roadmap:body -->` và `<!-- roadmap:end -->`) thành thân file. Sửa **ngoài khối** hoặc xóa khối thì chỉ
cảnh báo, không về file. Siêu dữ liệu trong khối (Epic, Chờ, tiến độ) do công cụ sinh nên sửa tay sẽ bị ghi đè
ở lần `sync` sau.

Nếu thay đổi mới làm vi phạm quy tắc của `check` (ví dụ việc `dang-lam` mà việc nó chờ chưa `xong`),
thay đổi bị hủy và lệnh báo lỗi.

### Workflow tự động

Cả hai workflow **tắt mặc định**: chỉ chạy khi đặt biến repo `ROADMAP_SYNC_ENABLED=true`, và việc mở PR cần bật
Settings → Actions → **"Allow GitHub Actions to create and approve pull requests"** (chỉ owner repo bật được; quyền
`pull-requests: write` trong workflow không thay thế được ô này). Chưa bật thì `scripts/roadmap-pr.sh` in cách khắc
phục, xóa nhánh vừa đẩy để không để lại nhánh mồ côi và thoát mã 3; lỗi khác thì giữ nhánh và in lệnh `gh pr create`
chạy tay. Workflow vẫn báo đỏ: việc ghi số Issue về file chưa xong, không nên coi là đã xong.

| Workflow | Khi nào | Làm gì |
|---|---|---|
| `roadmap-sync.yml` | Push vào `main` có đổi `streams/` hoặc `tasks/` | `create-issues`, `sync --changed-since` (tiêu đề/mô tả chỉ cho file đổi; label hết), đưa mọi Issue trong file vào GitHub Project (`scripts/roadmap-add-to-project.sh`, khi `ADD_TO_PROJECT_ENABLED=true`), rồi mở PR ghi số Issue vào file |
| `roadmap-pull.yml` | Một Issue bị đóng, mở lại, gắn/gỡ label, **sửa tiêu đề/mô tả** | `pull` đúng trường đã đổi, rồi mở PR sửa file |

Chống lặp vòng: `roadmap-pull` bỏ qua sự kiện do bot gây ra, kể cả label do `roadmap-sync` ghi; sau khi PR được
merge, `sync` chiếu lại đúng giá trị đã có nên không sinh thay đổi mới. Thay đổi tự động luôn đi qua PR
(`scripts/roadmap-pr.sh`), không đẩy thẳng vào `main`, và nhánh có hậu tố run id nên không cần force-push.

Issue do workflow tạo bằng `GITHUB_TOKEN` **không** kích hoạt `add-to-project.yml` (GitHub không cho sự kiện của
`GITHUB_TOKEN` chạy workflow khác), nên `roadmap-sync` tự đưa Issue vào Project. Script đọc node id của Issue bằng
`GITHUB_TOKEN` và chỉ dùng `PROJECT_TOKEN` cho Project (`addProjectV2ItemById`), nên `PROJECT_TOKEN` không cần quyền
đọc repo. Thêm lại Issue đã có không tạo bản trùng.

## Stream hiện có

Nhập từ các Issue đã có; xem bảng đầy đủ và tiến độ ở `docs/roadmap.md`.

| Stream | Epic | Task |
|---|---|---|
| S1 Phase 1: Telegram + Hermes | #2 | T001–T007 |
| S2 Phase 2: AI xử lý nội dung | #8 | T008–T012 |
| S3 Phase 3: tích hợp nền tảng | #9 | T013–T019 |
| S4 Phase 4: tự động hóa toàn bộ | #10 | T020–T024 |

Thẻ nội dung của Phase 2 (chọn chủ đề, Channel Bible, đăng tay, báo cáo) là Issue có label
`loai:noi-dung` trong repo này, không có file ở đây. Phần "Mở rộng theo tín hiệu" của #10 chưa có
task vì chưa có tín hiệu kích hoạt.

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
bash scripts/test-roadmap-add-to-project.sh                # đưa Issue vào Project với gh giả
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
- **Repo chưa bật quyền cho `GITHUB_TOKEN` mở PR.** Từ 2026-11-07 đến 2026-11-09, `roadmap-sync` chạy thất bại sau
  mỗi lần merge vào `tasks/`: nhánh `chore/roadmap-record-issues-<run id>` đã được đẩy nhưng `gh pr create` bị GitHub
  từ chối (mười nhánh mồ côi). Việc ghi số Issue vào file vì vậy phải làm tay — PR #63 ghi `issue: 51` cho T025 là
  một lần như vậy. Cách xử lý dứt điểm: owner bật ô ở mục "Workflow tự động", hoặc đưa một PAT (có scope `repo`) vào
  `GH_TOKEN` của bước mở PR — cách sau còn làm CI chạy được trên PR của bot.
- **Sửa tay trên Issue chưa merge.** Nếu bạn sửa tiêu đề/mô tả trên Issue rồi file cùng việc đó đổi ở `main`
  trước khi PR do `roadmap-pull` được merge, lần `sync` sau sẽ ghi đè bản sửa trên Issue bằng bản trong file.
  Merge PR `roadmap-pull` trước khi sửa tiếp. `--changed-since` chỉ giảm chứ không loại bỏ rủi ro này.
- **Lần `sync` đầu tiên** chèn khối vào đầu thân mọi Issue hiện có (chạy thử không `--apply` để xem trước);
  chạy tay `workflow_dispatch` hoặc `sync --apply` không `--changed-since` để đồng bộ toàn bộ.
- **Hai người cùng đổi.** Nếu file (qua PR chưa merge) và Issue (bằng tay) cùng đổi một việc sang giá trị khác nhau,
  công cụ không tự phân xử: hai PR sẽ xung đột và người duyệt quyết.
- Issue xóa hoặc chuyển repo: `sync`/`pull` báo lỗi cho Issue đó, không tự gỡ `issue:` khỏi file.
- Hook không thể ép buộc: ai không chạy `install-hooks.sh` thì không có lớp cục bộ. Muốn ép trên remote cần
  branch protection của GitHub, ngoài phạm vi repo này.
