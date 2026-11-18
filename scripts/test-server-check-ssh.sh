#!/usr/bin/env bash
# Kiểm thử scripts/server-check-ssh.sh bằng bản sao repo trong thư mục tạm và stub sshpass/ssh:
#   - transport local (runner self-hosted): chạy script kiểm tra giả NGAY TẠI CHỖ, không cần SSH_*,
#     không sshpass, không docker, không vào server thật;
#   - transport ssh (mặc định): vẫn đi qua sshpass với host key nghiêm ngặt, script chép qua stdin.
# Cũng kiểm tra tên kiểm tra mới prompt-ab: dispatch, hai thư mục AB_BRIEFS_DIR/AB_REPO_DIR đi qua
# transport local, và cách scripts/server-prompt-ab-check.sh từ chối danh sách brief sai định dạng
# (chạy phần kiểm tra tham số, không gọi docker).
# Dùng: bash scripts/test-server-check-ssh.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Bản sao repo tối thiểu: SRC của script là thư mục cha của chính nó, nên script kiểm tra được thay
# bằng stub (không chạy docker, không đọc trạng thái thật của máy). Stub ghi `env` vào đường dẫn
# nhúng sẵn lúc tạo file, vì env của job KHÔNG được đi qua transport local.
REPO="$TMP/repo"
mkdir -p "$REPO/scripts"
cp "$ROOT/scripts/server-check-ssh.sh" "$REPO/scripts/"
CHECK_ENV_FILE="$TMP/check-env.txt"
cat >"$REPO/scripts/server-voice-check.sh" <<STUB
#!/usr/bin/env bash
env | sort >"$CHECK_ENV_FILE"
printf 'voice-check args=%s deploy_dir=%s\n' "\$*" "\${DEPLOY_DIR:-}" >>"$TMP/args"
printf '=====REPORT-BEGIN=====\n### voice ok\n=====REPORT-END=====\n'
STUB
cat >"$REPO/scripts/server-hardware-check.sh" <<'STUB'
#!/usr/bin/env bash
printf '=====REPORT-BEGIN=====\n### hardware fail\n=====REPORT-END=====\n'
exit 3
STUB
cat >"$REPO/scripts/server-prompt-ab-check.sh" <<STUB
#!/usr/bin/env bash
printf 'prompt-ab args=%s briefs=%s repo=%s\n' "\$*" "\${AB_BRIEFS_DIR:-}" "\${AB_REPO_DIR:-}" >>"$TMP/args"
printf '=====REPORT-BEGIN=====\n### prompt-ab ok\n=====REPORT-END=====\n'
STUB
chmod +x "$REPO/scripts/"*.sh
mkdir -p "$TMP/home"

# ssh/sshpass bị cấm ở transport local: nếu bị gọi thì ghi log và thoát 99.
FORBIDDEN="$TMP/forbidden"; mkdir -p "$FORBIDDEN"
for c in ssh sshpass; do
  cat >"$FORBIDDEN/$c" <<STUB
#!/usr/bin/env bash
printf '%s\n' "\$*" >>"$TMP/forbidden.log"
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

# HOME=$TMP để mọi DEPLOY_DIR dưới đây nằm dưới $HOME; PACKAGES_ROOT/TELEGRAM_BOT_TOKEN giả lập
# env của job (biến settings.env + secret) để chứng minh transport local không chuyển chúng đi.
run_local() {  # $@ = tham số cho script kiểm tra
  : >"$TMP/args"; : >"$TMP/forbidden.log"; : >"$CHECK_ENV_FILE"
  env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" \
    PACKAGES_ROOT=/khong-duoc-lot VIDEO_FACTORY_DIR=/khong-duoc-lot TELEGRAM_BOT_TOKEN=fake-secret-token \
    DEPLOY_TRANSPORT=local DEPLOY_DIR="$TMP/deploy" REPORT_FILE="$TMP/report.md" \
    bash "$REPO/scripts/server-check-ssh.sh" "$@" >"$TMP/out" 2>&1
}

