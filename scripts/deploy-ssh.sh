#!/usr/bin/env bash
# Deploy mã nguồn lên server: .github/workflows/deploy.yml gọi trên runner self-hosted (chạy NGAY trên
# server, DEPLOY_TRANSPORT=local); cũng chạy tay được từ máy dev qua SSH (mặc định).
#
# DEPLOY_TRANSPORT:
#   ssh   (mặc định) SSH vào server bằng sshpass -e; cần SSH_HOST, SSH_USER, SSHPASS, SSH_KNOWN_HOSTS.
#   local chạy ngay trên máy hiện tại (runner self-hosted = chính server production): không cần SSH_*,
#         không cần sshpass; lệnh chạy bằng bash tại chỗ, stdin giữ nguyên, rsync chép $SRC/ vào
#         $DEPLOY_DIR/src. DEPLOY_DIR mặc định $HOME/marketing-deploy của user đang chạy.
#
# Luồng ở CẢ HAI transport: kiểm tra tham số → (nếu có) ghi hermes.env → (nếu có) merge ops.env và
#        settings.env → rsync mã nguồn vào $DEPLOY_DIR/src → chạy scripts/deploy.sh (release theo SHA,
#        healthcheck, tự rollback). Validation, quyền file, umask và cách ghi nguyên tử giống hệt nhau.
#
# Ba file env đều được dựng thành "patch" trên runner rồi ghi qua stdin (không qua tham số, không vào
# log). hermes.env ghi cả file; ops.env và settings.env chỉ gồm các key CI quản lý và được
# scripts/merge-env-patch.sh merge TẠI CHỖ, nên mọi dòng khác được giữ nguyên.
#
# Biến môi trường:
#   DEPLOY_TRANSPORT     ssh (mặc định) hoặc local
#   SSH_HOST, SSH_USER   bắt buộc khi transport=ssh
#   SSHPASS              bắt buộc khi transport=ssh; sshpass -e đọc từ biến này, không lộ trên dòng lệnh
#   SSH_KNOWN_HOSTS      bắt buộc khi transport=ssh, kết quả `ssh-keyscan -p <port> <host>`; chặn giả mạo
#   SSH_PORT             tùy chọn (transport=ssh), mặc định 22
#   DEPLOY_DIR           tùy chọn, đường dẫn tuyệt đối; mặc định $HOME/marketing-deploy
#   DEPLOY_SHA           tùy chọn, mặc định git rev-parse HEAD
#   Key của Hermes       xem scripts/write-hermes-env.sh (không có thì giữ hermes.env đang có)
#   Key của Ops          xem scripts/write-ops-env.sh (merge vào ops.env đang có)
#   settings.env         xem scripts/write-settings-env.sh + infra/settings.env.managed (merge + backup)
# Không bao giờ in mật khẩu hay giá trị key.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
TRANSPORT="${DEPLOY_TRANSPORT:-ssh}"
SSH_PORT="${SSH_PORT:-22}"

case "$TRANSPORT" in
  ssh)
    missing=""
    for v in SSH_HOST SSH_USER SSHPASS SSH_KNOWN_HOSTS; do [ -n "${!v:-}" ] || missing="$missing $v"; done
    [ -z "$missing" ] || { echo "❌ Thiếu biến/secret:$missing"; exit 1; }
    [[ "$SSH_PORT" =~ ^[0-9]+$ ]] || { echo "❌ SSH_PORT phải là số"; exit 1; }
    [[ "$SSH_USER" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "❌ SSH_USER chứa ký tự không hợp lệ"; exit 1; }
    [[ "$SSH_HOST" =~ ^[A-Za-z0-9.:-]+$ ]] || { echo "❌ SSH_HOST chứa ký tự không hợp lệ"; exit 1; }
    for c in sshpass ssh rsync; do command -v "$c" >/dev/null || { echo "❌ Runner thiếu lệnh $c"; exit 1; }; done
    ;;
  local)
    for c in bash rsync; do command -v "$c" >/dev/null || { echo "❌ Máy chạy thiếu lệnh $c"; exit 1; }; done
    ;;
  *)
    echo "❌ DEPLOY_TRANSPORT không hợp lệ: $TRANSPORT (chỉ nhận ssh hoặc local)"; exit 1 ;;
esac

SHA="${DEPLOY_SHA:-$(git -C "$SRC" rev-parse HEAD)}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "❌ DEPLOY_SHA phải là SHA đầy đủ 40 ký tự"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

