#!/usr/bin/env bash
# Kiểm thử scripts/deploy-ssh.sh bằng stub sshpass/ssh/rsync và thư mục tạm:
#   - transport ssh (mặc định): không kết nối server thật, không dùng key thật;
#   - transport local: chạy trên một bản sao repo trong thư mục tạm (scripts/deploy.sh là stub),
#     nên không chạy docker/deploy thật; ssh/sshpass bị cấm và ghi log nếu bị gọi.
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

# ---- Transport local: chạy tại chỗ (runner self-hosted), không SSH, không sshpass ----------------
# Bản sao repo tối thiểu: SRC của deploy-ssh.sh là thư mục cha của chính nó, nên bản sao dùng
# scripts/deploy.sh stub (không chạy docker, không đụng bản deploy thật trên máy). Stub ghi log và
# `env` NGAY CẠNH nó (không nhận đường dẫn qua env) để chứng minh env của job không lọt vào.
make_repo() {  # $1 = thư mục repo tối thiểu (SRC)
  local dir="$1" f
  mkdir -p "$dir/scripts" "$dir/.git" "$dir/infra/secrets"
  for f in deploy-ssh.sh write-hermes-env.sh write-ops-env.sh write-settings-env.sh merge-env-patch.sh; do
    cp "$ROOT/scripts/$f" "$dir/scripts/$f"
  done
  cp "$ROOT/infra/secrets/hermes.env.example" "$ROOT/infra/secrets/ops.env.example" "$dir/infra/secrets/"
  cp "$ROOT/infra/settings.env.managed" "$ROOT/infra/settings.env.example" "$dir/infra/"
  printf 'khong duoc chep\n' >"$dir/.git/config"
  cat >"$dir/scripts/deploy.sh" <<'STUB'
#!/usr/bin/env bash
here="$(cd "$(dirname "$0")" && pwd)"
printf 'deploy-stub sha=%s dir=%s\n' "${GITHUB_SHA:-}" "${DEPLOY_DIR:-}" >>"$here/deploy.log"
env | sort >"$here/deploy-env.txt"
STUB
  chmod +x "$dir/scripts/deploy.sh"
}

REPO="$TMP/repo"; make_repo "$REPO"
printf 'KHONG_DUOC_CHEP=1\n' >"$REPO/leak.env"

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

# env thật nhưng ghi lại argv: chứng minh DOCKERHUB_TOKEN không nằm trên dòng lệnh của lệnh nào.
LOCAL_BIN="$TMP/local-bin"; mkdir -p "$LOCAL_BIN"
cat >"$LOCAL_BIN/env" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB_ARGV_LOG"
exec /usr/bin/env "$@"
STUB
chmod +x "$LOCAL_BIN/env"

mode_of() {
  case "$(uname -s)" in
    Darwin) stat -f %Lp "$1" ;;
    *) stat -c %a "$1" ;;
  esac
}

LOCAL_HOME="$TMP/home"
TARGET="$LOCAL_HOME/target"   # DEPLOY_DIR phải nằm dưới $HOME
prepare_local() {  # thư mục đích có sẵn file do người vận hành tự thêm, để kiểm merge giữ nguyên
  rm -rf "$TARGET"
  mkdir -p "$TARGET/shared/secrets"
  printf '# giu nguyen chu thich\nGIU_NGUYEN=1\nTELEGRAM_CHANNEL_CHAT_ID=cu\n' >"$TARGET/shared/settings.env"
  printf 'GIU_OPS=1\n' >"$TARGET/shared/secrets/ops.env"
}
run_local_script() {  # $1 = deploy-ssh.sh cần chạy; còn lại: KEY=VALUE bổ sung
  local script="$1"; shift
  : >"$TMP/forbidden.log"
  : >"$TMP/argv.log"
  env -i PATH="$FORBIDDEN:$LOCAL_BIN:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" HOME="$LOCAL_HOME" \
    STUB_FORBIDDEN_LOG="$TMP/forbidden.log" STUB_ARGV_LOG="$TMP/argv.log" \
    DEPLOY_TRANSPORT=local DEPLOY_SHA="$SHA" "$@" \
    bash "$script" >"$TMP/out" 2>&1
}
run_local() {  # tham số: KEY=VALUE bổ sung; ca gọi tự đặt DEPLOY_DIR hoặc để trống để dùng $HOME
  run_local_script "$REPO/scripts/deploy-ssh.sh" "$@"
}

