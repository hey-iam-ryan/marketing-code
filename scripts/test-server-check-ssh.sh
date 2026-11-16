#!/usr/bin/env bash
# Kiểm thử scripts/server-check-ssh.sh bằng bản sao repo trong thư mục tạm và stub sshpass/ssh:
#   - transport local (runner self-hosted): chạy script kiểm tra giả NGAY TẠI CHỖ, không cần SSH_*,
#     không sshpass, không docker, không vào server thật;
#   - transport ssh (mặc định): vẫn đi qua sshpass với host key nghiêm ngặt, script chép qua stdin.
# Dùng: bash scripts/test-server-check-ssh.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Bản sao repo tối thiểu: SRC của script là thư mục cha của chính nó, nên script kiểm tra được thay
# bằng stub (không chạy docker, không đọc trạng thái thật của máy).
REPO="$TMP/repo"
mkdir -p "$REPO/scripts"
cp "$ROOT/scripts/server-check-ssh.sh" "$REPO/scripts/"
cat >"$REPO/scripts/server-voice-check.sh" <<'STUB'
#!/usr/bin/env bash
printf 'voice-check args=%s deploy_dir=%s\n' "$*" "${DEPLOY_DIR:-}" >>"$STUB_ARGS"
printf '=====REPORT-BEGIN=====\n### voice ok\n=====REPORT-END=====\n'
STUB
cat >"$REPO/scripts/server-hardware-check.sh" <<'STUB'
#!/usr/bin/env bash
printf '=====REPORT-BEGIN=====\n### hardware fail\n=====REPORT-END=====\n'
exit 3
STUB
chmod +x "$REPO/scripts/"*.sh
mkdir -p "$TMP/home"

# ssh/sshpass bị cấm ở transport local: nếu bị gọi thì ghi log và thoát 99.
FORBIDDEN="$TMP/forbidden"; mkdir -p "$FORBIDDEN"
for c in ssh sshpass; do
  cat >"$FORBIDDEN/$c" <<'STUB'
#!/usr/bin/env bash
printf '%s %s\n' "$(basename "$0")" "$*" >>"$STUB_FORBIDDEN_LOG"
exit 99
STUB
  chmod +x "$FORBIDDEN/$c"
done

# sshpass giả cho transport ssh: ghi argv, đòi có SSHPASS (không in giá trị), đọc script từ stdin
# rồi in báo cáo giả.
BIN="$TMP/bin"; mkdir -p "$BIN"
cat >"$BIN/sshpass" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB_LOG"
[ -n "${SSHPASS:-}" ] || { echo "stub: SSHPASS trống" >&2; exit 9; }
cat >"$STUB_STDIN"
printf '=====REPORT-BEGIN=====\n### ssh fake ok\n=====REPORT-END=====\n'
STUB
chmod +x "$BIN/sshpass"

PATH_BASE="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PASS=0
FAIL=0
ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$TMP/out" 2>/dev/null || true; }

run_local() {  # $@ = tham số cho script kiểm tra
  : >"$TMP/args"; : >"$TMP/forbidden.log"
  env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP/home" \
    DEPLOY_TRANSPORT=local DEPLOY_DIR="$TMP/deploy" REPORT_FILE="$TMP/report.md" \
    STUB_ARGS="$TMP/args" STUB_FORBIDDEN_LOG="$TMP/forbidden.log" \
    bash "$REPO/scripts/server-check-ssh.sh" "$@" >"$TMP/out" 2>&1
}

# 1. Local: không cần SSH_*/SSHPASS, chạy script tại chỗ, truyền tham số và DEPLOY_DIR, ghi báo cáo.
if run_local voice check-1 120 1 \
   && grep -q "voice ok" "$TMP/report.md" \
   && grep -q "args=check-1 120 1 deploy_dir=$TMP/deploy" "$TMP/args" \
   && [ ! -s "$TMP/forbidden.log" ] \
   && grep -q "transport local" "$TMP/out"; then
  ok "local: chạy tại chỗ, đủ tham số, không SSH"; else bad "local: chạy tại chỗ"; fi

