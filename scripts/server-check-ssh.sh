#!/usr/bin/env bash
# Chạy một kiểm tra cố định trên server, từ .github/workflows/server-check.yml.
# Runner của workflow là self-hosted NGAY TRÊN server, nên mặc định của workflow là
# DEPLOY_TRANSPORT=local (chạy tại chỗ, không SSH, không sudo). Chạy tay từ máy dev vẫn dùng
# transport ssh như cũ: mật khẩu qua sshpass -e, host key kiểm bằng SSH_KNOWN_HOSTS.
# Transport local chạy script kiểm tra trong môi trường SẠCH (`env -i` + allowlist HOME, PATH, USER,
# LOGNAME, SHELL, TMPDIR, LANG/LANGUAGE, LC_*), giống một phiên SSH: env của job (secret, biến rỗng
# của Variable chưa đặt) không lọt vào container/lệnh kiểm tra. DEPLOY_DIR ở transport local phải nằm
# dưới $HOME (không phải chính $HOME), không chứa '..', '.' hay '//'.
# Script kiểm tra lấy từ repo (không nhận lệnh tự do), được chép vào file tạm rồi chạy; báo cáo
# Markdown giữa hai dòng đánh dấu được ghi vào REPORT_FILE.
#
# Dùng: server-check-ssh.sh <voice|brand-guard|hardware|render|image-bench|hermes-skills|hermes-kanban|dispatcher|approvals|prompt-ab|analyst|trends|youtube> <tag> <timeout_s> <keep>
# Biến môi trường: DEPLOY_TRANSPORT (ssh mặc định hoặc local); transport ssh cần SSH_HOST, SSH_USER,
#   SSHPASS, SSH_KNOWN_HOSTS (bắt buộc) và SSH_PORT (tùy chọn); DEPLOY_DIR, REPORT_FILE (tùy chọn).
#   prompt-ab cần thêm AB_BRIEFS (1–5 số Issue cách nhau dấu phẩy), AB_BRIEFS_DIR (thư mục brief
#   workflow đã tải), AB_REPO_DIR (bản checkout của lần chạy, chứa services/ops/content/*.py) và
#   tùy chọn AB_WARNINGS_FILE (cảnh báo brief bị bỏ qua, hiện trong báo cáo). Các biến AB_* chỉ
#   được kiểm tra cho prompt-ab, không ảnh hưởng kiểm tra khác. Không bao giờ in mật khẩu hay giá
#   trị key.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
CHECK="${1:?thiếu tên kiểm tra}"
shift
die() { echo "❌ $*"; exit 1; }
REMOTE_RUNNER="bash"
case "$CHECK" in
  voice) REMOTE_SCRIPT="$SRC/scripts/server-voice-check.sh" ;;
  brand-guard) REMOTE_SCRIPT="$SRC/scripts/server-brand-guard-check.sh" ;;
  hardware) REMOTE_SCRIPT="$SRC/scripts/server-hardware-check.sh" ;;
  render) REMOTE_SCRIPT="$SRC/scripts/server-render-check.sh" ;;
  image-bench) REMOTE_SCRIPT="$SRC/scripts/server-image-bench-check.sh" ;;
  hermes-skills) REMOTE_SCRIPT="$SRC/scripts/server-hermes-skills-check.sh" ;;
  hermes-kanban) REMOTE_SCRIPT="$SRC/scripts/server-hermes-kanban-check.sh" ;;
  dispatcher) REMOTE_SCRIPT="$SRC/scripts/server-dispatcher-check.sh" ;;
  approvals)
    REMOTE_SCRIPT="$SRC/scripts/approval_diagnostics.py"
    REMOTE_RUNNER="python3"
    ;;
  prompt-ab) REMOTE_SCRIPT="$SRC/scripts/server-prompt-ab-check.sh" ;;
  analyst) REMOTE_SCRIPT="$SRC/scripts/server-analyst-check.sh" ;;
  trends) REMOTE_SCRIPT="$SRC/scripts/server-trends-check.sh" ;;
  youtube)
    REMOTE_SCRIPT="$SRC/scripts/youtube_status.py"
    REMOTE_RUNNER="python3"
    ;;
  *) echo "❌ Kiểm tra không hỗ trợ: $CHECK"; exit 2 ;;
esac
for arg in "$@"; do
  [[ "$arg" =~ ^[a-z0-9-]+$ ]] || { echo "❌ Tham số chỉ gồm chữ thường, số, '-'"; exit 2; }
done

# prompt-ab: danh sách Issue lấy brief do workflow nhập; chỉ chữ số và dấu phẩy, tối đa 5 số.
if [ "$CHECK" = "prompt-ab" ]; then
  [[ "${AB_BRIEFS:-}" =~ ^[0-9]+(,[0-9]+){0,4}$ ]] \
    || { echo "❌ AB_BRIEFS phải là 1–5 số Issue cách nhau dấu phẩy"; exit 2; }
