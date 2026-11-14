#!/usr/bin/env bash
# Tạo file key cho một service, MỘT LẦN, không cần mở editor.
# Hỏi từng key theo mẫu infra/secrets/<service>.env.example, nhập ẩn (không hiện trên màn hình),
# ghi vào ~/marketing-deploy/shared/secrets/<service>.env với quyền 600.
# Dùng: ./scripts/init-secrets.sh hermes        (hoặc: ops, dashboard)
#       printf '%s\n' ... | ./scripts/init-secrets.sh hermes   (không tương tác: mỗi dòng 1 giá trị, theo thứ tự mẫu)
#       ./scripts/init-secrets.sh hermes OPENROUTER_API_KEY   (chỉ cập nhật 1 key)
# Giá trị được ghi nguyên văn (dashboard.env đọc bằng format: raw của Compose):
# không thêm nháy, không nhân đôi $, không thêm khoảng trắng hai đầu.
set -euo pipefail
SVC="${1:?Dùng: $0 <hermes|ops|dashboard> [TÊN_KEY]}"; ONLY="${2:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEMPLATE="$ROOT/infra/secrets/$SVC.env.example"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
OUT="$DEPLOY_DIR/shared/secrets/$SVC.env"
[ -f "$TEMPLATE" ] || { echo "Không có mẫu $TEMPLATE"; exit 1; }
case "$OUT" in "$ROOT"/*) echo "❌ File key không được nằm trong repo"; exit 1;; esac

umask 077
mkdir -p "$(dirname "$OUT")"
touch "$OUT"; chmod 600 "$OUT"

get() { grep -E "^$1=" "$OUT" 2>/dev/null | head -1 | cut -d= -f2- || true; }

TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
while IFS= read -r line; do
  case "$line" in ''|\#*) continue;; esac
  key="${line%%=*}"; cur="$(get "$key")"
  if [ -n "$ONLY" ] && [ "$key" != "$ONLY" ]; then
    printf '%s=%s\n' "$key" "$cur" >> "$TMP"; continue
  fi
  hint=""; [ -n "$cur" ] && hint=" (Enter = giữ giá trị cũ)"
  if [ -t 0 ]; then
    printf '%s%s: ' "$key" "$hint" > /dev/tty
    IFS= read -rs val < /dev/tty; printf '\n' > /dev/tty
  else
    IFS= read -r val <&3 || val=""
  fi
  [ -z "$val" ] && val="$cur"
  printf '%s=%s\n' "$key" "$val" >> "$TMP"
done 3<&0 < "$TEMPLATE"

mv "$TMP" "$OUT"; chmod 600 "$OUT"; trap - EXIT
missing=$(grep -cE '^[A-Z0-9_]+=$' "$OUT" || true)
echo "✅ Đã ghi $OUT (quyền 600). Key còn trống: $missing"
echo "   Lần deploy tới sẽ tự đọc file này."
