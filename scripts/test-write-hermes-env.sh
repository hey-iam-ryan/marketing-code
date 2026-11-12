#!/usr/bin/env bash
# Kiểm thử scripts/write-hermes-env.sh với DEPLOY_DIR tạm và giá trị giả (không dùng key thật).
# Dùng: bash scripts/test-write-hermes-env.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/write-hermes-env.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

ok()   { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad()  { FAIL=$((FAIL + 1)); echo "FAIL: $1"; }
run() {  # $1 = DEPLOY_DIR, các tham số còn lại: KEY=VALUE
  local dir="$1"; shift
  env -i PATH="$PATH" HOME="$TMP" DEPLOY_DIR="$dir" "$@" bash "$SCRIPT" >"$TMP/out" 2>&1
}
FULL=(TELEGRAM_BOT_TOKEN=fake-bot TELEGRAM_OWNER_ID=111 "TELEGRAM_ALLOWED_USERS=111,222"
      OPENROUTER_API_KEY=fake-or $'HERMES_GITHUB_TOKEN=fake-gh\n')

# 1. Không có secret nào: giữ nguyên file cũ, thoát 0.
d="$TMP/c1"; mkdir -p "$d/shared/secrets"; echo "OLD=1" >"$d/shared/secrets/hermes.env"
if run "$d" && [ "$(cat "$d/shared/secrets/hermes.env")" = "OLD=1" ]; then ok "không secret: giữ file cũ"; else bad "không secret: giữ file cũ"; fi

# 2. Thiếu một phần: thoát 1, không ghi đè, chỉ in tên.
d="$TMP/c2"; mkdir -p "$d/shared/secrets"; echo "OLD=1" >"$d/shared/secrets/hermes.env"
if ! run "$d" TELEGRAM_BOT_TOKEN=fake-bot && [ "$(cat "$d/shared/secrets/hermes.env")" = "OLD=1" ] \
   && grep -q HERMES_GITHUB_TOKEN "$TMP/out" && ! grep -q fake-bot "$TMP/out"; then
  ok "thiếu một phần: dừng, không ghi đè, không lộ giá trị"; else bad "thiếu một phần"; fi

# 3. Đủ key bắt buộc (không có key tùy chọn): ghi đúng key, map GITHUB_TOKEN, bỏ xuống dòng thừa, quyền 600, không in giá trị.
d="$TMP/c3"
if run "$d" "${FULL[@]}"; then
  f="$d/shared/secrets/hermes.env"
  perm="$(stat -c %a "$f" 2>/dev/null || stat -f %Lp "$f")"
  expected=$'TELEGRAM_BOT_TOKEN=fake-bot\nTELEGRAM_OWNER_ID=111\nTELEGRAM_ALLOWED_USERS=111,222\nOPENROUTER_API_KEY=fake-or\nGITHUB_TOKEN=fake-gh'
  if [ "$(cat "$f")" = "$expected" ] && [ "$perm" = "600" ] && ! grep -q fake- "$TMP/out" \
     && [ -z "$(find "$d/shared/secrets" -name '.hermes.env.*')" ]; then
    ok "đủ secret: ghi file 600, đúng nội dung"; else bad "đủ secret: nội dung/quyền sai"; fi
else bad "đủ secret: script lỗi"; cat "$TMP/out"; fi

# 4. Key tùy chọn có giá trị: được ghi thêm ở cuối.
d="$TMP/c5"
if run "$d" "${FULL[@]}" OPENCODE_GO_API_KEY=fake-oc \
   && [ "$(tail -1 "$d/shared/secrets/hermes.env")" = "OPENCODE_GO_API_KEY=fake-oc" ] && ! grep -q fake- "$TMP/out"; then
  ok "key tùy chọn: ghi khi có giá trị"; else bad "key tùy chọn: ghi khi có giá trị"; cat "$TMP/out"; fi

# 5. Chỉ có key tùy chọn: vẫn báo thiếu key bắt buộc, không ghi đè.
d="$TMP/c6"; mkdir -p "$d/shared/secrets"; echo "OLD=1" >"$d/shared/secrets/hermes.env"
if ! run "$d" OPENCODE_GO_API_KEY=fake-oc && [ "$(cat "$d/shared/secrets/hermes.env")" = "OLD=1" ] \
   && grep -q OPENROUTER_API_KEY "$TMP/out" && ! grep -q OPENCODE_GO_API_KEY "$TMP/out"; then
  ok "chỉ key tùy chọn: dừng, không ghi đè"; else bad "chỉ key tùy chọn"; fi

# 6. Secret nhiều dòng: từ chối.
d="$TMP/c4"
if ! run "$d" "${FULL[@]}" $'OPENROUTER_API_KEY=a\nb' && [ ! -f "$d/shared/secrets/hermes.env" ]; then
  ok "secret nhiều dòng: từ chối"; else bad "secret nhiều dòng"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
