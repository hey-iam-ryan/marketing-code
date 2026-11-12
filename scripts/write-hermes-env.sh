#!/usr/bin/env bash
# Ghi $DEPLOY_DIR/shared/secrets/hermes.env từ biến môi trường (GitHub Secrets) trước khi deploy.
# Được gọi bởi .github/workflows/deploy.yml. Không bao giờ in giá trị key.
#
# - Danh sách key lấy từ infra/secrets/hermes.env.example, để file mẫu là nguồn duy nhất.
#   Key có dòng chú thích ngay trên bắt đầu bằng "# Tùy chọn" là tùy chọn: chỉ ghi khi có giá trị.
# - Key bắt đầu bằng GITHUB_ (GitHub cấm tên secret này) đọc từ biến HERMES_<KEY>,
#   ví dụ GITHUB_TOKEN <- HERMES_GITHUB_TOKEN.
# - Không biến nào được đặt: giữ nguyên file đang có trên máy (chưa nhập secret lên GitHub).
# - Thiếu một phần: báo tên key còn thiếu và dừng, không ghi đè file đang có.
# - Đủ: ghi file tạm quyền 600 rồi đổi tên nguyên tử.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
EXAMPLE="$SRC/infra/secrets/hermes.env.example"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
SECRETS_DIR="$DEPLOY_DIR/shared/secrets"
TARGET="$SECRETS_DIR/hermes.env"

[ -f "$EXAMPLE" ] || { echo "❌ Thiếu $EXAMPLE"; exit 1; }
KEYS=()
OPTIONAL=" "
while read -r k opt; do
  KEYS+=("$k")
  [ "$opt" = 1 ] && OPTIONAL+="$k "
done < <(awk '/^[A-Z][A-Z0-9_]*=/ { k = $0; sub(/=.*/, "", k); print k, (prev ~ /^# Tùy chọn/ ? 1 : 0) } { prev = $0 }' "$EXAMPLE")
[ "${#KEYS[@]}" -gt 0 ] || { echo "❌ $EXAMPLE không có key nào"; exit 1; }

src_var() {  # tên biến môi trường chứa giá trị của key $1
  case "$1" in GITHUB_*) printf 'HERMES_%s' "$1" ;; *) printf '%s' "$1" ;; esac
}

missing=()
present=0
for k in "${KEYS[@]}"; do
  v="$(src_var "$k")"
  if [ -n "${!v:-}" ]; then present=$((present + 1))
  elif [[ "$OPTIONAL" != *" $k "* ]]; then missing+=("$v"); fi
done

if [ "$present" -eq 0 ]; then
  echo "ℹ️ Chưa có GitHub Secret nào cho Hermes; giữ nguyên $TARGET đang có trên máy (nếu có)."
  exit 0
fi
if [ "${#missing[@]}" -gt 0 ]; then
  echo "❌ Thiếu GitHub Secret: ${missing[*]} (Settings → Secrets and variables → Actions)."
  echo "   Không ghi đè $TARGET khi chỉ có một phần key."
  exit 1
fi

umask 077
mkdir -p "$SECRETS_DIR"
chmod 700 "$SECRETS_DIR"
tmp="$(mktemp "$SECRETS_DIR/.hermes.env.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
for k in "${KEYS[@]}"; do
  v="$(src_var "$k")"
  [ -n "${!v:-}" ] || continue                   # key tùy chọn không đặt thì bỏ qua
  val="${!v}"
  val="${val%$'\n'}"; val="${val%$'\r'}"         # bỏ xuống dòng thừa khi dán secret
  case "$val" in
    *$'\n'*|*$'\r'*) echo "❌ Secret $v chứa nhiều dòng; env file chỉ nhận một dòng."; exit 1 ;;
  esac
  printf '%s=%s\n' "$k" "$val" >>"$tmp"
done
chmod 600 "$tmp"
mv -f "$tmp" "$TARGET"
trap - EXIT
echo "✅ Đã ghi $TARGET từ GitHub Secrets (${#KEYS[@]} key, không in giá trị)"
