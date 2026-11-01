#!/usr/bin/env bash
# Gửi tin Telegram cho Giám đốc bằng bot token trong .env của máy chủ.
# Dùng: scripts/notify.sh "<nội dung>" [đường dẫn .env]
set -euo pipefail
MSG="$1"; ENV_FILE="${2:-$HOME/marketing-deploy/shared/.env}"
[ -f "$ENV_FILE" ] || { echo "Không có $ENV_FILE, bỏ qua thông báo"; exit 0; }
# shellcheck source=/dev/null
set -a; . "$ENV_FILE"; set +a
[ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_OWNER_ID:-}" ] || { echo "Thiếu biến Telegram, bỏ qua"; exit 0; }
curl -fsS -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
  --data-urlencode "chat_id=${TELEGRAM_OWNER_ID}" --data-urlencode "text=${MSG}" >/dev/null || true