fi

TRANSPORT="${DEPLOY_TRANSPORT:-ssh}"
SSH_PORT="${SSH_PORT:-22}"
REPORT_FILE="${REPORT_FILE:-server-check-report.md}"

# Đường dẫn tuyệt đối an toàn: không '.', '..', '//' hay '/' ở cuối. Dùng cho DEPLOY_DIR và
# hai thư mục chỉ đọc của prompt-ab (brief đã tải, bản checkout của lần chạy).
validate_abs_path() {
  local name="$1" dir="$2" part
  [[ "$dir" =~ ^/[A-Za-z0-9._/-]+$ ]] || die "$name phải là đường dẫn tuyệt đối"
  case "$dir" in
    */) die "$name không được kết thúc bằng '/': $dir" ;;
  esac
  local IFS='/'
  # shellcheck disable=SC2086  # cố ý tách theo '/' để bắt từng thành phần rỗng, '.', '..'
  for part in ${dir#/}; do
    case "$part" in
      ''|.|..) die "$name không được chứa '//', '.' hay '..': $dir" ;;
    esac
  done
}

# DEPLOY_DIR: ở transport local phải nằm DƯỚI $HOME (không phải chính $HOME) vì runner chạy
# bằng chính user sở hữu server.
validate_deploy_dir() {
  local dir="$1"
  validate_abs_path DEPLOY_DIR "$dir"
  if [ "$TRANSPORT" = "local" ]; then
    [ -n "${HOME:-}" ] || die 'Không xác định được $HOME để kiểm tra DEPLOY_DIR'
    case "$dir" in
      "${HOME%/}"/*) ;;
      *) die "DEPLOY_DIR phải nằm dưới \$HOME (${HOME%/}), không phải chính \$HOME hay ngoài \$HOME: $dir" ;;
    esac
  fi
}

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
  validate_deploy_dir "$DEPLOY_DIR"
fi

# prompt-ab: các thư mục/tệp do workflow truyền chỉ được kiểm tra cho prompt-ab; biến AB_* của
# job không được làm hỏng hay lọt sang kiểm tra khác.
AB_ASSIGN=""
if [ "$CHECK" = "prompt-ab" ]; then
  [ -z "${AB_BRIEFS_DIR:-}" ] || validate_abs_path AB_BRIEFS_DIR "$AB_BRIEFS_DIR"
  [ -z "${AB_REPO_DIR:-}" ] || validate_abs_path AB_REPO_DIR "$AB_REPO_DIR"
  [ -z "${AB_WARNINGS_FILE:-}" ] || validate_abs_path AB_WARNINGS_FILE "$AB_WARNINGS_FILE"
  AB_ASSIGN="AB_BRIEFS_DIR='${AB_BRIEFS_DIR:-}' AB_REPO_DIR='${AB_REPO_DIR:-}' AB_WARNINGS_FILE='${AB_WARNINGS_FILE:-}'"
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
  # Chạy tại chỗ với môi trường SẠCH như một phiên SSH: chỉ chuyển các biến hạ tầng cần thiết.
  # Không chuyển env của job (secret, biến rỗng của Variable chưa đặt, PACKAGES_ROOT, APPROVAL_*).
  [ -n "${PATH:-}" ] || die "Không có PATH để chạy lệnh tại chỗ"
  LOCAL_ENV=(env -i)
  for v in HOME PATH USER LOGNAME SHELL TMPDIR LANG LANGUAGE; do
    [ -z "${!v:-}" ] || LOCAL_ENV+=("$v=${!v}")
  done
  if [ "$CHECK" = "prompt-ab" ]; then
    for v in AB_BRIEFS_DIR AB_REPO_DIR AB_WARNINGS_FILE; do
      [ -z "${!v:-}" ] || LOCAL_ENV+=("$v=${!v}")
    done
  fi
  while IFS= read -r v; do
    [ -z "$v" ] || LOCAL_ENV+=("$v=${!v}")
  done < <(compgen -v | grep -E '^LC_' || true)
  # Cùng đúng chuỗi lệnh như transport ssh, stdin giữ nguyên (dùng để chép script).
  rsh() { "${LOCAL_ENV[@]}" bash -c "$*"; }
  echo "▶ Chạy kiểm tra '$CHECK' tại chỗ trên máy này (transport local, không SSH, môi trường sạch)"
fi

# stdin chỉ dùng để chép script; script chạy từ file tạm nên lệnh docker bên trong không đọc
# nhầm phần còn lại của script. `approvals` và `youtube` là Python, các kiểm tra khác là bash.
set +e
rsh "f=\$(mktemp) && cat > \"\$f\" && DEPLOY_DIR='${DEPLOY_DIR:-}' $AB_ASSIGN $REMOTE_RUNNER \"\$f\" $*; rc=\$?; rm -f \"\$f\"; exit \$rc" \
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
