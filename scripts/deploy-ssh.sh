#!/usr/bin/env bash
# Deploy từ runner của GitHub lên server qua SSH bằng mật khẩu (sshpass).
# Được gọi bởi .github/workflows/deploy.yml; cũng chạy tay được từ máy dev.
#
# Luồng: kiểm tra host key → (nếu có) đẩy hermes.env lên server qua stdin → rsync mã nguồn vào
#        $DEPLOY_DIR/src → chạy scripts/deploy.sh ngay trên server (release, healthcheck, rollback).
#
# Biến môi trường:
#   SSH_HOST, SSH_USER   bắt buộc
#   SSHPASS              bắt buộc, mật khẩu SSH (sshpass -e đọc từ biến này, không lộ trên dòng lệnh)
#   SSH_KNOWN_HOSTS      bắt buộc, kết quả `ssh-keyscan -p <port> <host>`; chặn giả mạo server
#   SSH_PORT             tùy chọn, mặc định 22
#   DEPLOY_DIR           tùy chọn, đường dẫn tuyệt đối trên server; mặc định $HOME/marketing-deploy của SSH_USER
#   DEPLOY_SHA           tùy chọn, mặc định git rev-parse HEAD
#   Key của Hermes       xem scripts/write-hermes-env.sh (không có thì giữ hermes.env đang có trên server)
# Không bao giờ in mật khẩu hay giá trị key.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
SSH_PORT="${SSH_PORT:-22}"

missing=""
for v in SSH_HOST SSH_USER SSHPASS SSH_KNOWN_HOSTS; do [ -n "${!v:-}" ] || missing="$missing $v"; done
[ -z "$missing" ] || { echo "❌ Thiếu biến/secret:$missing"; exit 1; }
[[ "$SSH_PORT" =~ ^[0-9]+$ ]] || { echo "❌ SSH_PORT phải là số"; exit 1; }
[[ "$SSH_USER" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "❌ SSH_USER chứa ký tự không hợp lệ"; exit 1; }
[[ "$SSH_HOST" =~ ^[A-Za-z0-9.:-]+$ ]] || { echo "❌ SSH_HOST chứa ký tự không hợp lệ"; exit 1; }
for c in sshpass ssh rsync; do command -v "$c" >/dev/null || { echo "❌ Runner thiếu lệnh $c"; exit 1; }; done

SHA="${DEPLOY_SHA:-$(git -C "$SRC" rev-parse HEAD)}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "❌ DEPLOY_SHA phải là SHA đầy đủ 40 ký tự"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
printf '%s\n' "$SSH_KNOWN_HOSTS" >"$WORK/known_hosts"
chmod 600 "$WORK/known_hosts"
export SSHPASS

SSH_OPTS=(-p "$SSH_PORT"
  -o "UserKnownHostsFile=$WORK/known_hosts" -o StrictHostKeyChecking=yes
  -o PubkeyAuthentication=no -o "PreferredAuthentications=password,keyboard-interactive"
  -o NumberOfPasswordPrompts=1 -o ConnectTimeout=20 -o ServerAliveInterval=30 -o LogLevel=ERROR)
TARGET="$SSH_USER@$SSH_HOST"
rsh() { sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$@"; }

echo "▶ Kết nối $SSH_USER@<server>:$SSH_PORT (kiểm tra host key)"
if [ -z "${DEPLOY_DIR:-}" ]; then
  remote_home="$(rsh 'printf %s "$HOME"')"
  DEPLOY_DIR="$remote_home/marketing-deploy"
fi
[[ "$DEPLOY_DIR" =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "❌ DEPLOY_DIR phải là đường dẫn tuyệt đối, chỉ gồm chữ/số . _ - /"; exit 1; }
STAGE="$DEPLOY_DIR/src"

# ---- Key của Hermes: dựng trên runner (thư mục tạm) rồi đẩy qua stdin, không qua tham số ----
DEPLOY_DIR="$WORK/deploy" "$SRC/scripts/write-hermes-env.sh"
if [ -f "$WORK/deploy/shared/secrets/hermes.env" ]; then
  rsh "umask 077 && mkdir -p '$DEPLOY_DIR/shared/secrets' && chmod 700 '$DEPLOY_DIR/shared/secrets' \
    && cat > '$DEPLOY_DIR/shared/secrets/.hermes.env.tmp' \
    && mv -f '$DEPLOY_DIR/shared/secrets/.hermes.env.tmp' '$DEPLOY_DIR/shared/secrets/hermes.env'" \
    <"$WORK/deploy/shared/secrets/hermes.env"
  echo "✅ Đã cập nhật hermes.env trên server (không in giá trị)"
fi

echo "▶ Đồng bộ mã nguồn ${SHA:0:7} lên server"
rsh "mkdir -p '$STAGE'"
rsync -az --delete --exclude .git --exclude '*.env' --exclude __pycache__ \
  -e "sshpass -e ssh ${SSH_OPTS[*]}" "$SRC/" "$TARGET:$STAGE/"

echo "▶ Chạy deploy.sh trên server"
rsh "GITHUB_SHA='$SHA' DEPLOY_DIR='$DEPLOY_DIR' bash '$STAGE/scripts/deploy.sh'"
