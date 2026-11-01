#!/usr/bin/env bash
# Kiểm tra sau khi deploy: mọi container đang chạy + Hermes có key dùng được.
# Không in giá trị key ra log.
set -euo pipefail
cd "$(dirname "$0")"
MODE="${SECRETS_MODE:-file}"

expected=$(docker compose config --services | wc -l | tr -d ' ')
running=0
for _ in $(seq 1 12); do
  running=$(docker compose ps --status running --services | wc -l | tr -d ' ')
  [ "$running" -ge "$expected" ] && break
  sleep 5
done
if [ "$running" -lt "$expected" ]; then
  echo "❌ Chỉ $running/$expected container đang chạy"; docker compose ps; exit 1
fi
echo "✅ $running/$expected container đang chạy"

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
