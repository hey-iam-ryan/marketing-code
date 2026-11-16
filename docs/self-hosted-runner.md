# Runner self-hosted của repo

Repo `hey-iam-ryan/marketing-code` chạy GitHub Actions trên **một runner self-hosted nằm ngay trên
server production**. Tài liệu này ghi tên, nhãn, cách vận hành và lý do workflow nào chạy ở đâu.
Không có giá trị bí mật nào trong file này.

## Thông số

| Mục | Giá trị |
|---|---|
| Tên runner | `z10pe-marketing-code` |
| Nhãn (`runs-on`) | `self-hosted`, `linux`, `x64`, `z10pe`, `marketing-code` — workflow dùng `[self-hosted, linux, x64, marketing-code]` |
| Thư mục cài | `/home/haukun/actions-runner/marketing-code` |
| systemd unit | `marketing-runner.service` (user unit: `~/.config/systemd/user/marketing-runner.service`) |
| ExecStart | `/usr/bin/sg docker -c "exec ./run.sh"` (chạy trong nhóm `docker`), `Restart=always` |
| Máy | Server production, Ubuntu 22.04 x86_64, user `haukun` (thuộc nhóm `docker`) |
| Số runner của repo | 1 — job xếp hàng lần lượt, không chạy song song |

Vì chỉ có một runner, `ci.yml`, `deploy.yml`, `server-check.yml`, `roadmap-sync.yml` và
`video-factory-image.yml` **không bao giờ chạy chồng nhau**. Đừng thiết kế workflow dựa vào việc
nhiều job chạy song song.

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
| `ci.yml` (cả hai job) | self-hosted | Cần docker thật (compose config, actionlint bằng image), và đây là máy duy nhất có đủ docker/compose; không tốn phút Actions |
| `deploy.yml` | self-hosted | Deploy phải chạy **tại chỗ** (cùng máy, cùng user với deploy target): `DEPLOY_TRANSPORT=local`, không SSH, không Tailscale, không sshpass |
| `server-check.yml` | self-hosted | Các check đọc trạng thái thật của máy: container, GPU, file trong `$DEPLOY_DIR`; chạy tại chỗ nên không cần SSH |
| `roadmap-sync.yml` | self-hosted | Đọc/ghi `streams/`, `tasks/` rồi mở PR; chạy cùng chỗ với repo |
| `video-factory-image.yml` | self-hosted | Build đúng image production bằng docker của host; có bước dọn image/builder ở cuối |
| `add-to-project.yml` | `ubuntu-latest` | Do sự kiện **Issue** kích hoạt — `PLANNER_GITHUB_TOKEN` (Issues: RW) tạo Issue được; workflow chỉ gọi API GitHub, chạy trên host production chỉ tăng blast radius |
| `roadmap-pull.yml` | `ubuntu-latest` | Cũng do sự kiện Issue kích hoạt; chỉ đọc Issue và mở PR bằng API GitHub |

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
- Không chạy `docker system prune`/`docker builder prune` toàn cục trong job: sẽ xóa cache và image
  của production.
- `$RUNNER_TEMP` được GitHub Actions dọn đầu mỗi job; workspace nằm trong `_work` của runner.

## Bảo mật

- Job chạy trên **host production** dưới user `haukun`, trong nhóm `docker` — tức là
  **quyền tương đương root** trên máy đó. Một workflow độc hại (hoặc dependency bị chiếm) đọc/ghi
  được mọi thứ user đó chạm tới, kể cả `$DEPLOY_DIR/shared/secrets/*.env`.
- Repo là **private** và chỉ chạy workflow đã merge vào `main`/PR trong repo. Không dùng
  `pull_request_target`, không chạy code lấy từ nội dung Issue. Thay đổi trong `.github/workflows/`
  phải được review như thay đổi production.
- Không thêm bước `sudo`/`apt-get`: runner không có sudo không mật khẩu, và cài phần mềm vào host
  production là thay đổi ngoài phạm vi deploy.
- Deploy chạy tại chỗ nên CI **không còn cần** `SSH_HOST`, `SSH_USER`, `SSH_PASSWORD`,
  `SSH_KNOWN_HOSTS`, `SSH_PORT`, `TS_OAUTH_*`; xem `docs/credentials.md`.
