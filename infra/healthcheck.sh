#!/usr/bin/env bash
# Kiểm tra sau khi deploy: mọi container đang chạy + Hermes kéo được key từ Bitwarden.
# Không cần bí mật nào trên máy để chạy script này.
set -euo pipefail
cd "$(dirname "$0")"

# Đợi container khởi động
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

# Hermes kết nối được Bitwarden Secrets Manager (lệnh có sẵn của Hermes)
if [ "${HEALTHCHECK_BITWARDEN:-1}" = "1" ]; then
  if docker compose exec -T hermes hermes secrets bitwarden status >/dev/null 2>&1; then
    echo "✅ Hermes kéo được key từ Bitwarden"
  else
    echo "❌ Hermes không kết nối được Bitwarden (chạy: docker compose exec hermes hermes secrets bitwarden status)"; exit 1
  fi
fi