# prompt-ab cần thêm AB_BRIEFS/AB_BRIEFS_DIR/AB_REPO_DIR; $1 = danh sách Issue, $2/$3 = hai thư mục,
# phần còn lại là tham số cho script kiểm tra.
run_local_ab() {
  local briefs="$1" briefs_dir="$2" repo_dir="$3"
  shift 3
  : >"$TMP/args"; : >"$TMP/forbidden.log"; : >"$CHECK_ENV_FILE"
  env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" \
    DEPLOY_TRANSPORT=local DEPLOY_DIR="$TMP/deploy" REPORT_FILE="$TMP/report.md" \
    AB_BRIEFS="$briefs" AB_BRIEFS_DIR="$briefs_dir" AB_REPO_DIR="$repo_dir" \
    bash "$REPO/scripts/server-check-ssh.sh" prompt-ab "$@" >"$TMP/out" 2>&1
}

# 1. Local: không cần SSH_*/SSHPASS, chạy script tại chỗ, truyền tham số và DEPLOY_DIR, ghi báo cáo.
if run_local voice check-1 120 1 \
   && grep -q "voice ok" "$TMP/report.md" \
   && grep -q "args=check-1 120 1 deploy_dir=$TMP/deploy" "$TMP/args" \
   && [ ! -s "$TMP/forbidden.log" ] \
   && grep -q "transport local" "$TMP/out"; then
  ok "local: chạy tại chỗ, đủ tham số, không SSH"; else bad "local: chạy tại chỗ"; fi

# 1b. Môi trường sạch: kiểm tra thấy HOME/DEPLOY_DIR, KHÔNG thấy secret hay biến settings.env của job.
if [ -s "$CHECK_ENV_FILE" ] \
   && grep -q "^HOME=$TMP$" "$CHECK_ENV_FILE" \
   && grep -q "^DEPLOY_DIR=$TMP/deploy$" "$CHECK_ENV_FILE" \
   && ! grep -qE '^(PACKAGES_ROOT|VIDEO_FACTORY_DIR|TELEGRAM_BOT_TOKEN)=' "$CHECK_ENV_FILE"; then
  ok "local: kiểm tra chạy trong môi trường sạch (không lộ secret/biến settings.env)"; else bad "local: môi trường sạch"; fi

# 1c. prompt-ab: tên kiểm tra mới được dispatch và hai thư mục đi qua transport local.
mkdir -p "$TMP/ab-briefs" "$TMP/ab-repo"
if run_local_ab "346,347,360,332,345" "$TMP/ab-briefs" "$TMP/ab-repo" check-ab 120 1 \
   && grep -q "prompt-ab args=check-ab 120 1 briefs=$TMP/ab-briefs repo=$TMP/ab-repo" "$TMP/args" \
   && grep -q "prompt-ab ok" "$TMP/report.md" \
   && [ ! -s "$TMP/forbidden.log" ]; then
  ok "prompt-ab: dispatch, chuyển thư mục brief và repo"; else bad "prompt-ab: dispatch"; fi

# 1d. prompt-ab: danh sách briefs sai (không phải 1–5 số Issue cách nhau dấu phẩy) bị chặn trước
# khi chạy kiểm tra.
for briefs in "346," "346,347,360,332,345,999" "346 347" "abc" "" "346,,347"; do
  if run_local_ab "$briefs" "$TMP/ab-briefs" "$TMP/ab-repo" tag 120 1; then
    bad "prompt-ab: briefs '$briefs' vẫn chạy"
  elif grep -q "AB_BRIEFS" "$TMP/out" && [ ! -s "$TMP/args" ]; then
    ok "prompt-ab: từ chối briefs '$briefs'"; else bad "prompt-ab: briefs '$briefs'"; fi
done

# 1e. server-prompt-ab-check.sh: thư mục brief sai định dạng bị từ chối trước khi gọi docker.
AB_SCRIPT="$ROOT/scripts/server-prompt-ab-check.sh"
[ -f "$AB_SCRIPT" ] || { echo "FAIL: thiếu scripts/server-prompt-ab-check.sh"; exit 1; }
AB_BRIEFS="$TMP/ab-real-briefs"
AB_REPO="$TMP/ab-real-repo"
mkdir -p "$AB_BRIEFS" "$AB_REPO/services/ops/content" "$TMP/ab-empty-repo"
printf '# mã mới\n' >"$AB_REPO/services/ops/content/text_pipeline.py"
ab_check() {  # $1 = thư mục brief; chạy phần kiểm tra tham số của script thật
  env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR="$1" AB_REPO_DIR="$AB_REPO" \
    bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1
}
printf 'content_id: vn-1\n' >"$AB_BRIEFS/brief-a.yaml"
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "brief-<số Issue>.yaml" "$TMP/out"; then
  ok "prompt-ab: tên brief sai bị từ chối"; else bad "prompt-ab: tên brief sai (rc=$rc)"; fi

