#!/usr/bin/env bash
# Kiểm tra sau khi deploy: mọi container đang chạy + bot Telegram phản hồi.
set -euo pipefail
cd "$(dirname "$0")"

# Đợi container khởi động
for _ in $(seq 1 12); do
  expected=$(docker compose config --services | wc -l | tr -d ' ')
  running=$(docker compose ps --status running --services | wc -l | tr -d ' ')
  [ "$running" -ge "$expected" ] && break
  sleep 5
done
if [ "$running" -lt "$expected" ]; then
  echo "❌ Chỉ $running/$expected container đang chạy"; docker compose ps; exit 1
fi
echo "✅ $running/$expected container đang chạy"

# Bot Telegram còn sống (getMe chỉ đọc thông tin bot, không gửi gì)
# shellcheck source=/dev/null
set -a; . ./.env; set +a
if [ -n "${TELEGRAM_BOT_TOKEN:-}" ]; then
  curl -fsS "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/getMe" >/dev/null \
    && echo "✅ Bot Telegram phản hồi" || { echo "❌ Bot Telegram không phản hồi"; exit 1; }
fi
