# Runner self-hosted của repo

Repo `hey-iam-ryan/marketing-code` chạy **mọi job** GitHub Actions trên **một runner self-hosted nằm
ngay trên server production**, kể cả `pull_request` và các workflow phản ứng sự kiện Issue. Tài liệu
này ghi tên, nhãn, cách vận hành và lý do workflow nào chạy ở đâu.
Không có giá trị bí mật nào trong file này.

## Thông số

| Mục | Giá trị |
|---|---|
| Tên runner | `z10pe-marketing-code` |
| Nhãn (`runs-on`) | `self-hosted`, `linux`, `x64`, `z10pe`, `marketing-code` — mọi job dùng `[self-hosted, linux, x64, marketing-code]` |
| Thư mục cài | `/home/haukun/actions-runner/marketing-code` |
| systemd unit | `marketing-runner.service` (user unit: `~/.config/systemd/user/marketing-runner.service`) |
| ExecStart | `/usr/bin/sg docker -c "exec ./run.sh"` (chạy trong nhóm `docker`), `Restart=always` |
| Máy | Server production, Ubuntu 22.04 x86_64, user `haukun` (thuộc nhóm `docker`) |
| Số runner của repo | 1 — job xếp hàng lần lượt, không chạy song song |

Vì chỉ có một runner, các job self-hosted **không bao giờ chạy chồng nhau**: chúng xếp hàng (xem
mục «Hàng đợi» bên dưới). Đừng thiết kế workflow dựa vào việc nhiều job chạy song song.

## Xem trạng thái, khởi động lại, xem log

Chạy trên server dưới user `haukun`:

```sh
systemctl --user status marketing-runner          # trạng thái + 10 dòng log gần nhất
systemctl --user restart marketing-runner         # khởi động lại sau khi sửa cấu hình runner
journalctl --user -u marketing-runner -f          # theo dõi log trực tiếp
journalctl --user -u marketing-runner --since "1 hour ago"
```

Unit là **user unit**: nếu sau khi reboot server mà runner không tự chạy, kiểm tra
`loginctl enable-linger haukun` (cần linger để user unit chạy khi user không đăng nhập).

## Workflow nào chạy ở đâu, vì sao

| Workflow | Runner | Lý do |
|---|---|---|
| `ci.yml` job `Kiểm tra repo` | self-hosted (mọi sự kiện) | Dùng docker thật của host (compose config, actionlint bằng image), không tốn phút Actions; mã PR chạy trên host, xem «Bảo mật» |
| `ci.yml` job `Quét bí mật` | self-hosted | Không dùng `gitleaks-action` (binary khôi phục từ cache không chạy được trên self-hosted); tải gitleaks bản ghim + sha256 vào `$RUNNER_TEMP` rồi quét toàn bộ lịch sử |
| `deploy.yml` | self-hosted | Workflow chỉ chạy do push `main` hoặc `workflow_dispatch`; deploy phải chạy **tại chỗ** (cùng máy, cùng user với deploy target): `DEPLOY_TRANSPORT=local`, không SSH, không Tailscale, không sshpass. Guard gọi qua `workflow_call` cũng chạy self-hosted vì sự kiện gọi là push/dispatch |
| `server-check.yml` | self-hosted | Chạy tay (`workflow_dispatch`, cần quyền write); các check đọc trạng thái thật của máy: container, GPU, file trong `$DEPLOY_DIR`, nên phải chạy tại chỗ |
| `video-factory-image.yml` | self-hosted (mọi sự kiện) | Build bằng docker của host và dọn image/builder ở cuối, kể cả lượt PR |
| `roadmap-sync.yml` | self-hosted | Có quyền ghi mạnh (`contents: write`, `pull-requests: write`, secret `PROJECT_TOKEN`) và tự `git push` mở PR; credential của checkout nằm trong workspace tới bước post của `actions/checkout` |
| `add-to-project.yml` | self-hosted | Do sự kiện **Issue** kích hoạt — `PLANNER_GITHUB_TOKEN` (Issues: RW) tạo Issue được; workflow chỉ gọi API GitHub, không đưa nội dung Issue vào shell |
| `roadmap-pull.yml` | self-hosted | Cũng do sự kiện Issue kích hoạt; đọc payload bằng `python3` (host không chắc có `jq`), mở PR bằng API GitHub |

## Hàng đợi (một runner, job chạy lần lượt)

Chỉ có một runner và nó không chạy song song job nào: mọi job self-hosted (CI, deploy, server-check,
build image) xếp hàng. Hệ quả cần biết:

- Một lượt `server-check` dài (`image-bench` tới 150 phút) hoặc một lượt build image Video Factory đang
  chạy sẽ **làm deploy chờ**; deploy chỉ bắt đầu khi runner rảnh.
- CI của mọi PR cũng vào hàng đợi này: nhiều PR mở cùng lúc sẽ chờ nhau, và có thể làm deploy chờ.
- Rollback bằng `workflow_dispatch` cũng vào **cùng hàng đợi** với job đang chạy — không có đường tắt.
  Nếu cần rollback gấp, huỷ job đang chiếm runner trước, rồi chạy lại Deploy.
