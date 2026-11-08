#!/usr/bin/env bash
# Kiểm tra sau khi deploy: mọi container đang chạy + Hermes có key dùng được.
# Không in giá trị key ra log.
set -euo pipefail
cd "$(dirname "$0")"
MODE="${SECRETS_MODE:-file}"

# Chờ cả hai service chạy và heartbeat của Ops được Docker xác nhận.
healthy=false
for _ in $(seq 1 12); do
  running="$(docker compose ps --status running --services)"
  ops_id="$(docker compose ps -q ops)"
  if grep -qx hermes <<<"$running" && grep -qx ops <<<"$running" && [ -n "$ops_id" ] \
     && [ "$(docker inspect --format '{{.State.Health.Status}}' "$ops_id")" = healthy ]; then
    healthy=true
    break
  fi
  sleep 5
done
if [ "$healthy" != true ]; then
  echo "❌ Hermes hoặc Ops chưa chạy, hoặc Ops chưa healthy"; docker compose ps; exit 1
fi
echo "✅ Hermes và Ops đang chạy; Ops healthy"

if [ "$MODE" = "bitwarden" ]; then
  if docker compose exec -T hermes hermes secrets bitwarden status >/dev/null 2>&1; then
    echo "✅ Hermes kéo được key từ Bitwarden"
  else
    echo "❌ Hermes không kết nối được Bitwarden"; exit 1
  fi
elif [ -f secrets/hermes.env ]; then
  # Bot token còn hiệu lực (getMe chỉ đọc thông tin bot, không gửi gì)
  token="$(grep -E '^TELEGRAM_BOT_TOKEN=' secrets/hermes.env | cut -d= -f2-)"
  if curl -fsS "https://api.telegram.org/bot${token}/getMe" >/dev/null 2>&1; then
    echo "✅ Bot Telegram phản hồi"
  else
    echo "❌ Bot Telegram không phản hồi (token sai hoặc bị thu hồi?)"; exit 1
  fi
fi
