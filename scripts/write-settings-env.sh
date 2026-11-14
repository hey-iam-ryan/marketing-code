#!/usr/bin/env bash
# Dựng PATCH cho các key settings.env do CI quản lý, từ GitHub Variables (cấu hình KHÔNG bí mật).
# Được gọi bởi .github/workflows/deploy.yml qua scripts/deploy-ssh.sh. Không in giá trị.
#
# Dùng: scripts/write-settings-env.sh [file-allowlist]
#   file-allowlist mặc định infra/settings.env.managed (danh sách key tường minh, có trong repo).
#
# - Chỉ key nằm trong allowlist mới được đẩy lên; mọi key khác của settings.env (HERMES_*,
#   SECRETS_MODE, ...) do người vận hành quản lý và không bao giờ bị CI sửa.
# - Key không có biến môi trường hoặc giá trị rỗng: giữ nguyên dòng đang có trên server.
# - Từ chối tên key dạng TOKEN|_KEY|SECRET|PASSWORD (settings.env không được chứa bí mật),
#   HERMES_*, SECRETS_MODE, key không có trong infra/settings.env.example, và giá trị nhiều dòng.
# - Patch ghi trong thư mục tạm của runner (quyền 600) rồi deploy-ssh.sh đẩy qua stdin của SSH;
#   server merge vào settings.env đang có, tạo backup trước khi sửa (scripts/merge-env-patch.sh).
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
LIST="${1:-$SRC/infra/settings.env.managed}"
EXAMPLE="$SRC/infra/settings.env.example"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
SHARED_DIR="$DEPLOY_DIR/shared"
PATCH="$SHARED_DIR/settings.env.patch"
TARGET="shared/settings.env"   # đường dẫn trên server, chỉ dùng cho thông báo

[ -f "$LIST" ] || { echo "❌ Thiếu $LIST (danh sách key CI được phép cập nhật)"; exit 1; }
[ -f "$EXAMPLE" ] || { echo "❌ Thiếu $EXAMPLE"; exit 1; }
KEYS=()
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    ''|\#*) continue ;;
  esac
  [[ "$line" =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "❌ $LIST: dòng không phải tên key: $line"; exit 1; }
  KEYS+=("$line")
done <"$LIST"
[ "${#KEYS[@]}" -gt 0 ] || { echo "❌ $LIST không có key nào"; exit 1; }
dup="$(printf '%s\n' "${KEYS[@]}" | sort | uniq -d)"
[ -z "$dup" ] || { echo "❌ $LIST có key trùng: $dup"; exit 1; }

for k in "${KEYS[@]}"; do
  case "$k" in
    HERMES_*) echo "❌ $k thuộc Hermes; allowlist này chỉ quản lý key của Ops."; exit 1 ;;
  esac
  if [ "$k" = "SECRETS_MODE" ]; then
    echo "❌ SECRETS_MODE do người vận hành quản lý; không để CI ghi."
    exit 1
  fi
  if [[ "$k" =~ (TOKEN|_KEY|SECRET|PASSWORD) ]]; then
    echo "❌ $k trông như bí mật; settings.env chỉ chứa cấu hình không bí mật (scripts/deploy.sh từ chối)."
    exit 1
  fi
  grep -q "^$k=" "$EXAMPLE" || { echo "❌ $k không có trong infra/settings.env.example; sửa $LIST."; exit 1; }
done

present=()
for k in "${KEYS[@]}"; do
  if [ -n "${!k:-}" ]; then present+=("$k"); fi
done

if [ "${#present[@]}" -eq 0 ]; then
  rm -f "$PATCH"
  echo "ℹ️ Chưa có GitHub Variable nào cho settings.env; giữ nguyên $TARGET trên server (nếu có)."
  exit 0
fi

umask 077
mkdir -p "$SHARED_DIR"
tmp="$(mktemp "$SHARED_DIR/.settings.env.patch.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
for k in "${present[@]}"; do
  val="${!k}"
  val="${val%$'\n'}"; val="${val%$'\r'}"          # bỏ xuống dòng thừa khi dán giá trị
  case "$val" in
    *$'\n'*|*$'\r'*) echo "❌ $k có giá trị nhiều dòng; env file chỉ nhận một dòng."; exit 1 ;;
  esac
  printf '%s=%s\n' "$k" "$val" >>"$tmp"
done
chmod 600 "$tmp"
mv -f "$tmp" "$PATCH"
trap - EXIT
echo "✅ Đã dựng patch cho $TARGET: ${#present[@]}/${#KEYS[@]} key (server merge + backup, không in giá trị)"
echo "   Key CI quản lý lần này: ${present[*]}"
