#!/usr/bin/env bash
# Dựng PATCH cho key của Ops từ biến môi trường (GitHub Secrets/Variables) trước khi deploy.
# Được gọi bởi .github/workflows/deploy.yml qua scripts/deploy-ssh.sh. Không bao giờ in giá trị key.
#
# - Danh sách key lấy từ infra/secrets/ops.env.example, để file mẫu là nguồn duy nhất.
# - Không biến nào được đặt: KHÔNG tạo patch, giữ nguyên shared/secrets/ops.env trên server.
# - Có ít nhất một biến: ghi patch chỉ gồm các key đã đặt. Server merge patch vào file đang có
#   (scripts/merge-env-patch.sh): key khác, chú thích và key người vận hành tự thêm được giữ
#   nguyên; key không đặt không bao giờ bị xóa.
# - Patch ghi trong thư mục tạm của runner (quyền 600, thư mục 700) rồi deploy-ssh.sh đẩy qua
#   stdin của SSH, nên giá trị không nằm trên dòng lệnh và không vào log.
# - Từ chối giá trị nhiều dòng; TELEGRAM_OWNER_ID phải là chữ số.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
EXAMPLE="$SRC/infra/secrets/ops.env.example"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
SECRETS_DIR="$DEPLOY_DIR/shared/secrets"
PATCH="$SECRETS_DIR/ops.env.patch"
TARGET="shared/secrets/ops.env"   # đường dẫn trên server, chỉ dùng cho thông báo

[ -f "$EXAMPLE" ] || { echo "❌ Thiếu $EXAMPLE"; exit 1; }
KEYS=()
while IFS= read -r k; do
  [ -n "$k" ] && KEYS+=("$k")
done < <(awk -F= '/^[A-Z][A-Z0-9_]*=/ { print $1 }' "$EXAMPLE")
[ "${#KEYS[@]}" -gt 0 ] || { echo "❌ $EXAMPLE không có key nào"; exit 1; }

present=()
missing=()
for k in "${KEYS[@]}"; do
  if [ -n "${!k:-}" ]; then present+=("$k"); else missing+=("$k"); fi
done

if [ "${#present[@]}" -eq 0 ]; then
  rm -f "$PATCH"
  echo "ℹ️ Chưa có GitHub Secret/Variable nào cho Ops; giữ nguyên $TARGET trên server (nếu có)."
  exit 0
fi

umask 077
mkdir -p "$SECRETS_DIR"
chmod 700 "$SECRETS_DIR"
tmp="$(mktemp "$SECRETS_DIR/.ops.env.patch.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
for k in "${present[@]}"; do
  val="${!k}"
  val="${val%$'\n'}"; val="${val%$'\r'}"          # bỏ xuống dòng thừa khi dán secret
  case "$val" in
    *$'\n'*|*$'\r'*) echo "❌ $k chứa nhiều dòng; env file chỉ nhận một dòng."; exit 1 ;;
  esac
  if [ "$k" = "TELEGRAM_OWNER_ID" ] && ! [[ "$val" =~ ^[0-9]+$ ]]; then
    echo "❌ TELEGRAM_OWNER_ID phải là ID số (chỉ chữ số), không phải key/token."; exit 1
  fi
  printf '%s=%s\n' "$k" "$val" >>"$tmp"
done
chmod 600 "$tmp"
mv -f "$tmp" "$PATCH"
trap - EXIT
echo "✅ Đã dựng patch cho $TARGET: ${#present[@]}/${#KEYS[@]} key (server merge, không in giá trị)"
if [ "${#missing[@]}" -gt 0 ]; then
  echo "ℹ️ Key không đặt (giữ nguyên trên server): ${missing[*]}"
fi