rm -f "$AB_BRIEFS"/*.yaml
for n in 1 2 3 4 5 6; do printf 'content_id: vn-%s\n' "$n" >"$AB_BRIEFS/brief-$n.yaml"; done
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "Tối đa 5 brief" "$TMP/out"; then
  ok "prompt-ab: quá 5 brief bị từ chối"; else bad "prompt-ab: quá 5 brief (rc=$rc)"; fi

rm -f "$AB_BRIEFS"/*.yaml
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "Không có tệp brief" "$TMP/out"; then
  ok "prompt-ab: thư mục brief rỗng bị từ chối"; else bad "prompt-ab: brief rỗng (rc=$rc)"; fi

printf 'content_id: vn-1\n' >"$AB_BRIEFS/brief-1.yaml"
head -c 65537 /dev/zero | tr '\0' 'a' >>"$AB_BRIEFS/brief-1.yaml"
rc=0; ab_check "$AB_BRIEFS" || rc=$?
if [ "$rc" = "2" ] && grep -q "64 KB" "$TMP/out"; then
  ok "prompt-ab: brief quá 64 KB bị từ chối"; else bad "prompt-ab: brief quá 64 KB (rc=$rc)"; fi

rc=0
env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR=relative AB_REPO_DIR="$AB_REPO" \
  bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ] && grep -q "AB_BRIEFS_DIR" "$TMP/out"; then
  ok "prompt-ab: AB_BRIEFS_DIR tương đối bị từ chối"; else bad "prompt-ab: AB_BRIEFS_DIR (rc=$rc)"; fi

rc=0
env -i PATH="$PATH_BASE" HOME="$TMP" AB_BRIEFS_DIR="$AB_BRIEFS" AB_REPO_DIR="$TMP/ab-empty-repo" \
  bash "$AB_SCRIPT" tag 120 1 >"$TMP/out" 2>&1 || rc=$?
if [ "$rc" = "2" ] && grep -q "text_pipeline.py" "$TMP/out"; then
  ok "prompt-ab: AB_REPO_DIR thiếu mã mới bị từ chối"; else bad "prompt-ab: AB_REPO_DIR (rc=$rc)"; fi

# 2. Local: mã thoát của script kiểm tra được giữ nguyên, báo cáo vẫn ghi dù thất bại.
rc=0; run_local hardware tag 60 0 || rc=$?
if [ "$rc" = "3" ] && grep -q "hardware fail" "$TMP/report.md" && [ ! -s "$TMP/forbidden.log" ]; then
  ok "local: giữ mã thoát của kiểm tra"; else bad "local: mã thoát (nhận $rc)"; fi

# 3. Local: DEPLOY_DIR tương đối bị từ chối trước khi chạy kiểm tra.
: >"$TMP/args"
if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" DEPLOY_TRANSPORT=local \
   DEPLOY_DIR=srv/app REPORT_FILE="$TMP/report.md" \
   bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1; then
  bad "local: DEPLOY_DIR không hợp lệ vẫn chạy"
elif grep -q "DEPLOY_DIR" "$TMP/out" && [ ! -s "$TMP/args" ]; then
  ok "local: DEPLOY_DIR không hợp lệ bị từ chối"; else bad "local: DEPLOY_DIR không hợp lệ"; fi

# 3b. '..', '.', '//', '/' cuối, chính $HOME và ngoài $HOME đều bị từ chối trước khi chạy kiểm tra.
for bad_dir in "$TMP/../x" "$TMP/./x" "$TMP//x" "$TMP/x/" "$TMP" "/tmp/ngoai-home"; do
  : >"$TMP/args"
  if env -i PATH="$FORBIDDEN:$PATH_BASE" HOME="$TMP" DEPLOY_TRANSPORT=local \
       DEPLOY_DIR="$bad_dir" REPORT_FILE="$TMP/report.md" \
       bash "$REPO/scripts/server-check-ssh.sh" voice tag 60 0 >"$TMP/out" 2>&1; then
    bad "local: từ chối DEPLOY_DIR '$bad_dir' (vẫn chạy)"
  elif ! grep -q "DEPLOY_DIR" "$TMP/out" || [ -s "$TMP/args" ]; then
    bad "local: từ chối DEPLOY_DIR '$bad_dir'"
  else
    ok "local: từ chối DEPLOY_DIR '$bad_dir'"
  fi
done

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
