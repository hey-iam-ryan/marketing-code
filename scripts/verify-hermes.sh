#!/usr/bin/env bash
# Kiểm chứng ràng buộc an toàn của Hermes sau khi deploy (T025).
# Chỉ đọc: không ghi vào container/volume, không gọi mạng, không in giá trị key.
# Dùng: ./scripts/verify-hermes.sh
#       DEPLOY_DIR=/duong/dan ./scripts/verify-hermes.sh
# Mỗi mục in một dòng ✅/❌; chạy hết mọi mục dù có lỗi.
# Thoát mã 0 khi mọi mục đạt, 1 khi có mục lỗi.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
INFRA="$DEPLOY_DIR/current/infra"
SHARED="$DEPLOY_DIR/shared"
SETTINGS="$SHARED/settings.env"
SECRETS_DIR="$SHARED/secrets"
HERMES_ENV="$SECRETS_DIR/hermes.env"
CONFIG="$INFRA/hermes/config.example.yaml"

PASS=0
FAIL=0
ok() { PASS=$((PASS + 1)); printf '✅ %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); printf '❌ %s: %s\n' "$1" "$2"; }
skip() { printf '⏭️ bỏ qua: %s\n' "$1"; }

# Chạy docker compose trong thư mục release đang hoạt động.
compose() {
  [ -d "$INFRA" ] || return 1
  (cd "$INFRA" && docker compose "$@" 2>/dev/null)
}

# In quyền octet, tương thích Linux (stat -c) và macOS (stat -f).
perm_of() {
  local p="$1" mode
  if mode="$(stat -c '%a' "$p" 2>/dev/null)"; then printf '%s' "$mode"; return 0; fi
  if mode="$(stat -f '%Lp' "$p" 2>/dev/null)"; then printf '%s' "$mode"; return 0; fi
  return 1
}

# Đọc danh sách mount từ stdin, in ok|missing|rw|error cho đích cần kiểm tra.
# $1 = exact|suffix, $2 = Destination (hoặc phần đuôi của Destination).
mount_check() {
  python3 -c '
import json
import sys

mode, dest = sys.argv[1], sys.argv[2]
try:
    mounts = json.load(sys.stdin)
except Exception:
    print("error")
    sys.exit(0)
if not isinstance(mounts, list):
    print("error")
    sys.exit(0)
if mode == "exact":
    found = [m for m in mounts if isinstance(m, dict) and m.get("Destination") == dest]
else:
    found = [m for m in mounts if isinstance(m, dict) and str(m.get("Destination", "")).endswith(dest)]
if not found:
    print("missing")
elif any(m.get("RW") is not False for m in found):
    print("rw")
else:
    print("ok")
' "$1" "$2"
}

# Đọc danh sách mount từ stdin, in bad nếu thấy Docker socket (Source hoặc Destination).
sock_check() {
  python3 -c '
import json
import sys

try:
    mounts = json.load(sys.stdin)
except Exception:
    print("error")
    sys.exit(0)
if not isinstance(mounts, list):
    print("error")
    sys.exit(0)
sockets = ("/var/run/docker.sock", "/run/docker.sock")
found = [m for m in mounts if isinstance(m, dict) and (m.get("Source") in sockets or m.get("Destination") in sockets)]
print("bad" if found else "ok")
'
}

# 1. Container hermes đang chạy.
if [ ! -d "$INFRA" ]; then
  bad "Container hermes đang chạy" "thiếu thư mục $INFRA"
else
  running="$(compose ps --status running --services)" || running=""
  if printf '%s\n' "$running" | grep -qx 'hermes'; then
    ok "Container hermes đang chạy"
  else
    bad "Container hermes đang chạy" "không thấy service hermes trong docker compose ps"
  fi
fi

# Lấy container id và danh sách mount một lần cho các mục 2–4.
cid_out="$(compose ps -q hermes)" || cid_out=""
CID="$(printf '%s\n' "$cid_out" | sed -n '1p')"
MOUNTS=""
if [ -n "$CID" ]; then
  MOUNTS="$(docker inspect --format '{{json .Mounts}}' "$CID" 2>/dev/null)" || MOUNTS=""
fi

# 2. Mount skill /opt/skills/truong-phong là chỉ đọc.
if [ -z "$MOUNTS" ]; then
  bad "Mount skill /opt/skills/truong-phong chỉ đọc" "không đọc được mount của container"
else
  status="$(printf '%s' "$MOUNTS" | mount_check exact /opt/skills/truong-phong)" || status="error"
  case "$status" in
    ok) ok "Mount skill /opt/skills/truong-phong chỉ đọc" ;;
    missing) bad "Mount skill /opt/skills/truong-phong chỉ đọc" "không thấy mount này" ;;
    rw) bad "Mount skill /opt/skills/truong-phong chỉ đọc" "đang ở chế độ đọc-ghi (RW=true)" ;;
    *) bad "Mount skill /opt/skills/truong-phong chỉ đọc" "JSON mount không hợp lệ" ;;
  esac
fi

# 3. Mount config.yaml và SOUL.md (danh tính Hermes) là chỉ đọc.
for f in config.yaml SOUL.md; do
  if [ -z "$MOUNTS" ]; then
    bad "Mount $f chỉ đọc" "không đọc được mount của container"
    continue
  fi
  status="$(printf '%s' "$MOUNTS" | mount_check suffix "/$f")" || status="error"
  case "$status" in
    ok) ok "Mount $f chỉ đọc" ;;
    missing) bad "Mount $f chỉ đọc" "không thấy mount $f" ;;
    rw) bad "Mount $f chỉ đọc" "đang ở chế độ đọc-ghi (RW=true)" ;;
    *) bad "Mount $f chỉ đọc" "JSON mount không hợp lệ" ;;
  esac
