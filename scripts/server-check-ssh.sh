#!/usr/bin/env bash
# Chạy một kiểm tra cố định trên server, từ .github/workflows/server-check.yml.
# Runner của workflow là self-hosted NGAY TRÊN server, nên mặc định của workflow là
# DEPLOY_TRANSPORT=local (chạy tại chỗ, không SSH, không sudo). Chạy tay từ máy dev vẫn dùng
# transport ssh như cũ: mật khẩu qua sshpass -e, host key kiểm bằng SSH_KNOWN_HOSTS.
# Script kiểm tra lấy từ repo (không nhận lệnh tự do), được chép vào file tạm rồi chạy; báo cáo
# Markdown giữa hai dòng đánh dấu được ghi vào REPORT_FILE.
#
# Dùng: server-check-ssh.sh <voice|brand-guard|hardware|render|image-bench|hermes-skills|dispatcher|approvals> <tag> <timeout_s> <keep>
# Biến môi trường: DEPLOY_TRANSPORT (ssh mặc định hoặc local); transport ssh cần SSH_HOST, SSH_USER,
#   SSHPASS, SSH_KNOWN_HOSTS (bắt buộc) và SSH_PORT (tùy chọn); DEPLOY_DIR, REPORT_FILE (tùy chọn).
#   Không bao giờ in mật khẩu hay giá trị key.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
CHECK="${1:?thiếu tên kiểm tra}"
shift
REMOTE_RUNNER="bash"
case "$CHECK" in
  voice) REMOTE_SCRIPT="$SRC/scripts/server-voice-check.sh" ;;
  brand-guard) REMOTE_SCRIPT="$SRC/scripts/server-brand-guard-check.sh" ;;
  hardware) REMOTE_SCRIPT="$SRC/scripts/server-hardware-check.sh" ;;
  render) REMOTE_SCRIPT="$SRC/scripts/server-render-check.sh" ;;
  image-bench) REMOTE_SCRIPT="$SRC/scripts/server-image-bench-check.sh" ;;
  hermes-skills) REMOTE_SCRIPT="$SRC/scripts/server-hermes-skills-check.sh" ;;
  dispatcher) REMOTE_SCRIPT="$SRC/scripts/server-dispatcher-check.sh" ;;
  approvals)
    REMOTE_SCRIPT="$SRC/scripts/approval_diagnostics.py"
    REMOTE_RUNNER="python3"
    ;;
  *) echo "❌ Kiểm tra không hỗ trợ: $CHECK"; exit 2 ;;
esac
for arg in "$@"; do
  [[ "$arg" =~ ^[a-z0-9-]+$ ]] || { echo "❌ Tham số chỉ gồm chữ thường, số, '-'"; exit 2; }
done

TRANSPORT="${DEPLOY_TRANSPORT:-ssh}"
SSH_PORT="${SSH_PORT:-22}"
REPORT_FILE="${REPORT_FILE:-server-check-report.md}"

case "$TRANSPORT" in
  ssh)
    missing=""
    for v in SSH_HOST SSH_USER SSHPASS SSH_KNOWN_HOSTS; do [ -n "${!v:-}" ] || missing="$missing $v"; done
    [ -z "$missing" ] || { echo "❌ Thiếu biến/secret:$missing"; exit 1; }
    [[ "$SSH_PORT" =~ ^[0-9]+$ ]] || { echo "❌ SSH_PORT phải là số"; exit 1; }
    [[ "$SSH_USER" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "❌ SSH_USER chứa ký tự không hợp lệ"; exit 1; }
    [[ "$SSH_HOST" =~ ^[A-Za-z0-9.:-]+$ ]] || { echo "❌ SSH_HOST chứa ký tự không hợp lệ"; exit 1; }
    command -v sshpass >/dev/null || { echo "❌ Runner thiếu sshpass"; exit 1; }
    ;;
  local)
    command -v "$REMOTE_RUNNER" >/dev/null || { echo "❌ Máy chạy thiếu lệnh $REMOTE_RUNNER"; exit 1; }
    ;;
  *)
    echo "❌ DEPLOY_TRANSPORT không hợp lệ: $TRANSPORT (chỉ nhận ssh hoặc local)"; exit 1 ;;
esac

if [ -n "${DEPLOY_DIR:-}" ]; then
  [[ "$DEPLOY_DIR" =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "❌ DEPLOY_DIR phải là đường dẫn tuyệt đối"; exit 1; }
fi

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
  rsh() { sshpass -e ssh "${SSH_OPTS[@]}" "$SSH_USER@$SSH_HOST" "$@"; }
  echo "▶ Chạy kiểm tra '$CHECK' trên $SSH_USER@<server>:$SSH_PORT"
else
  # Chạy tại chỗ: cùng đúng chuỗi lệnh như transport ssh, stdin giữ nguyên (dùng để chép script).
  rsh() { bash -c "$*"; }
  echo "▶ Chạy kiểm tra '$CHECK' tại chỗ trên máy này (transport local, không SSH)"
fi

# stdin chỉ dùng để chép script; script chạy từ file tạm nên lệnh docker bên trong không đọc
# nhầm phần còn lại của script. `approvals` là Python, các kiểm tra khác là bash.
set +e
rsh "f=\$(mktemp) && cat > \"\$f\" && DEPLOY_DIR='${DEPLOY_DIR:-}' $REMOTE_RUNNER \"\$f\" $*; rc=\$?; rm -f \"\$f\"; exit \$rc" \
  <"$REMOTE_SCRIPT" >"$WORK/out.txt" 2>&1
rc=$?
set -e

# In log bình thường (không có giá trị bí mật nào được gửi lên server).
cat "$WORK/out.txt"
awk '/^=====REPORT-END=====$/{p=0} p{print} /^=====REPORT-BEGIN=====$/{p=1}' "$WORK/out.txt" >"$REPORT_FILE"
if [ ! -s "$REPORT_FILE" ]; then
  printf '### Kiểm tra %s trên server: ❌ không có báo cáo (mã thoát %s)\n\nXem log của workflow.\n' \
    "$CHECK" "$rc" >"$REPORT_FILE"
fi
exit "$rc"