if [ "$TRANSPORT" = "ssh" ]; then
  printf '%s\n' "$SSH_KNOWN_HOSTS" >"$WORK/known_hosts"
  chmod 600 "$WORK/known_hosts"
  export SSHPASS

  SSH_OPTS=(-p "$SSH_PORT"
    -o "UserKnownHostsFile=$WORK/known_hosts" -o StrictHostKeyChecking=yes
    -o PubkeyAuthentication=no -o "PreferredAuthentications=password,keyboard-interactive"
    -o NumberOfPasswordPrompts=1 -o ConnectTimeout=20 -o ServerAliveInterval=30 -o LogLevel=ERROR)
  TARGET="$SSH_USER@$SSH_HOST"
  # "$@" là một chuỗi lệnh; ssh tự ghép các tham số bằng dấu cách nên cách gọi bên dưới không đổi.
  rsh() { sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$@"; }
  echo "▶ Kết nối $SSH_USER@<server>:$SSH_PORT (kiểm tra host key)"
else
  # Chạy tại chỗ: cùng đúng chuỗi lệnh như transport ssh, stdin giữ nguyên (dùng để ghi file/patch).
  rsh() { bash -c "$*"; }
  echo "▶ Chạy tại chỗ trên máy này (transport local, không SSH)"
fi

if [ -z "${DEPLOY_DIR:-}" ]; then
  deploy_home="$(rsh 'printf %s "$HOME"')"
  [ -n "$deploy_home" ] || { echo "❌ Không xác định được \$HOME để mặc định DEPLOY_DIR"; exit 1; }
  DEPLOY_DIR="$deploy_home/marketing-deploy"
fi
[[ "$DEPLOY_DIR" =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "❌ DEPLOY_DIR phải là đường dẫn tuyệt đối, chỉ gồm chữ/số . _ - /"; exit 1; }
STAGE="$DEPLOY_DIR/src"

# ---- Key của Hermes: dựng trên runner (thư mục tạm) rồi ghi qua stdin, không qua tham số ----
DEPLOY_DIR="$WORK/deploy" "$SRC/scripts/write-hermes-env.sh"
if [ -f "$WORK/deploy/shared/secrets/hermes.env" ]; then
  rsh "umask 077 && mkdir -p '$DEPLOY_DIR/shared/secrets' && chmod 700 '$DEPLOY_DIR/shared/secrets' \
    && cat > '$DEPLOY_DIR/shared/secrets/.hermes.env.tmp' \
    && mv -f '$DEPLOY_DIR/shared/secrets/.hermes.env.tmp' '$DEPLOY_DIR/shared/secrets/hermes.env'" \
    <"$WORK/deploy/shared/secrets/hermes.env"
  echo "✅ Đã cập nhật hermes.env (không in giá trị)"
fi

# ---- Key của Ops + settings.env: chỉ ghi các key CI quản lý; merge tại chỗ ----
DEPLOY_DIR="$WORK/deploy" "$SRC/scripts/write-ops-env.sh"
DEPLOY_DIR="$WORK/deploy" "$SRC/scripts/write-settings-env.sh"
OPS_PATCH="$WORK/deploy/shared/secrets/ops.env.patch"
SETTINGS_PATCH="$WORK/deploy/shared/settings.env.patch"

if [ -f "$OPS_PATCH" ] || [ -f "$SETTINGS_PATCH" ]; then
  # Cài helper merge (không chứa bí mật) một lần, qua stdin; dùng lại cho cả hai file.
  rsh "umask 077 && mkdir -p '$DEPLOY_DIR/shared/secrets' && chmod 700 '$DEPLOY_DIR/shared/secrets' \
    && cat > '$DEPLOY_DIR/shared/.merge-env-patch.sh.tmp' \
    && chmod 700 '$DEPLOY_DIR/shared/.merge-env-patch.sh.tmp' \
    && mv -f '$DEPLOY_DIR/shared/.merge-env-patch.sh.tmp' '$DEPLOY_DIR/shared/merge-env-patch.sh'" \
    <"$SRC/scripts/merge-env-patch.sh"
fi
if [ -f "$OPS_PATCH" ]; then
  rsh "umask 077 && '$DEPLOY_DIR/shared/merge-env-patch.sh' '$DEPLOY_DIR/shared/secrets/ops.env'" <"$OPS_PATCH"
  echo "✅ Đã merge ops.env (giữ nguyên key khác, không in giá trị)"
fi
if [ -f "$SETTINGS_PATCH" ]; then
  rsh "umask 077 && '$DEPLOY_DIR/shared/merge-env-patch.sh' '$DEPLOY_DIR/shared/settings.env' --backup --no-secrets" \
    <"$SETTINGS_PATCH"
  echo "✅ Đã merge settings.env (có backup, không in giá trị)"
fi

echo "▶ Đồng bộ mã nguồn ${SHA:0:7} vào $STAGE"
rsh "mkdir -p '$STAGE'"
if [ "$TRANSPORT" = "ssh" ]; then
  rsync -az --delete --exclude .git --exclude '*.env' --exclude __pycache__ \
    -e "sshpass -e ssh ${SSH_OPTS[*]}" "$SRC/" "$TARGET:$STAGE/"
else
  rsync -az --delete --exclude .git --exclude '*.env' --exclude __pycache__ \
    "$SRC/" "$STAGE/"
fi

echo "▶ Chạy deploy.sh"
rsh "GITHUB_SHA='$SHA' DEPLOY_DIR='$DEPLOY_DIR' bash '$STAGE/scripts/deploy.sh'"
