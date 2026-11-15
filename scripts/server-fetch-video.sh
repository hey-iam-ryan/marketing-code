#!/usr/bin/env bash
# Xuất video.mp4 của MỘT gói thử ra stdout (nhị phân) để runner lưu thành artifact.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh chép file này vào file tạm rồi chạy
# `bash <file> <content_id> <timeout_s> <keep>`. Chỉ đọc: một file video.mp4 trong gói
# `check-<số>` do mode render của Server check tạo; không đọc settings.env, không in env,
# không xuất gói nào khác. Thông báo lỗi đi qua stderr, không lẫn vào dữ liệu video.
set -euo pipefail

CONTENT_ID="${1:?thiếu content_id}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"

[[ "$CONTENT_ID" =~ ^check-[0-9]{1,9}$ ]] || { echo "❌ Chỉ xuất gói thử check-<số>" >&2; exit 2; }

cd "$DEPLOY_DIR/current/infra"
docker compose --profile video exec -T video-factory sh -c \
  'test -f "/packages/$1/video.mp4" && test ! -L "/packages/$1/video.mp4" && cat "/packages/$1/video.mp4"' sh "$CONTENT_ID"
