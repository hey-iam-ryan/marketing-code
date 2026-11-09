---
phase: 2
title: "Chuẩn bị server"
status: pending
priority: P1
effort: "2-3h"
dependencies: []
---

# Phase 02: Chuẩn bị server

## Mục tiêu
Server 24/7 của Hậu có Docker, bản clone `marketing-code`, thư mục deploy và file `settings.env` không chứa bí mật. Phase này hoàn tất B1 và phần còn lại của B4 trong Issue #12.

## Vị trí trên server (ngoài repo)
- Create: `~/marketing-deploy/shared/settings.env`, chép từ `infra/settings.env.example`.
- Create: `~/marketing-deploy/shared/secrets/` với quyền 700. File key tạo ở phase 04.

## Các bước
1. Kiểm tra server:
   - hệ điều hành và kiến trúc (`uname -m`; image Hermes phải có bản cho kiến trúc này);
   - RAM trống ít nhất 3 GB;
   - đồng hồ đã đồng bộ NTP.
2. Cài Docker Engine và Compose plugin theo tài liệu chính thức. Thêm user vận hành vào group `docker`. Không mở cổng Docker ra mạng.
3. `git clone https://github.com/hey-iam-ryan/marketing-code.git && cd marketing-code && scripts/install-hooks.sh`.
4. `mkdir -p ~/marketing-deploy/shared/secrets && chmod 700 ~/marketing-deploy/shared/secrets`.
5. `cp infra/settings.env.example ~/marketing-deploy/shared/settings.env`. Giữ `SECRETS_MODE=file` và `HERMES_IMAGE=nousresearch/hermes-agent:v0.22.5`. Để trống `HERMES_INFERENCE_MODEL`, sẽ điền ở phase 03.
6. Tải image và chạy thử khi chưa có mạng và key: `docker pull nousresearch/hermes-agent:v0.22.5`, rồi `docker run --rm nousresearch/hermes-agent:v0.22.5 hermes --version`.
7. Phần còn lại của B4: cấu hình view Kanban của board https://github.com/users/hey-iam-ryan/projects/1, nhóm theo `tt:*`. A5b đã xong.

## Kiểm tra
- `docker compose version` in ra phiên bản.
- `hermes --version` in `v0.22.5`.
- `stat -c '%a' ~/marketing-deploy/shared/secrets` in `700`.
- `grep -E 'TOKEN|_KEY|SECRET|PASSWORD' ~/marketing-deploy/shared/settings.env` không ra dòng nào có giá trị.
- Board đã có view Kanban nhóm theo `tt:*`.

## Rủi ro
- Image không có bản cho kiến trúc của server (ARM hoặc x86): báo lại để chọn tag khác qua PR. Không tự dựng image.

## Tiêu chí xong
- [ ] B1 đã tick trong #12.
- [ ] B4 đã tick đủ (gồm view board) trong #12.
