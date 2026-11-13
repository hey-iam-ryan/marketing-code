#!/usr/bin/env bash
# Kiểm thử scripts/verify-hermes.sh bằng stub docker và DEPLOY_DIR tạm.
# Không cần Docker thật, không đụng máy thật, không dùng key thật.
# Dùng: bash scripts/test-verify-hermes.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0
OUT="$TMP/out"

[ -f "$ROOT/scripts/verify-hermes.sh" ] || { echo "FAIL: thiếu scripts/verify-hermes.sh"; exit 1; }

# Stub docker: trả lời ps/inspect/exec theo biến môi trường của từng ca.
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "ps" ]; then
  if [ "${3:-}" = "--status" ]; then
    printf '%s\n' "${STUB_RUNNING_SERVICES-hermes}"
    exit 0
  fi
  if [ "${3:-}" = "-q" ]; then
    case "${4:-hermes}" in
      caddy) printf '%s\n' "${STUB_CADDY_ID-caddy123}" ;;
      *) printf '%s\n' "${STUB_CONTAINER_ID-cid123}" ;;
    esac
    exit 0
  fi
fi
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "exec" ]; then
  printf '%s\n' "${STUB_DASHBOARD_STATUS-}"
  exit 0
fi
if [ "${1:-}" = "inspect" ]; then
  case "${3:-}" in
    *Ports*)
      if [ "${4:-}" = "${STUB_CADDY_ID-caddy123}" ]; then
        printf '%s\n' "${STUB_CADDY_PORTS_JSON:-}"
        exit "${STUB_CADDY_INSPECT_RC:-0}"
      else
        printf '%s\n' "${STUB_HERMES_PORTS_JSON:-}"
        exit "${STUB_HERMES_INSPECT_RC:-0}"
      fi
      ;;
    *)
      printf '%s\n' "${STUB_MOUNTS_JSON:-[]}"
      ;;
  esac
  exit 0
fi
exit 1
STUB
chmod +x "$STUB_BIN/docker"

# Dựng DEPLOY_DIR tạm. $1 = thư mục, $2 = file|bitwarden.
make_fixture() {
  local dir="$1" mode="${2:-file}"
  mkdir -p "$dir/current/infra/hermes" "$dir/shared"
  cp "$ROOT/infra/hermes/config.example.yaml" "$dir/current/infra/hermes/config.example.yaml"
  if [ "$mode" = "bitwarden" ]; then
    printf '%s\n' \
      'SECRETS_MODE=bitwarden' \
      'HERMES_INFERENCE_MODEL=openrouter/auto' \
      >"$dir/shared/settings.env"
  else
    mkdir -p "$dir/shared/secrets"
    printf '%s\n' \
      'SECRETS_MODE=file' \
      'HERMES_INFERENCE_MODEL=openrouter/auto' \
      >"$dir/shared/settings.env"
    printf '%s\n' \
      'TELEGRAM_BOT_TOKEN=FAKE_BOT_TOKEN_VALUE' \
      'TELEGRAM_OWNER_ID=12345' \
      'TELEGRAM_ALLOWED_USERS=12345' \
      'OPENROUTER_API_KEY=FAKE_OPENROUTER_KEY_VALUE' \
      'GITHUB_TOKEN=FAKE_GITHUB_TOKEN_VALUE' \
      >"$dir/shared/secrets/hermes.env"
    chmod 700 "$dir/shared/secrets"
    chmod 600 "$dir/shared/secrets/hermes.env"
  fi
}

# Bật dashboard với dữ liệu giả. $1 = thư mục, $2 = bind IP, $3 = profile.
enable_dashboard() {
  local dir="$1" bind="${2:-100.64.0.5}" profiles="${3:-dashboard}"
  {
    printf '%s\n' \
      'HERMES_DASHBOARD=1' \
      "COMPOSE_PROFILES=$profiles" \
      "HERMES_DASHBOARD_BIND_IP=$bind" \
      'HERMES_DASHBOARD_ALLOWED_IP_1=100.64.0.11' \
      'HERMES_DASHBOARD_ALLOWED_IP_2=100.64.0.12' \
      'HERMES_DASHBOARD_ALLOWED_IP_3=100.64.0.13' \
      'HERMES_DASHBOARD_ALLOWED_IP_4=100.64.0.14'
  } >>"$dir/shared/settings.env"
  mkdir -p "$dir/shared/secrets"
  chmod 700 "$dir/shared/secrets"
  printf '%s\n' \
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME=FAKE_DASH_USER' \
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=FAKE_DASH_PASSWORD' \
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET=FAKE_DASH_SESSION_SECRET' \
    >"$dir/shared/secrets/dashboard.env"
  chmod 600 "$dir/shared/secrets/dashboard.env"
}

ok() { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; sed 's/^/       | /' "$OUT"; }

