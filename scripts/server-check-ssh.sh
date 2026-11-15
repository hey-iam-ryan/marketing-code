#!/usr/bin/env bash
# Chạy một kiểm tra cố định trên server qua SSH, từ runner của GitHub (.github/workflows/server-check.yml).
# Cùng cách vào server với scripts/deploy-ssh.sh: mật khẩu qua sshpass -e, host key kiểm bằng
# SSH_KNOWN_HOSTS. Script kiểm tra lấy từ repo (không nhận lệnh tự do), được chép vào file tạm
# trên server rồi chạy; báo cáo Markdown giữa hai dòng đánh dấu được ghi vào REPORT_FILE.
#
# Dùng: server-check-ssh.sh <voice|brand-guard|hardware|render|image-bench> <tag> <timeout_s> <keep>
# Biến môi trường: SSH_HOST, SSH_USER, SSHPASS, SSH_KNOWN_HOSTS (bắt buộc); SSH_PORT, DEPLOY_DIR,
#   REPORT_FILE (tùy chọn). Không bao giờ in mật khẩu hay giá trị key.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
CHECK="${1:?thiếu tên kiểm tra}"
shift
case "$CHECK" in
  voice) REMOTE_SCRIPT="$SRC/scripts/server-voice-check.sh" ;;
  brand-guard) REMOTE_SCRIPT="$SRC/scripts/server-brand-guard-check.sh" ;;
  hardware) REMOTE_SCRIPT="$SRC/scripts/server-hardware-check.sh" ;;
  render) REMOTE_SCRIPT="$SRC/scripts/server-render-check.sh" ;;
  fetch-video) REMOTE_SCRIPT="$SRC/scripts/server-fetch-video.sh" ;;
  image-bench) REMOTE_SCRIPT="$SRC/scripts/server-image-bench-check.sh" ;;
  *) echo "❌ Kiểm tra không hỗ trợ: $CHECK"; exit 2 ;;
esac
for arg in "$@"; do
  [[ "$arg" =~ ^[a-z0-9-]+$ ]] || { echo "❌ Tham số chỉ gồm chữ thường, số, '-'"; exit 2; }
done

SSH_PORT="${SSH_PORT:-22}"
REPORT_FILE="${REPORT_FILE:-server-check-report.md}"
missing=""
for v in SSH_HOST SSH_USER SSHPASS SSH_KNOWN_HOSTS; do [ -n "${!v:-}" ] || missing="$missing $v"; done
[ -z "$missing" ] || { echo "❌ Thiếu biến/secret:$missing"; exit 1; }
[[ "$SSH_PORT" =~ ^[0-9]+$ ]] || { echo "❌ SSH_PORT phải là số"; exit 1; }
[[ "$SSH_USER" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "❌ SSH_USER chứa ký tự không hợp lệ"; exit 1; }
[[ "$SSH_HOST" =~ ^[A-Za-z0-9.:-]+$ ]] || { echo "❌ SSH_HOST chứa ký tự không hợp lệ"; exit 1; }
if [ -n "${DEPLOY_DIR:-}" ]; then
  [[ "$DEPLOY_DIR" =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "❌ DEPLOY_DIR phải là đường dẫn tuyệt đối"; exit 1; }
fi
command -v sshpass >/dev/null || { echo "❌ Runner thiếu sshpass"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
printf '%s\n' "$SSH_KNOWN_HOSTS" >"$WORK/known_hosts"
chmod 600 "$WORK/known_hosts"
export SSHPASS

SSH_OPTS=(-p "$SSH_PORT"
  -o "UserKnownHostsFile=$WORK/known_hosts" -o StrictHostKeyChecking=yes
  -o PubkeyAuthentication=no -o "PreferredAuthentications=password,keyboard-interactive"
  -o NumberOfPasswordPrompts=1 -o ConnectTimeout=20 -o ServerAliveInterval=30 -o LogLevel=ERROR)

echo "▶ Chạy kiểm tra '$CHECK' trên $SSH_USER@<server>:$SSH_PORT"
# stdin chỉ dùng để chép script; script chạy từ file tạm nên lệnh docker bên trong không đọc
# nhầm phần còn lại của script.
# fetch-video: stdout là dữ liệu nhị phân của video, ghi thẳng vào VIDEO_FILE; stderr vào out.txt.
if [ "$CHECK" = "fetch-video" ]; then
  OUT_TARGET="${VIDEO_FILE:-video.mp4}"
else
  OUT_TARGET="$WORK/out.txt"
fi
set +e
sshpass -e ssh "${SSH_OPTS[@]}" "$SSH_USER@$SSH_HOST" \
  "f=\$(mktemp) && cat > \"\$f\" && DEPLOY_DIR='${DEPLOY_DIR:-}' bash \"\$f\" $*; rc=\$?; rm -f \"\$f\"; exit \$rc" \
  <"$REMOTE_SCRIPT" >"$OUT_TARGET" 2>"$WORK/err.txt"
rc=$?
set -e
if [ "$CHECK" = "fetch-video" ]; then
  cp "$WORK/err.txt" "$WORK/out.txt"
  if [ "$rc" -eq 0 ] && [ -s "$OUT_TARGET" ]; then
    printf '=====REPORT-BEGIN=====\n### Tải video từ server: ✅ %s byte\n=====REPORT-END=====\n' "$(wc -c <"$OUT_TARGET" | tr -d ' ')" >>"$WORK/out.txt"
  else
    rm -f "$OUT_TARGET"
    [ "$rc" -ne 0 ] || rc=1
    printf '=====REPORT-BEGIN=====\n### Tải video từ server: ❌ lỗi (mã %s)\n=====REPORT-END=====\n' "$rc" >>"$WORK/out.txt"
  fi
else
  cat "$WORK/err.txt" >>"$WORK/out.txt"
fi

# In log bình thường (không có giá trị bí mật nào được gửi lên server).
cat "$WORK/out.txt"
awk '/^=====REPORT-END=====$/{p=0} p{print} /^=====REPORT-BEGIN=====$/{p=1}' "$WORK/out.txt" >"$REPORT_FILE"
if [ ! -s "$REPORT_FILE" ]; then
  printf '### Kiểm tra %s trên server: ❌ không có báo cáo (mã thoát %s)\n\nXem log của workflow.\n' \
    "$CHECK" "$rc" >"$REPORT_FILE"
fi
exit "$rc"
