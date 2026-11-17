#!/usr/bin/env bash
# Gửi kết quả deploy qua Telegram cho Giám đốc. Không có key thì bỏ qua (GitHub vẫn email khi deploy lỗi).
#  - SECRETS_MODE=file:      đọc TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_ID từ shared/secrets/hermes.env
#  - SECRETS_MODE=bitwarden: lấy qua `bws run` với token trong shared/deploy-bootstrap.env
# Mỗi lần gửi thử tối đa 3 lượt, chờ 2 s rồi 5 s (NOTIFY_RETRY_DELAYS để đổi khi test). Chỉ in mã HTTP,
# không bao giờ in token; gửi hỏng cũng không làm deploy lỗi.
# Dùng: scripts/notify.sh "<nội dung>"
set -euo pipefail
MSG="$1"
SHARED="${DEPLOY_DIR:-$HOME/marketing-deploy}/shared"
MODE="${SECRETS_MODE:-file}"
DELAY_TEXT="${NOTIFY_RETRY_DELAYS:-2 5}"
DELAYS=()
IFS=' ' read -r -a DELAYS <<<"$DELAY_TEXT"

send() {  # $1 token, $2 chat id
  local token="$1" chat="$2" attempt=1 index code
  while :; do
    code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 15 -X POST \
      "https://api.telegram.org/bot$token/sendMessage" \
      --data-urlencode "chat_id=$chat" --data-urlencode "text=$MSG" 2>/dev/null || true)"
    case "$code" in
      2[0-9][0-9])
        echo "✅ Đã gửi Telegram (HTTP $code)"
        return 0
        ;;
      4[0-9][0-9])
        # 4xx là lỗi vĩnh viễn (token sai, chat không tồn tại, bị chặn); chỉ 429 là tạm thời.
        [ "$code" = "429" ] || break
        ;;
    esac
    if [ "$attempt" -gt "${#DELAYS[@]}" ]; then
      break
    fi
    index=$((attempt - 1))
    echo "⚠ Gửi Telegram lỗi (HTTP ${code:-000}); thử lại sau ${DELAYS[$index]} s (${attempt}/${#DELAYS[@]})"
    sleep "${DELAYS[$index]}"
    attempt=$((attempt + 1))
  done
  echo "Gửi Telegram không thành công (HTTP ${code:-000}, bỏ qua)"
  return 0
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
  NOTIFY_MSG="$MSG" NOTIFY_DELAYS="$DELAY_TEXT" bws run --shell bash -- '
    [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_OWNER_ID:-}" ] || { echo "Thiếu biến Telegram, bỏ qua"; exit 0; }
    delays=()
    IFS=" " read -r -a delays <<<"${NOTIFY_DELAYS:-2 5}"
    attempt=1
    while :; do
      code="$(curl -sS -o /dev/null -w "%{http_code}" --max-time 15 -X POST \
        "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
        --data-urlencode "chat_id=${TELEGRAM_OWNER_ID}" --data-urlencode "text=${NOTIFY_MSG}" 2>/dev/null || true)"
      case "$code" in
        2[0-9][0-9]) echo "✅ Đã gửi Telegram (HTTP $code)"; exit 0 ;;
        4[0-9][0-9]) [ "$code" = "429" ] || break ;;
      esac
      if [ "$attempt" -gt "${#delays[@]}" ]; then break; fi
      index=$((attempt - 1))
      echo "⚠ Gửi Telegram lỗi (HTTP ${code:-000}); thử lại sau ${delays[$index]} s (${attempt}/${#delays[@]})"
      sleep "${delays[$index]}"
      attempt=$((attempt + 1))
    done
    echo "Gửi Telegram không thành công (HTTP ${code:-000}, bỏ qua)"
  ' || echo "Gửi Telegram không thành công (bỏ qua)"
fi