done

# 4. Không mount Docker socket.
if [ -z "$MOUNTS" ]; then
  bad "Không mount Docker socket" "không đọc được mount của container"
else
  status="$(printf '%s' "$MOUNTS" | sock_check)" || status="error"
  case "$status" in
    ok) ok "Không mount Docker socket" ;;
    bad) bad "Không mount Docker socket" "docker.sock xuất hiện trong mount" ;;
    *) bad "Không mount Docker socket" "JSON mount không hợp lệ" ;;
  esac
fi

secret_mode="$(grep -E '^SECRETS_MODE=' "$SETTINGS" 2>/dev/null | cut -d= -f2- || true)"
secret_mode="${secret_mode:-file}"

# 5. Quyền thư mục và file key (chế độ file).
if [ "$secret_mode" = "bitwarden" ]; then
  skip "quyền file key (SECRETS_MODE=bitwarden)"
else
  dir_mode="$(perm_of "$SECRETS_DIR")" || dir_mode=""
  env_mode="$(perm_of "$HERMES_ENV")" || env_mode=""
  reasons=""
  if [ "$dir_mode" != "700" ]; then
    reasons="shared/secrets quyền ${dir_mode:-không đọc được} (cần 700)"
  fi
  if [ "$env_mode" != "600" ]; then
    reasons="${reasons:+$reasons; }hermes.env quyền ${env_mode:-không đọc được} (cần 600)"
  fi
  if [ -z "$reasons" ]; then
    ok "Quyền file key shared/secrets (700/600)"
  else
    bad "Quyền file key shared/secrets (700/600)" "$reasons"
  fi
fi

# 6. Allowlist Telegram: các ID số cách nhau bằng dấu phẩy, có TELEGRAM_OWNER_ID, không '*'
# (cùng quy tắc với deploy.sh). Không in giá trị.
if [ "$secret_mode" = "bitwarden" ]; then
  skip "allowlist Telegram (SECRETS_MODE=bitwarden)"
else
  owner_id="$(sed -n 's/^TELEGRAM_OWNER_ID=//p' "$HERMES_ENV" 2>/dev/null || true)"
  allowed_users="$(sed -n 's/^TELEGRAM_ALLOWED_USERS=//p' "$HERMES_ENV" 2>/dev/null | tr -d '[:space:]' || true)"
  if [[ "$owner_id" =~ ^[0-9]+$ ]] && [[ "$allowed_users" =~ ^[0-9]+(,[0-9]+)*$ ]] \
     && [[ ",$allowed_users," == *",$owner_id,"* ]]; then
    ok "Allowlist Telegram gồm các ID số và có chủ bot"
  else
    bad "Allowlist Telegram gồm các ID số và có chủ bot" "TELEGRAM_ALLOWED_USERS phải là các ID số cách nhau bằng dấu phẩy và có TELEGRAM_OWNER_ID (không in giá trị)"
  fi
fi

# 7. settings.env: model không rỗng và không chứa bí mật (cùng quy tắc với deploy.sh).
if [ ! -f "$SETTINGS" ]; then
  bad "settings.env: model đã chọn và không chứa bí mật" "thiếu settings.env"
else
  reasons=""
  if ! grep -Eq '^HERMES_INFERENCE_MODEL=[^[:space:]#]+' "$SETTINGS"; then
    reasons="HERMES_INFERENCE_MODEL trống"
  fi
  if grep -Ev '^SECRETS_MODE=' "$SETTINGS" | grep -Eq '^[A-Z0-9_]*(TOKEN|_KEY|SECRET|PASSWORD)[A-Z0-9_]*=.+'; then
    reasons="${reasons:+$reasons; }settings.env có vẻ chứa bí mật"
  fi
  if [ -z "$reasons" ]; then
    ok "settings.env: model đã chọn và không chứa bí mật"
  else
    bad "settings.env: model đã chọn và không chứa bí mật" "$reasons"
  fi
fi

# 8. Toolset Telegram của release không có terminal, file, execute_code.
if [ ! -f "$CONFIG" ]; then
  bad "Toolset Telegram không có terminal/file/execute_code" "thiếu $CONFIG"
else
  toolset="$(awk '
    /^platform_toolsets:/ { in_block = 1; next }
    in_block && /^[^[:space:]]/ { in_block = 0 }
    in_block && /^[[:space:]]*telegram:/ { print; exit }
  ' "$CONFIG" 2>/dev/null)" || toolset=""
  toolset="$(printf '%s' "$toolset" | sed 's/#.*//')"
  if [ -z "$toolset" ]; then
    bad "Toolset Telegram không có terminal/file/execute_code" "không thấy platform_toolsets.telegram"
  elif ! printf '%s' "$toolset" | grep -q '\['; then
    # Danh sách nhiều dòng (- terminal) không đọc được bằng một dòng; báo lỗi thay vì đạt sai.
    bad "Toolset Telegram không có terminal/file/execute_code" "telegram: phải là danh sách một dòng [..]"
  else
    banned=""
    for tool in terminal file execute_code; do
      if printf '%s' "$toolset" | grep -Eq "(^|[^A-Za-z0-9_-])${tool}([^A-Za-z0-9_-]|$)"; then
        banned="$banned $tool"
      fi
    done
    if [ -z "$banned" ]; then
      ok "Toolset Telegram không có terminal/file/execute_code"
    else
      bad "Toolset Telegram không có terminal/file/execute_code" "chứa:$banned"
    fi
  fi
fi

printf '\nKết quả: %d đạt, %d lỗi\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
