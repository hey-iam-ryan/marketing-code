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
line_of() { grep -n "$1" "$TMP/log" | head -n 1 | cut -d: -f1; }

BIN="$TMP/bin"; mkdir -p "$BIN"
# sshpass: ghi argv vào log; giả lập lệnh lấy $HOME, 3 lần đẩy file qua stdin (hermes.env, helper
# merge, patch ops/settings) và không thực thi lệnh merge thật (merge được test riêng).
cat >"$BIN/sshpass" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB_LOG"
[ -n "${SSHPASS:-}" ] || { echo "stub: SSHPASS trống" >&2; exit 9; }
mkdir -p "$STUB_UPLOADS"
case "$*" in
  *'printf %s "$HOME"'*) printf '/home/deploy' ;;
  *'cat > '*'.hermes.env.tmp'*) cat >"$STUB_UPLOADS/hermes" ;;
  *'cat > '*'.merge-env-patch.sh.tmp'*) cat >"$STUB_UPLOADS/helper" ;;
  *'merge-env-patch.sh'*'secrets/ops.env'*) cat >"$STUB_UPLOADS/ops" ;;
  *'merge-env-patch.sh'*'shared/settings.env'*) cat >"$STUB_UPLOADS/settings" ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nprintf "rsync %%s\\n" "$*" >>"$STUB_LOG"\n' >"$BIN/rsync"
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/ssh"
chmod +x "$BIN"/*

SHA=0123456789abcdef0123456789abcdef01234567
run() {  # tham số: KEY=VALUE bổ sung
  : >"$TMP/log"; rm -rf "$TMP/uploads"
  env -i PATH="$BIN:$PATH" HOME="$TMP" STUB_LOG="$TMP/log" STUB_UPLOADS="$TMP/uploads" \
    SSH_HOST=example.test SSH_USER=deploy SSHPASS=pw-secret-xyz DEPLOY_SHA="$SHA" \
    SSH_KNOWN_HOSTS="example.test ssh-ed25519 AAAAfake" "$@" \
    bash "$ROOT/scripts/deploy-ssh.sh" >"$TMP/out" 2>&1
}
HERMES=(TELEGRAM_BOT_TOKEN=fake-bot TELEGRAM_OWNER_ID=111 "TELEGRAM_ALLOWED_USERS=111,222"
        OPENROUTER_API_KEY=fake-or HERMES_GITHUB_TOKEN=fake-gh)
OPS=(TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token MODEL_CHEAP=openrouter/fake-model:free)
SETTINGS=(TELEGRAM_CHANNEL_CHAT_ID=fake-chat-id APPROVAL_ENABLED=1)

# 1. Đủ biến, chưa có key nào: không upload, rsync + chạy deploy.sh, kiểm tra host key nghiêm ngặt.
if run && [ ! -e "$TMP/uploads/hermes" ] && [ ! -e "$TMP/uploads/helper" ] \
   && grep -q "StrictHostKeyChecking=yes" "$TMP/log" \
   && grep -q "rsync .* deploy@example.test:/home/deploy/marketing-deploy/src/" "$TMP/log" \
   && grep -q "GITHUB_SHA='$SHA' DEPLOY_DIR='/home/deploy/marketing-deploy' bash '/home/deploy/marketing-deploy/src/scripts/deploy.sh'" "$TMP/log" \
   && ! grep -q "merge-env-patch.sh'" "$TMP/log" \
   && ! grep -q "pw-secret-xyz" "$TMP/log" "$TMP/out"; then
  ok "deploy cơ bản: rsync + deploy.sh, mật khẩu không lộ"; else bad "deploy cơ bản"; fi

# 2. Có key Hermes: upload qua stdin, giá trị không nằm trong argv hay output.
if run "${HERMES[@]}" && grep -q "^GITHUB_TOKEN=fake-gh$" "$TMP/uploads/hermes" \
   && ! grep -q "fake-" "$TMP/log" "$TMP/out"; then
  ok "key Hermes: đẩy qua stdin, không lộ giá trị"; else bad "key Hermes"; fi

# 3. Key Ops: patch chỉ gồm key đã đặt, cài helper rồi merge trước rsync, không lộ giá trị.
if run "${OPS[@]}" && [ -s "$TMP/uploads/helper" ] \
   && grep -q "^TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token$" "$TMP/uploads/ops" \
   && grep -q "^MODEL_CHEAP=openrouter/fake-model:free$" "$TMP/uploads/ops" \
   && [ ! -e "$TMP/uploads/settings" ] \
   && grep -q "merge-env-patch.sh' '.*/shared/secrets/ops.env'" "$TMP/log" \
   && [ "$(line_of '.merge-env-patch.sh.tmp')" -lt "$(line_of "secrets/ops.env'")" ] \
   && [ "$(line_of "secrets/ops.env'")" -lt "$(line_of '^rsync')" ] \
   && ! grep -q "fake-" "$TMP/log" "$TMP/out"; then
  ok "key Ops: patch qua stdin, merge trên server trước rsync"; else bad "key Ops"; fi

# 4. Settings: patch qua stdin, merge có backup + --no-secrets trước rsync.
if run "${SETTINGS[@]}" && [ -s "$TMP/uploads/helper" ] && [ ! -e "$TMP/uploads/ops" ] \
   && grep -q "^TELEGRAM_CHANNEL_CHAT_ID=fake-chat-id$" "$TMP/uploads/settings" \
   && grep -q "^APPROVAL_ENABLED=1$" "$TMP/uploads/settings" \
   && grep -q "merge-env-patch.sh' '.*/shared/settings.env' --backup --no-secrets" "$TMP/log" \
   && [ "$(line_of "shared/settings.env'")" -lt "$(line_of '^rsync')" ] \
   && ! grep -q "fake-" "$TMP/log" "$TMP/out"; then
  ok "settings: patch qua stdin, merge có backup trước rsync"; else bad "settings"; fi

# 5. Có cả Ops và settings: cùng một lần cài helper, hai lần merge, đúng thứ tự.
if run "${OPS[@]}" "${SETTINGS[@]}" \
   && [ "$(grep -c 'merge-env-patch.sh.tmp' "$TMP/log")" -eq 1 ] \
   && [ "$(line_of "secrets/ops.env'")" -lt "$(line_of "shared/settings.env'")" ]; then
  ok "Ops + settings: một helper, hai lần merge"; else bad "Ops + settings"; fi

# 6. Thiếu SSH_KNOWN_HOSTS: dừng trước khi kết nối.
if ! run SSH_KNOWN_HOSTS= && [ ! -s "$TMP/log" ] && grep -q SSH_KNOWN_HOSTS "$TMP/out"; then
  ok "thiếu known_hosts: dừng"; else bad "thiếu known_hosts"; fi

# 7. DEPLOY_DIR tương đối hoặc có ký tự lạ: từ chối.
if ! run "DEPLOY_DIR=srv/app';rm -rf /" && ! grep -q "deploy.sh" "$TMP/log"; then
  ok "DEPLOY_DIR không hợp lệ: từ chối"; else bad "DEPLOY_DIR không hợp lệ"; fi

# 8. Thiếu một phần key Hermes: dừng, không rsync/deploy.
if ! run TELEGRAM_BOT_TOKEN=fake-bot && ! grep -q "^rsync" "$TMP/log"; then
  ok "key Hermes thiếu một phần: dừng trước khi deploy"; else bad "key Hermes thiếu một phần"; fi

# 9. TELEGRAM_OWNER_ID của Ops không phải chữ số: dừng trước khi merge/rsync/deploy.
if ! run TELEGRAM_OWNER_ID=owner TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token \
   && [ ! -e "$TMP/uploads/ops" ] && ! grep -q "^rsync" "$TMP/log" \
   && ! grep -q "merge-env-patch.sh'" "$TMP/log"; then
  ok "owner ID của Ops sai: dừng, không merge/rsync"; else bad "owner ID của Ops sai"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