- `concurrency` của từng workflow chỉ gộp/huỷ các lượt của **chính workflow đó**; nó không vượt qua
  hàng đợi của runner.

Xem và huỷ hàng đợi (chạy ở máy có `gh` đã đăng nhập):

```sh
gh run list --limit 20                        # các lượt gần đây (queued / in_progress)
gh run list --workflow deploy.yml --limit 10  # riêng Deploy
gh run list --status queued --limit 20        # lượt đang chờ runner
gh run view <run-id>                          # job nào đang chờ/đang chạy
gh run cancel <run-id>                        # huỷ một lượt (kể cả đang chờ)
```

Trên tab Actions, lượt đang chờ hiện là **Queued**; mở lượt đó để thấy job đang chờ runner. Log runner
(`journalctl --user -u marketing-runner -f`) cho biết job nào vừa được nhận.

## Môi trường trên runner

Có sẵn: `rsync`, `ssh`, `git`, `docker` 28.1.1, `docker buildx` 0.23, `docker compose` 2.35,
`python3` 3.10 (anaconda đứng trước trên `PATH`), `jq`, Tailscale (daemon của server).
`ci.yml` cần thêm `curl` + `tar` + `xz` để tải shellcheck (Ubuntu 22.04 có sẵn `tar`/`xz-utils`;
bước cài shellcheck kiểm tra `curl` và báo lỗi rõ nếu thiếu).

**Không có:** `sudo` không mật khẩu, `sshpass`, `shellcheck`.

- Job **không được** chạy `sudo`/`apt-get`.
- `shellcheck` được `ci.yml` tải bản ghim `v0.10.0` vào `$RUNNER_TEMP` và kiểm tra sha256
  (`6c881ab0698e4e6ea235245f22832860544f17ba386442fe7e9d629f8cbedf87`), không cài vào hệ thống.
- Job **không được** chạy lệnh `tailscale ...`: daemon Tailscale của server phục vụ dashboard
  (mục 12.6 thiết kế), không phải cho CI.
- Chỉ ghi trong workspace của job và `$RUNNER_TEMP`. `actions/setup-python` dùng tool cache của
  runner (mặc định của runner, ngoài workspace) và `pip install` cài vào chính interpreter đó —
  chấp nhận được, không ghi vào thư mục hệ thống.

## Đĩa

Đĩa server dùng chung với production (khoảng 120 GB trống trên 916 GB tại thời điểm chuyển runner).
Vì vậy:

- `video-factory-image.yml` có bước `if: always()` xóa image `marketing/video-factory:ci` và buildx
  builder `video-factory-ci` sau mỗi lần chạy, kể cả khi job lỗi; in thêm `df -h /`.
- Workflow đó gộp theo `github.ref` và đặt `cancel-in-progress: false`: nếu huỷ lượt đang chạy, bước
  dọn `if: always()` của lượt cũ có thể xoá image/builder của lượt mới cùng ref. Xếp hàng thì bước dọn
  của lượt trước luôn kết thúc trước khi lượt sau bắt đầu.
- Không chạy `docker system prune`/`docker builder prune` toàn cục trong job: sẽ xóa cache và image
  của production.
- `$RUNNER_TEMP` được GitHub Actions dọn đầu mỗi job; workspace nằm trong `_work` của runner.

## Bảo mật

- Job chạy trên **host production** dưới user `haukun`, trong nhóm `docker` — tức là
  **quyền tương đương root** trên máy đó. Một workflow độc hại (hoặc dependency bị chiếm) đọc/ghi
  được mọi thứ user đó chạm tới, kể cả `$DEPLOY_DIR/shared/secrets/*.env`.
- **Mã PR chạy trên host production.** Theo quyết định của chủ dự án (2026-11-17), mọi job, kể cả
  `pull_request` của `ci.yml` và `video-factory-image.yml`, chạy self-hosted. Code trong PR (kể cả PR
  của worker AI) được thực thi trên host **trước khi review**, với quyền tương đương root. Repo private
  nên chỉ người có quyền mới mở PR được; giữ repo private, không mở quyền fork PR cho người ngoài và
  review kỹ PR chạm `scripts/`, test hoặc dependency vì chúng chạy ngay trong CI.
  Không dùng `pull_request_target`, không chạy code lấy từ nội dung Issue. Thay đổi trong
  `.github/workflows/` phải được review như thay đổi production.
- `actions/checkout` đặt `persist-credentials: false` ở mọi job không push. `roadmap-sync` và
  `roadmap-pull` cần push nhánh PR nên giữ credential mặc định; bước post của `actions/checkout` xoá nó
  khỏi `.git/config` cuối job.
- Không thêm bước `sudo`/`apt-get`: runner không có sudo không mật khẩu, và cài phần mềm vào host
  production là thay đổi ngoài phạm vi deploy.
- Deploy chạy tại chỗ nên CI **không còn cần** `SSH_HOST`, `SSH_USER`, `SSH_PASSWORD`,
  `SSH_KNOWN_HOSTS`, `SSH_PORT`, `TS_OAUTH_*`; xem `docs/credentials.md`.