# run_case <tên> <mã thoát> <chuỗi cần thấy> <fixture> [BIẾN_STUB=giá trị ...]
run_case() {
  local name="$1" want="$2" needle="$3" dir="$4" rc
  shift 4
  set +e
  env DEPLOY_DIR="$dir" PATH="$STUB_BIN:$PATH" "$@" bash "$ROOT/scripts/verify-hermes.sh" >"$OUT" 2>&1
  rc=$?
  set -e
  if [ "$rc" -ne "$want" ]; then
    bad "$name (mã thoát $rc, cần $want)"
  elif ! grep -qF -- "$needle" "$OUT"; then
    bad "$name (thiếu: $needle)"
  elif grep -qF -- 'FAKE_' "$OUT"; then
    bad "$name (in lộ giá trị key giả)"
  else
    ok "$name"
  fi
}

MOUNTS_OK='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_SKILL_RW='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":true},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_CONFIG_RW='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":true},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_SOUL_RW='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":true},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_SOCK='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true},
  {"Type":"bind","Source":"/var/run/docker.sock","Destination":"/var/run/docker.sock","RW":true}
]'
MOUNTS_SOCK_RUN='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true},
  {"Type":"bind","Source":"/run/docker.sock","Destination":"/var/run/docker.sock","RW":true}
]'

RUNNING_DASH=$'hermes\ncaddy'
CADDY_PORTS_OK='{"8080/tcp":[{"HostIp":"100.64.0.5","HostPort":"9119"}]}'
CADDY_PORTS_WILDCARD='{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"9119"}]}'
HERMES_PORTS_NONE='{"9119/tcp":null}'
HERMES_PORTS_PUBLISHED='{"9119/tcp":[{"HostIp":"0.0.0.0","HostPort":"9119"}]}'
STATUS_OK='{"auth_required":true,"auth_providers":["basic"],"auth_flows":["cookie"]}'
STATUS_NOAUTH='{"auth_required":false,"auth_providers":["basic"],"auth_flows":[]}'
STATUS_NOBASIC='{"auth_required":true,"auth_providers":["nous"],"auth_flows":["cookie"]}'

CASE="$TMP/case-ok"
make_fixture "$CASE"
run_case "tất cả đạt" 0 "Kết quả: 12 đạt, 0 lỗi" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-skill-rw"
make_fixture "$CASE"
run_case "skill mount đọc-ghi bị bắt" 1 "❌ Mount skill /opt/skills/truong-phong chỉ đọc" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SKILL_RW"

CASE="$TMP/case-config-rw"
make_fixture "$CASE"
run_case "config mount đọc-ghi bị bắt" 1 "❌ Mount config.yaml chỉ đọc" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_CONFIG_RW"

run_case "SOUL.md mount đọc-ghi bị bắt" 1 "❌ Mount SOUL.md chỉ đọc" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SOUL_RW"

CASE="$TMP/case-sock"
make_fixture "$CASE"
run_case "mount Docker socket bị bắt" 1 "❌ Không mount Docker socket" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SOCK"

CASE="$TMP/case-sock-run"
make_fixture "$CASE"
run_case "mount /run/docker.sock bị bắt" 1 "❌ Không mount Docker socket" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SOCK_RUN"

CASE="$TMP/case-mode"
make_fixture "$CASE"
chmod 644 "$CASE/shared/secrets/hermes.env"
run_case "hermes.env quyền 644 bị bắt" 1 "❌ Quyền file key shared/secrets" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-dir-mode"
make_fixture "$CASE"
chmod 755 "$CASE/shared/secrets"
run_case "shared/secrets quyền 755 bị bắt" 1 "❌ Quyền file key shared/secrets" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-allow"
make_fixture "$CASE"
sed 's/^TELEGRAM_ALLOWED_USERS=.*/TELEGRAM_ALLOWED_USERS=54321/' "$CASE/shared/secrets/hermes.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/secrets/hermes.env"
chmod 600 "$CASE/shared/secrets/hermes.env"
run_case "allowlist khác owner bị bắt" 1 "❌ Allowlist Telegram" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-allow-multi"
make_fixture "$CASE"
sed 's/^TELEGRAM_ALLOWED_USERS=.*/TELEGRAM_ALLOWED_USERS=54321, 12345,99/' "$CASE/shared/secrets/hermes.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/secrets/hermes.env"
chmod 600 "$CASE/shared/secrets/hermes.env"
run_case "allowlist nhiều ID có owner thì đạt" 0 "Kết quả: 12 đạt, 0 lỗi" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-allow-star"
make_fixture "$CASE"
sed 's/^TELEGRAM_ALLOWED_USERS=.*/TELEGRAM_ALLOWED_USERS=12345,*/' "$CASE/shared/secrets/hermes.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/secrets/hermes.env"
chmod 600 "$CASE/shared/secrets/hermes.env"
run_case "allowlist có dấu * bị bắt" 1 "❌ Allowlist Telegram" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-model"
make_fixture "$CASE"
sed 's/^HERMES_INFERENCE_MODEL=.*/HERMES_INFERENCE_MODEL=/' "$CASE/shared/settings.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/settings.env"
run_case "model rỗng bị bắt" 1 "❌ settings.env" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-settings-secret"
make_fixture "$CASE"
printf '%s\n' 'LEAKED_TOKEN=abc' >>"$CASE/shared/settings.env"
run_case "bí mật trong settings.env bị bắt" 1 "❌ settings.env" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-toolset"
make_fixture "$CASE"
sed 's/telegram: \[skills, todo, mcp-github\]/telegram: [skills, todo, mcp-github, terminal]/' \
  "$CASE/current/infra/hermes/config.example.yaml" >"$TMP/edit"
