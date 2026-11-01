#!/usr/bin/env bash
# Gửi kết quả deploy qua Telegram. Tùy chọn:
# chỉ chạy khi có $DEPLOY_DIR/shared/deploy-bootstrap.env (token machine account "mkt-deploy") và lệnh `bws`.
# Không có thì bỏ qua: GitHub vẫn gửi email khi workflow Deploy lỗi.
# Dùng: scripts/notify.sh "<nội dung>" [đường dẫn deploy-bootstrap.env]
set -euo pipefail
MSG="$1"; BOOT="${2:-${DEPLOY_DIR:-$HOME/marketing-deploy}/shared/deploy-bootstrap.env}"
[ -f "$BOOT" ] || { echo "Không có $BOOT, bỏ qua thông báo Telegram"; exit 0; }
command -v bws >/dev/null || { echo "Chưa cài bws, bỏ qua thông báo Telegram"; exit 0; }
set -a
# shellcheck source=/dev/null
. "$BOOT"
set +a
[ -n "${BWS_SERVER_URL:-}" ] && export BWS_SERVER_URL
# bws run: nạp key của project mkt-deploy vào môi trường của đúng lệnh này, không ghi ra đĩa
NOTIFY_MSG="$MSG" bws run --shell bash -- '
  [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_OWNER_ID:-}" ] || exit 0
  curl -fsS -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
    --data-urlencode "chat_id=${TELEGRAM_OWNER_ID}" --data-urlencode "text=${NOTIFY_MSG}" >/dev/null
' >/dev/null 2>&1 || echo "Gửi Telegram không thành công (bỏ qua)"