# 2. Local: mã thoát của script kiểm tra được giữ nguyên, báo cáo vẫn ghi dù thất bại.
rc=0; run_local hardware tag 60 0 || rc=$?
if [ "$rc" = "3" ] && grep -q "hardware fail" "$TMP/report.md" && [ ! -s "$TMP/forbidden.log" ]; then
  ok "local: giữ mã thoát của kiểm tra"; else bad "local: mã thoát (nhận $rc)"; fi

# 3. Local: DEPLOY_DIR tương đối bị từ chối trước khi chạy kiểm tra.
: >"$TMP/args"
if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP/home" DEPLOY_TRANSPORT=local \
   DEPLOY_DIR=srv/app REPORT_FILE="$TMP/report.md" STUB_ARGS="$TMP/args" \
   bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1; then
  bad "local: DEPLOY_DIR không hợp lệ vẫn chạy"
elif grep -q "DEPLOY_DIR" "$TMP/out" && [ ! -s "$TMP/args" ]; then
  ok "local: DEPLOY_DIR không hợp lệ bị từ chối"; else bad "local: DEPLOY_DIR không hợp lệ"; fi

# 4. Transport lạ: từ chối, không chạy kiểm tra.
: >"$TMP/args"
if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP/home" DEPLOY_TRANSPORT=bogus \
   REPORT_FILE="$TMP/report.md" STUB_ARGS="$TMP/args" \
   bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1; then
  bad "transport không hợp lệ vẫn chạy"
elif grep -q "DEPLOY_TRANSPORT" "$TMP/out" && [ ! -s "$TMP/args" ]; then
  ok "transport không hợp lệ: từ chối"; else bad "transport không hợp lệ"; fi

# 5. Kiểm tra không hỗ trợ và tham số lạ vẫn bị chặn trước khi vào transport (mã thoát 2).
rc=0; env -i PATH="$PATH_BASE" HOME="$TMP/home" \
  bash "$REPO/scripts/server-check-ssh.sh" bogus tag 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ]; then ok "kiểm tra không hỗ trợ: thoát 2"; else bad "kiểm tra không hỗ trợ (nhận $rc)"; fi
rc=0; env -i PATH="$PATH_BASE" HOME="$TMP/home" \
  bash "$REPO/scripts/server-check-ssh.sh" voice Bad_ARG 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ]; then ok "tham số lạ: thoát 2"; else bad "tham số lạ (nhận $rc)"; fi

# 6. Transport ssh vẫn như cũ: cần SSH_*, host key nghiêm ngặt, script chép qua stdin, không lộ mật khẩu.
: >"$TMP/log"
rc=0
env -i PATH="$BIN:$PATH_BASE" HOME="$TMP/home" \
  SSH_HOST=example.test SSH_USER=deploy SSHPASS=pw-secret-xyz SSH_PORT=2222 \
  SSH_KNOWN_HOSTS="example.test ssh-ed25519 AAAAfake" \
  REPORT_FILE="$TMP/report-ssh.md" STUB_LOG="$TMP/log" STUB_STDIN="$TMP/stdin.sh" \
  bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "0" ] && grep -q -- "-p 2222" "$TMP/log" \
   && grep -q "StrictHostKeyChecking=yes" "$TMP/log" \
   && grep -q "UserKnownHostsFile=" "$TMP/log" \
   && grep -q "voice-check args" "$TMP/stdin.sh" \
   && grep -q "ssh fake ok" "$TMP/report-ssh.md" \
   && ! grep -q "pw-secret-xyz" "$TMP/log" "$TMP/out"; then
  ok "ssh: sshpass, host key nghiêm ngặt, script qua stdin"; else bad "ssh: transport ssh (rc=$rc)"; fi

# 7. Transport ssh thiếu SSH_HOST: dừng trước khi kết nối.
rc=0
env -i PATH="$BIN:$PATH_BASE" HOME="$TMP/home" REPORT_FILE="$TMP/report-ssh.md" \
  bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "1" ] && grep -q "SSH_HOST" "$TMP/out"; then
  ok "ssh: thiếu SSH_HOST thì dừng"; else bad "ssh: thiếu SSH_HOST (nhận $rc)"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