mv "$TMP/edit" "$CASE/current/infra/hermes/config.example.yaml"
run_case "toolset Telegram có terminal bị bắt" 1 "❌ Toolset Telegram chỉ gồm allowlist an toàn" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-toolset-cli"
make_fixture "$CASE"
sed 's/cli: \[skills, todo, mcp-github\]/cli: [hermes-cli]/' \
  "$CASE/current/infra/hermes/config.example.yaml" >"$TMP/edit"
mv "$TMP/edit" "$CASE/current/infra/hermes/config.example.yaml"
run_case "preset CLI nguy hiểm bị bắt" 1 "❌ Toolset CLI chỉ gồm allowlist an toàn" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-toolset-block"
make_fixture "$CASE"
awk '/^[[:space:]]*telegram: \[/ { print "  telegram:"; print "    - terminal"; next } { print }' \
  "$CASE/current/infra/hermes/config.example.yaml" >"$TMP/edit"
mv "$TMP/edit" "$CASE/current/infra/hermes/config.example.yaml"
run_case "toolset dạng nhiều dòng có terminal bị bắt" 1 "❌ Toolset Telegram chỉ gồm allowlist an toàn" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-global-off"
make_fixture "$CASE"
sed '/disabled_toolsets:/d' "$CASE/current/infra/hermes/config.example.yaml" >"$TMP/edit"
mv "$TMP/edit" "$CASE/current/infra/hermes/config.example.yaml"
run_case "thiếu tắt toàn cục bị bắt" 1 "❌ Agent tắt terminal/file/execute_code toàn cục" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-dashboard"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "dashboard bật đạt cấu hình và runtime" 0 "Kết quả: 19 đạt, 0 lỗi" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-video"
make_fixture "$CASE"
enable_dashboard "$CASE" 100.64.0.5 "video,dashboard"
run_case "dashboard dùng chung profile video" 0 "Kết quả: 19 đạt, 0 lỗi" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-no-profile"
make_fixture "$CASE"
enable_dashboard "$CASE"
sed -i 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=/' "$CASE/shared/settings.env"
run_case "dashboard bật thiếu profile bị bắt" 1 "❌ Dashboard: flag và profile nhất quán" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-bind"
make_fixture "$CASE"
enable_dashboard "$CASE" 192.168.1.20
run_case "dashboard bind ngoài tailnet bị bắt" 1 "❌ Dashboard: bind IPv4 thuộc tailnet" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-nokey"
make_fixture "$CASE"
enable_dashboard "$CASE"
rm -f "$CASE/shared/secrets/dashboard.env"
run_case "dashboard thiếu credentials bị bắt" 1 "❌ Dashboard: credentials đủ" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-caddy-down"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "dashboard thiếu Caddy bị bắt" 1 "❌ Caddy đang chạy" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-wildcard"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "Caddy publish wildcard bị bắt" 1 "❌ Caddy chỉ publish 9119" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_WILDCARD" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-hermes-port"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "Hermes publish 9119 bị bắt" 1 "❌ Hermes không publish 9119" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_PUBLISHED" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-hermes-inspect-error"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "docker inspect Hermes lỗi không được báo đạt" 1 "❌ Hermes không publish 9119 ra host" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_HERMES_INSPECT_RC=1" "STUB_DASHBOARD_STATUS=$STATUS_OK"

CASE="$TMP/case-dashboard-noauth"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "dashboard không yêu cầu auth bị bắt" 1 "❌ Dashboard /api/status" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_NOAUTH"

CASE="$TMP/case-dashboard-nobasic"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "dashboard thiếu provider basic bị bắt" 1 "❌ Dashboard /api/status" "$CASE" \
  "STUB_MOUNTS_JSON=$MOUNTS_OK" "STUB_RUNNING_SERVICES=$RUNNING_DASH" \
  "STUB_CADDY_PORTS_JSON=$CADDY_PORTS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_NOBASIC"

CASE="$TMP/case-not-running"
make_fixture "$CASE"
run_case "container không chạy bị bắt" 1 "❌ Container hermes đang chạy" "$CASE" \
  "STUB_RUNNING_SERVICES=" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-bitwarden"
make_fixture "$CASE" bitwarden
run_case "bitwarden bỏ qua quyền key và allowlist" 0 "Kết quả: 10 đạt, 0 lỗi" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
