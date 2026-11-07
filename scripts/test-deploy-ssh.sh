#!/usr/bin/env bash
# Kiểm thử scripts/deploy-ssh.sh bằng stub sshpass/ssh/rsync (không kết nối server thật, không dùng key thật).
# Dùng: bash scripts/test-deploy-ssh.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0
ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$TMP/out" || true; }

BIN="$TMP/bin"; mkdir -p "$BIN"
# sshpass: ghi argv vào log; giả lập lệnh lấy $HOME và lệnh nhận hermes.env qua stdin.
cat >"$BIN/sshpass" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB_LOG"
[ -n "${SSHPASS:-}" ] || { echo "stub: SSHPASS trống" >&2; exit 9; }
case "$*" in
  *'printf %s "$HOME"'*) printf '/home/deploy' ;;
  *'cat > '*) cat >"$STUB_UPLOAD" ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nprintf "rsync %%s\\n" "$*" >>"$STUB_LOG"\n' >"$BIN/rsync"
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/ssh"
chmod +x "$BIN"/*

SHA=0123456789abcdef0123456789abcdef01234567
run() {  # tham số: KEY=VALUE bổ sung
  : >"$TMP/log"; rm -f "$TMP/upload"
  env -i PATH="$BIN:$PATH" HOME="$TMP" STUB_LOG="$TMP/log" STUB_UPLOAD="$TMP/upload" \
    SSH_HOST=example.test SSH_USER=deploy SSHPASS=pw-secret-xyz DEPLOY_SHA="$SHA" \
    SSH_KNOWN_HOSTS="example.test ssh-ed25519 AAAAfake" "$@" \
    bash "$ROOT/scripts/deploy-ssh.sh" >"$TMP/out" 2>&1
}
HERMES=(TELEGRAM_BOT_TOKEN=fake-bot TELEGRAM_OWNER_ID=111 "TELEGRAM_ALLOWED_USERS=111,222"
        OPENROUTER_API_KEY=fake-or HERMES_GITHUB_TOKEN=fake-gh)

# 1. Đủ biến, chưa có key Hermes: không upload, rsync + chạy deploy.sh, kiểm tra host key nghiêm ngặt.
if run && [ ! -f "$TMP/upload" ] \
   && grep -q "StrictHostKeyChecking=yes" "$TMP/log" \
   && grep -q "rsync .* deploy@example.test:/home/deploy/marketing-deploy/src/" "$TMP/log" \
   && grep -q "GITHUB_SHA='$SHA' DEPLOY_DIR='/home/deploy/marketing-deploy' bash '/home/deploy/marketing-deploy/src/scripts/deploy.sh'" "$TMP/log" \
   && ! grep -q "pw-secret-xyz" "$TMP/log" "$TMP/out"; then
  ok "deploy cơ bản: rsync + deploy.sh, mật khẩu không lộ"; else bad "deploy cơ bản"; fi

# 2. Có key Hermes: upload qua stdin, giá trị không nằm trong argv hay output.
if run "${HERMES[@]}" && grep -q "^GITHUB_TOKEN=fake-gh$" "$TMP/upload" \
   && ! grep -q "fake-" "$TMP/log" "$TMP/out"; then
  ok "key Hermes: đẩy qua stdin, không lộ giá trị"; else bad "key Hermes"; fi

# 3. Thiếu SSH_KNOWN_HOSTS: dừng trước khi kết nối.
if ! run SSH_KNOWN_HOSTS= && [ ! -s "$TMP/log" ] && grep -q SSH_KNOWN_HOSTS "$TMP/out"; then
  ok "thiếu known_hosts: dừng"; else bad "thiếu known_hosts"; fi

# 4. DEPLOY_DIR tương đối hoặc có ký tự lạ: từ chối.
if ! run "DEPLOY_DIR=srv/app';rm -rf /" && ! grep -q "deploy.sh" "$TMP/log"; then
  ok "DEPLOY_DIR không hợp lệ: từ chối"; else bad "DEPLOY_DIR không hợp lệ"; fi

# 5. Thiếu một phần key Hermes: dừng, không rsync/deploy.
if ! run TELEGRAM_BOT_TOKEN=fake-bot && ! grep -q "^rsync" "$TMP/log"; then
  ok "key Hermes thiếu một phần: dừng trước khi deploy"; else bad "key Hermes thiếu một phần"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
