#!/usr/bin/env bash
# Gửi kết quả deploy qua Telegram cho Giám đốc. Không có key thì bỏ qua (GitHub vẫn email khi deploy lỗi).
#  - SECRETS_MODE=file:      đọc TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_ID từ shared/secrets/hermes.env
#  - SECRETS_MODE=bitwarden: lấy qua `bws run` với token trong shared/deploy-bootstrap.env
# Dùng: scripts/notify.sh "<nội dung>"
set -euo pipefail
MSG="$1"
SHARED="${DEPLOY_DIR:-$HOME/marketing-deploy}/shared"
MODE="${SECRETS_MODE:-file}"

send() {  # $1 token, $2 chat id
  curl -fsS -X POST "https://api.telegram.org/bot$1/sendMessage" \
    --data-urlencode "chat_id=$2" --data-urlencode "text=$MSG" >/dev/null 2>&1 \
    || echo "Gửi Telegram không thành công (bỏ qua)"
}

if [ "$MODE" = "file" ]; then
  f="$SHARED/secrets/hermes.env"
  [ -f "$f" ] || { echo "Không có $f, bỏ qua thông báo"; exit 0; }
  token="$(grep -E '^TELEGRAM_BOT_TOKEN=' "$f" | cut -d= -f2- || true)"
  chat="$(grep -E '^TELEGRAM_OWNER_ID=' "$f" | cut -d= -f2- || true)"
  [ -n "$token" ] && [ -n "$chat" ] || { echo "Thiếu biến Telegram, bỏ qua"; exit 0; }
  send "$token" "$chat"
else
  boot="$SHARED/deploy-bootstrap.env"
  [ -f "$boot" ] && command -v bws >/dev/null || { echo "Chưa cấu hình bws cho deploy, bỏ qua thông báo"; exit 0; }
  set -a
  # shellcheck source=/dev/null
  . "$boot"
  set +a
  NOTIFY_MSG="$MSG" bws run --shell bash -- '
    [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_OWNER_ID:-}" ] || exit 0
    curl -fsS -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
      --data-urlencode "chat_id=${TELEGRAM_OWNER_ID}" --data-urlencode "text=${NOTIFY_MSG}" >/dev/null
  ' >/dev/null 2>&1 || echo "Gửi Telegram không thành công (bỏ qua)"
fi