# 10. Local đủ key: không cần SSH_*, không gọi ssh/sshpass; rsync chép mã nguồn (giữ excludes),
#     ghi env/merge tại chỗ với quyền 600/700, giữ dòng không do CI quản lý, rồi chạy deploy.sh.
#     Thêm secret/biến settings.env vào env của job để chứng minh chúng KHÔNG tới deploy.sh;
#     các biến tùy chọn cho registry thì CÓ tới deploy.sh và token không bị in.
prepare_local
if run_local DEPLOY_DIR="$TARGET" "${HERMES[@]}" "${OPS[@]}" "${SETTINGS[@]}" \
     PACKAGES_ROOT=/khong-duoc-lot VIDEO_FACTORY_DIR=/khong-duoc-lot \
     DOCKERHUB_USERNAME=fake-hub-user DOCKERHUB_TOKEN=fake-hub-token REGISTRY_MIRROR=fake-mirror.example \
   && [ "$(cat "$TARGET/src/scripts/deploy.log")" = "deploy-stub sha=$SHA dir=$TARGET" ] \
   && [ -f "$TARGET/src/scripts/deploy.sh" ] \
   && [ ! -e "$TARGET/src/.git" ] && [ ! -e "$TARGET/src/leak.env" ] \
   && [ "$(mode_of "$TARGET/shared/secrets")" = "700" ] \
   && [ "$(mode_of "$TARGET/shared/secrets/hermes.env")" = "600" ] \
   && [ "$(mode_of "$TARGET/shared/secrets/ops.env")" = "600" ] \
   && [ "$(mode_of "$TARGET/shared/settings.env")" = "600" ] \
   && grep -q "^GITHUB_TOKEN=fake-gh$" "$TARGET/shared/secrets/hermes.env" \
   && grep -q "^TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token$" "$TARGET/shared/secrets/ops.env" \
   && grep -q "^GIU_OPS=1$" "$TARGET/shared/secrets/ops.env" \
   && grep -q "^APPROVAL_ENABLED=1$" "$TARGET/shared/settings.env" \
   && grep -q "^GIU_NGUYEN=1$" "$TARGET/shared/settings.env" \
   && compgen -G "$TARGET/shared/settings.env.bak-*" >/dev/null \
   && [ ! -s "$TMP/forbidden.log" ] \
   && [ -s "$TMP/argv.log" ] && ! grep -q "fake-hub-token" "$TMP/argv.log" \
   && grep -q "transport local" "$TMP/out" \
   && ! grep -q "fake-" "$TMP/out"; then
  ok "local: chép mã nguồn, ghi env tại chỗ, không SSH, token không vào argv"; else bad "local: luồng đầy đủ"; fi

# 10b. Môi trường sạch: deploy.sh phải thấy đúng biến hạ tầng, và KHÔNG thấy secret/biến settings.env
#      của job (nếu lọt, docker compose sẽ nhận secret và biến rỗng ghi đè shared/settings.env).
DEPLOY_ENV="$TARGET/src/scripts/deploy-env.txt"
if [ -s "$DEPLOY_ENV" ] \
   && grep -q "^GITHUB_SHA=$SHA$" "$DEPLOY_ENV" \
   && grep -q "^DEPLOY_DIR=$TARGET$" "$DEPLOY_ENV" \
   && grep -q "^HOME=$LOCAL_HOME$" "$DEPLOY_ENV" \
   && grep -q "^DOCKERHUB_USERNAME=fake-hub-user$" "$DEPLOY_ENV" \
   && grep -q "^DOCKERHUB_TOKEN=fake-hub-token$" "$DEPLOY_ENV" \
   && grep -q "^REGISTRY_MIRROR=fake-mirror.example$" "$DEPLOY_ENV" \
   && ! grep -qE '^(PACKAGES_ROOT|VIDEO_FACTORY_DIR|TELEGRAM_BOT_TOKEN|OPENROUTER_API_KEY|HERMES_GITHUB_TOKEN|TELEGRAM_CHANNEL_BOT_TOKEN|TELEGRAM_CHANNEL_CHAT_ID|MODEL_CHEAP|APPROVAL_ENABLED)=' "$DEPLOY_ENV"; then
  ok "local: deploy.sh chạy trong môi trường sạch (không lộ secret/biến settings.env)"; else bad "local: môi trường sạch"; fi

# 11. Local không đặt DEPLOY_DIR: mặc định $HOME/marketing-deploy của user đang chạy.
rm -rf "$LOCAL_HOME"; mkdir -p "$LOCAL_HOME"
if run_local && [ "$(cat "$LOCAL_HOME/marketing-deploy/src/scripts/deploy.log")" = "deploy-stub sha=$SHA dir=$LOCAL_HOME/marketing-deploy" ] \
   && [ -f "$LOCAL_HOME/marketing-deploy/src/scripts/deploy.sh" ] \
   && [ ! -s "$TMP/forbidden.log" ]; then
  ok "local: DEPLOY_DIR mặc định \$HOME/marketing-deploy"; else bad "local: DEPLOY_DIR mặc định"; fi

