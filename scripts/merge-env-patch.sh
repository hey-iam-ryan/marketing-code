#!/usr/bin/env bash
# Ghép các dòng KEY=VALUE do CI quản lý (đọc từ stdin) vào một file env đang có TRÊN SERVER.
# Được scripts/deploy-ssh.sh gọi; cũng chạy tay được để kiểm tra.
#
# Dùng: scripts/merge-env-patch.sh <file-đích> [--backup] [--no-secrets]
#
# Vì sao merge trên server: file thật (shared/secrets/ops.env, shared/settings.env) chỉ có trên
# server, runner không có. Runner dựng một "patch" chỉ gồm các key CI quản lý rồi đẩy qua stdin,
# nên:
#   - CI không bao giờ ghi đè cả file: chú thích, key người vận hành tự thêm và mọi key không
#     nằm trong patch đều giữ nguyên;
#   - runner không cần tải file cấu hình/bí mật của server về;
#   - giá trị không bao giờ nằm trên dòng lệnh (argv) hay trong log.
#
# Quy tắc:
#   - Patch rỗng: không đụng tới file, thoát 0.
#   - Key có trong patch: thay dòng ĐẦU TIÊN của key đó, bỏ các dòng trùng; key chưa có thì thêm cuối.
#   - Key không có trong patch: giữ nguyên; không bao giờ xóa key (key không đặt = không đổi).
#   - Patch chỉ nhận KEY=VALUE một dòng; key trùng trong patch là lỗi.
#   - --backup: chép file hiện tại sang <file>.bak-<YYYYMMDD-HHMMSS> trước khi sửa.
#   - --no-secrets: từ chối key khớp TOKEN|_KEY|SECRET|PASSWORD (settings.env không được chứa bí mật).
#   - Nội dung không đổi: không ghi, không tạo backup.
#   - Ghi qua file tạm cùng thư mục rồi mv nguyên tử, quyền 600; không bao giờ in giá trị.
set -euo pipefail

FILE="${1:-}"
[ -n "$FILE" ] || { echo "Dùng: $0 <file-đích> [--backup] [--no-secrets]" >&2; exit 2; }
shift || true
BACKUP=0
NO_SECRETS=0
for arg in "$@"; do
  case "$arg" in
    --backup) BACKUP=1 ;;
    --no-secrets) NO_SECRETS=1 ;;
    *) echo "❌ Tham số không hợp lệ: $arg" >&2; exit 2 ;;
  esac
done
[[ "$FILE" =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "❌ Đường dẫn đích không hợp lệ: $FILE" >&2; exit 2; }
DIR="$(dirname "$FILE")"
BASE="$(basename "$FILE")"

umask 077
mkdir -p "$DIR"

PATCH_TMP="$(mktemp "$DIR/.$BASE.patch.XXXXXX")"
OUT_TMP="$(mktemp "$DIR/.$BASE.tmp.XXXXXX")"
cleanup() {
  [ -n "${PATCH_TMP:-}" ] && rm -f "$PATCH_TMP"
  [ -n "${OUT_TMP:-}" ] && rm -f "$OUT_TMP"
  return 0
}
trap cleanup EXIT
cat >"$PATCH_TMP"

# ---- Kiểm tra patch: chỉ KEY=VALUE một dòng, tên key hợp lệ, không trùng key ----
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    '') continue ;;
    *$'\r'*) echo "❌ Patch chứa ký tự CR; mỗi dòng phải kết thúc bằng LF." >&2; exit 1 ;;
    \#*) echo "❌ Patch chỉ nhận dòng KEY=VALUE, không nhận chú thích." >&2; exit 1 ;;
    *=*) ;;
    *) echo "❌ Patch có dòng không phải KEY=VALUE." >&2; exit 1 ;;
  esac
  key="${line%%=*}"
  [[ "$key" =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "❌ Tên key không hợp lệ trong patch: $key" >&2; exit 1; }
  if [ "$NO_SECRETS" -eq 1 ] && [[ "$key" =~ (TOKEN|_KEY|SECRET|PASSWORD) ]]; then
    echo "❌ $key trông như bí mật; settings.env không được chứa bí mật (scripts/deploy.sh sẽ từ chối)." >&2
    exit 1
  fi
done <"$PATCH_TMP"

if [ ! -s "$PATCH_TMP" ]; then
  echo "ℹ️ Patch rỗng: giữ nguyên $BASE."
  exit 0
fi

dup="$(sed -n 's/=.*//p' "$PATCH_TMP" | sort | uniq -d)"
[ -z "$dup" ] || { echo "❌ Patch có key trùng: $dup" >&2; exit 1; }

patch_has() { grep -q "^$1=" "$PATCH_TMP"; }
patch_value() { sed -n "s/^$1=//p" "$PATCH_TMP" | head -n 1; }

# ---- Ghép: giữ thứ tự dòng cũ, thay tại chỗ key đã có, thêm key mới ở cuối ----
: >"$OUT_TMP"
written=" "
replaced=0
added=0
kept=0
if [ -f "$FILE" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    key=""
    case "$line" in
      ''|\#*) ;;
      *=*) key="${line%%=*}" ;;
    esac
    if [ -n "$key" ] && [[ "$key" =~ ^[A-Z][A-Z0-9_]*$ ]] && patch_has "$key"; then
      case "$written" in *" $key "*) continue ;; esac   # key trùng trong file: chỉ giữ một dòng
      printf '%s=%s\n' "$key" "$(patch_value "$key")" >>"$OUT_TMP"
      written="$written$key "
      replaced=$((replaced + 1))
    else
      printf '%s\n' "$line" >>"$OUT_TMP"
      kept=$((kept + 1))
    fi
  done <"$FILE"
fi
while IFS= read -r line || [ -n "$line" ]; do
  [ -n "$line" ] || continue
  key="${line%%=*}"
  case "$written" in *" $key "*) continue ;; esac
  printf '%s\n' "$line" >>"$OUT_TMP"
  written="$written$key "
  added=$((added + 1))
done <"$PATCH_TMP"

if [ -f "$FILE" ] && cmp -s "$OUT_TMP" "$FILE"; then
  echo "ℹ️ $BASE: giá trị CI quản lý không đổi; giữ nguyên file."
  exit 0
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
if [ "$BACKUP" -eq 1 ] && [ -f "$FILE" ]; then
  cp -p "$FILE" "$FILE.bak-$STAMP"
  chmod 600 "$FILE.bak-$STAMP" 2>/dev/null || true
  echo "▶ Đã sao lưu $BASE → $BASE.bak-$STAMP"
fi

chmod 600 "$OUT_TMP"
mv -f "$OUT_TMP" "$FILE"
OUT_TMP=""
rm -f "$PATCH_TMP"
PATCH_TMP=""
trap - EXIT

keys_set="$(printf '%s' "$written" | sed 's/^ //; s/ $//; s/ /, /g')"
echo "✅ $BASE: cập nhật $((replaced + added)) key (thay $replaced, thêm $added), giữ nguyên $kept dòng khác (không in giá trị)"
echo "   Key CI quản lý: $keys_set"