# 12. Local vẫn từ chối DEPLOY_DIR tương đối: dừng trước rsync và trước deploy.sh.
prepare_local
if ! run_local DEPLOY_DIR=srv/app && [ ! -e "$TARGET/src" ] && grep -q "DEPLOY_DIR" "$TMP/out"; then
  ok "local: DEPLOY_DIR không hợp lệ bị từ chối"; else bad "local: DEPLOY_DIR không hợp lệ"; fi

# 12b. Chuẩn hoá DEPLOY_DIR: '..', '.', '//', '/' cuối, chính $HOME và ngoài $HOME đều bị từ chối
#      TRƯỚC khi rsync --delete chạy.
for bad_dir in "$LOCAL_HOME/../x" "$LOCAL_HOME/./x" "$LOCAL_HOME//x" "$LOCAL_HOME/x/" \
               "$LOCAL_HOME" "$TMP/ngoai-home"; do
  prepare_local
  if run_local DEPLOY_DIR="$bad_dir" "${OPS[@]}"; then
    bad "local: từ chối DEPLOY_DIR '$bad_dir' (vẫn chạy)"
  elif [ -e "$TARGET/src" ]; then
    bad "local: từ chối DEPLOY_DIR '$bad_dir' (đã rsync)"
  elif ! grep -q "DEPLOY_DIR" "$TMP/out"; then
    bad "local: từ chối DEPLOY_DIR '$bad_dir' (không báo lỗi)"
  else
    ok "local: từ chối DEPLOY_DIR '$bad_dir'"
  fi
done

# 12c. $DEPLOY_DIR/src trùng $SRC: từ chối (rsync --delete giữa hai đường dẫn bằng nhau).
make_repo "$TMP/eq/src"
if run_local_script "$TMP/eq/src/scripts/deploy-ssh.sh" HOME="$TMP" DEPLOY_DIR="$TMP/eq"; then
  bad "local: chặn STAGE trùng SRC (vẫn chạy)"
elif [ -e "$TMP/eq/src/scripts/deploy.log" ] || ! grep -q "SRC" "$TMP/out"; then
  bad "local: chặn STAGE trùng SRC"
else
  ok "local: chặn STAGE trùng SRC"
fi

# 12d. $DEPLOY_DIR/src nằm TRONG $SRC: từ chối.
if run_local_script "$REPO/scripts/deploy-ssh.sh" HOME="$TMP" DEPLOY_DIR="$REPO/sub"; then
  bad "local: chặn STAGE nằm trong SRC (vẫn chạy)"
elif [ -e "$REPO/sub" ] || ! grep -q "SRC" "$TMP/out"; then
  bad "local: chặn STAGE nằm trong SRC"
else
  ok "local: chặn STAGE nằm trong SRC"
fi

# 12e. $SRC nằm TRONG $DEPLOY_DIR/src: từ chối.
make_repo "$TMP/cont/src/repo"
if run_local_script "$TMP/cont/src/repo/scripts/deploy-ssh.sh" HOME="$TMP" DEPLOY_DIR="$TMP/cont"; then
  bad "local: chặn SRC nằm trong STAGE (vẫn chạy)"
elif [ -e "$TMP/cont/src/repo/scripts/deploy.log" ] || ! grep -q "SRC" "$TMP/out"; then
  bad "local: chặn SRC nằm trong STAGE"
else
  ok "local: chặn SRC nằm trong STAGE"
fi

# 13. Local vẫn dừng khi key Hermes thiếu một phần (không rsync, không deploy).
prepare_local
if ! run_local DEPLOY_DIR="$TARGET" TELEGRAM_BOT_TOKEN=fake-bot \
   && [ ! -e "$TARGET/src/scripts/deploy.sh" ]; then
  ok "local: key Hermes thiếu một phần thì dừng"; else bad "local: key Hermes thiếu một phần"; fi

# 14. DEPLOY_TRANSPORT lạ: từ chối, không chạy gì.
prepare_local
if ! run_local DEPLOY_TRANSPORT=bogus DEPLOY_DIR="$TARGET" \
   && [ ! -e "$TARGET/src" ] && grep -q "DEPLOY_TRANSPORT" "$TMP/out"; then
  ok "transport không hợp lệ: từ chối"; else bad "transport không hợp lệ"; fi

# 15. Local không cần SSHPASS: thiếu hẳn biến vẫn chạy (đã kiểm ở ca 10), còn transport ssh vẫn đòi.
if ! run SSH_HOST=example.test SSH_USER=deploy SSHPASS= DEPLOY_SHA="$SHA" SSH_KNOWN_HOSTS="example.test ssh-ed25519 AAAAfake" \
   && grep -q SSHPASS "$TMP/out"; then
  ok "ssh: thiếu SSHPASS thì dừng"; else bad "ssh: thiếu SSHPASS"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
