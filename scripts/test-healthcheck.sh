#!/usr/bin/env bash
# Kiểm thử infra/healthcheck.sh bằng stub docker/curl và thư mục tạm.
# Không cần Docker daemon, không đọc file secrets thật, không đụng máy thật.
# Dùng: bash scripts/test-healthcheck.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0
OUT="$TMP/out"

[ -f "$ROOT/infra/healthcheck.sh" ] || { echo "FAIL: thiếu infra/healthcheck.sh"; exit 1; }

# Stub docker/curl/sleep: trả lời theo biến môi trường của từng ca, không gọi daemon.
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
if [ "${1:-}" = "compose" ]; then
  case "${2:-}" in
    ps)
      case "${3:-}" in
        --status)
          printf '%s\n' "${STUB_RUNNING_SERVICES-hermes}"
          exit "${STUB_PS_RC:-0}"
          ;;
        -q)
          case "${4:-}" in
            caddy) printf '%s\n' "${STUB_CADDY_ID:-caddy123}" ;;
            ops) printf '%s\n' "${STUB_OPS_ID:-ops123}" ;;
            *) printf '%s\n' "${STUB_HERMES_ID-hermes123}" ;;
          esac
          ;;
        *)
          printf 'NAME                STATUS\nhermes              running\nops                 running\n'
          ;;
      esac
      exit 0
      ;;
    exec)
      # compose exec -T hermes curl ... /api/status (hoặc lệnh bitwarden, không dùng ở đây)
      printf '%s\n' "${STUB_DASHBOARD_STATUS-}"
      exit "${STUB_STATUS_RC:-0}"
      ;;
  esac
fi
if [ "${1:-}" = "inspect" ]; then
  case "${3:-}" in
    *Health*)
      printf '%s\n' "${STUB_OPS_HEALTH:-healthy}"
      exit 0
      ;;
    *Ports*)
      case "${4:-}" in
        "${STUB_CADDY_ID:-caddy123}")
          printf '%s\n' "${STUB_CADDY_PORTS_JSON-}"
          exit "${STUB_CADDY_INSPECT_RC:-0}"
          ;;
        "${STUB_HERMES_ID:-hermes123}")
          printf '%s\n' "${STUB_HERMES_PORTS_JSON-}"
          exit "${STUB_HERMES_INSPECT_RC:-0}"
          ;;
        *)
          exit 0
          ;;
      esac
      ;;
  esac
  exit 0
fi
exit 1
STUB
chmod +x "$STUB_BIN/docker"

cat >"$STUB_BIN/curl" <<'STUB'
#!/usr/bin/env bash
exit "${STUB_CURL_RC:-0}"
STUB
chmod +x "$STUB_BIN/curl"

# Stub ss: giả lập listener Caddy trên host. Mặc định rỗng để ca thiếu listener fail.
cat >"$STUB_BIN/ss" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "${STUB_SS_OUTPUT-}"
exit "${STUB_SS_RC:-0}"
STUB
chmod +x "$STUB_BIN/ss"

# Chặn sleep 5 của các vòng chờ để test không tốn 60 giây mỗi ca lỗi.
cat >"$STUB_BIN/sleep" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
chmod +x "$STUB_BIN/sleep"

# Dựng thư mục deploy tạm. $1 = thư mục.
# settings.env kiểu CŨ: không có HERMES_DASHBOARD/COMPOSE_PROFILES/các IP.
make_fixture() {
  local dir="$1"
  mkdir -p "$dir/infra/secrets" "$dir/scripts"
  cp "$ROOT/infra/healthcheck.sh" "$dir/infra/healthcheck.sh"
  cp "$ROOT/scripts/dashboard_config.py" "$dir/scripts/dashboard_config.py"
  printf '%s\n' \
    'SECRETS_MODE=file' \
    'HERMES_INFERENCE_MODEL=openrouter/auto' \
    >"$dir/infra/.env"
  printf '%s\n' \
    'TELEGRAM_BOT_TOKEN=FAKE_BOT_TOKEN_VALUE' \
    >"$dir/infra/secrets/hermes.env"
  chmod 600 "$dir/infra/secrets/hermes.env"
}

# Bật dashboard với dữ liệu giả. $1 = thư mục, $2 = bind IP.
enable_dashboard() {
  local dir="$1" bind="${2-100.64.0.5}"
  {
    printf '%s\n' \
      'HERMES_DASHBOARD=1' \
      'COMPOSE_PROFILES=dashboard' \
      "HERMES_DASHBOARD_BIND_IP=$bind" \
      'HERMES_DASHBOARD_ALLOWED_IP_1=100.64.0.11' \
      'HERMES_DASHBOARD_ALLOWED_IP_2=100.64.0.12'
  } >>"$dir/infra/.env"
  printf '%s\n' \
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME=FAKE_DASH_USER' \
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=FAKE_DASH_PASSWORD' \
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET=FAKE_DASH_SESSION_SECRET' \
    >"$dir/infra/secrets/dashboard.env"
  chmod 600 "$dir/infra/secrets/dashboard.env"
}

ok() { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; sed 's/^/       | /' "$OUT"; }

# run_case <tên> <mã thoát> <chuỗi cần thấy> <thư mục> [BIẾN_STUB=giá trị ...]
run_case() {
  local name="$1" want="$2" needle="$3" dir="$4" rc
  shift 4
  set +e
  env PATH="$STUB_BIN:$PATH" "$@" bash "$dir/infra/healthcheck.sh" >"$OUT" 2>&1
  rc=$?
  set -e
  if [ "$rc" -ne "$want" ]; then
    bad "$name (mã thoát $rc, cần $want)"
  elif [ -n "$needle" ] && ! grep -qF -- "$needle" "$OUT"; then
    bad "$name (thiếu: $needle)"
  elif grep -qF -- 'FAKE_' "$OUT"; then
    bad "$name (in lộ giá trị key giả)"
  else
    ok "$name"
  fi
}

RUNNING_BASE=$'hermes\nops'
RUNNING_DASH=$'hermes\nops\ncaddy'
SS_OK='LISTEN 0 4096 100.64.0.5:9119 0.0.0.0:*'
SS_WILDCARD='LISTEN 0 4096 *:9119 *:*'
HERMES_PORTS_NONE='{"9119/tcp":null}'
STATUS_OK='{"auth_required":true,"auth_providers":["basic"],"auth_flows":["cookie"]}'
STATUS_NOAUTH='{"auth_required":false,"auth_providers":["basic"],"auth_flows":[]}'

# F1: settings.env cũ thiếu khoá dashboard phải chạy qua, rc 0, không kiểm dashboard.
CASE="$TMP/case-old-settings"
make_fixture "$CASE"
run_case "settings.env cũ thiếu khoá dashboard: rc 0, bỏ qua dashboard" 0 \
  "✅ Hermes và Ops đang chạy; Ops healthy" "$CASE" "STUB_RUNNING_SERVICES=$RUNNING_BASE"
if grep -qF 'Caddy' "$OUT"; then
  bad "settings.env cũ không được kiểm dashboard"
else
  ok "settings.env cũ không kiểm dashboard"
fi

# F1: chỉ thiếu một trong hai khoá cũng phải rc 0 (không thoát im lặng).
CASE="$TMP/case-old-one-key"
make_fixture "$CASE"
printf '%s\n' 'HERMES_DASHBOARD=0' >>"$CASE/infra/.env"
run_case "settings.env cũ chỉ có HERMES_DASHBOARD=0: rc 0" 0 \
  "✅ Bot Telegram phản hồi" "$CASE" "STUB_RUNNING_SERVICES=$RUNNING_BASE"

# P2-1: .env dùng export/thụt lề (Compose và validator vẫn hiểu) phải được kiểm dashboard,
# không được coi là tắt rồi bỏ qua Caddy/auth.
CASE="$TMP/case-export-indent"
make_fixture "$CASE"
enable_dashboard "$CASE"
sed -i.bak \
  -e 's/^HERMES_DASHBOARD=/export HERMES_DASHBOARD=/' \
  -e 's/^COMPOSE_PROFILES=/export COMPOSE_PROFILES=/' \
  -e 's/^HERMES_DASHBOARD_BIND_IP=/  HERMES_DASHBOARD_BIND_IP=/' \
  -e 's/^HERMES_DASHBOARD_ALLOWED_IP_1=/  HERMES_DASHBOARD_ALLOWED_IP_1=/' \
  "$CASE/infra/.env"
run_case "dashboard bật với export/thụt lề: rc 0 và kiểm Caddy" 0 \
  "✅ Caddy chạy, chỉ listen 9119 trên IP Tailscale" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_OK" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_DASHBOARD_STATUS=$STATUS_OK"

# P2-1: nếu export/thụt lề mà dashboard thật không an toàn, healthcheck phải fail.
CASE="$TMP/case-export-wildcard"
make_fixture "$CASE"
enable_dashboard "$CASE"
sed -i.bak \
  -e 's/^HERMES_DASHBOARD=/export HERMES_DASHBOARD=/' \
  -e 's/^COMPOSE_PROFILES=/export COMPOSE_PROFILES=/' \
  -e 's/^HERMES_DASHBOARD_BIND_IP=/export HERMES_DASHBOARD_BIND_IP=/' \
  -e 's/^HERMES_DASHBOARD_ALLOWED_IP_1=/export HERMES_DASHBOARD_ALLOWED_IP_1=/' \
  "$CASE/infra/.env"
run_case "dashboard export + Caddy wildcard: rc != 0" 1 \
  "❌ Caddy chỉ được listen 9119 trên" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_WILDCARD" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_DASHBOARD_STATUS=$STATUS_OK"

# P3-6: docker compose ps lỗi không được coi là môi trường chưa sẵn sàng rồi treo/đạt.
CASE="$TMP/case-compose-ps-error"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "docker compose ps lỗi: rc != 0" 1 \
  "❌ Hermes hoặc Ops chưa chạy" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_PS_RC=1" \
  "STUB_SS_OUTPUT=$SS_OK" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

# Dashboard bật + đủ cấu hình runtime: rc 0.
CASE="$TMP/case-dashboard-ok"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "dashboard bật đủ cấu hình: rc 0" 0 \
  "✅ Caddy chạy, chỉ listen 9119 trên IP Tailscale" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_OK" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_DASHBOARD_STATUS=$STATUS_OK"

# Bật nhưng thiếu bind IP: fail trước khi kết luận đạt.
CASE="$TMP/case-dashboard-nobind"
make_fixture "$CASE"
enable_dashboard "$CASE" ""
run_case "dashboard thiếu bind IP: rc != 0" 1 \
  "❌ HERMES_DASHBOARD_BIND_IP không phải IPv4 Tailscale" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_OK" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_DASHBOARD_STATUS=$STATUS_OK"

# Bật nhưng dashboard không yêu cầu auth (thiếu credentials): fail.
CASE="$TMP/case-dashboard-noauth"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "dashboard không yêu cầu auth: rc != 0" 1 \
  "❌ Caddy chưa chạy hoặc dashboard chưa yêu cầu đăng nhập basic" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_OK" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_DASHBOARD_STATUS=$STATUS_NOAUTH"

# F3: docker inspect container hermes lỗi thì không được báo đạt.
CASE="$TMP/case-hermes-inspect-error"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "docker inspect Hermes lỗi: rc != 0" 1 \
  "❌ Không đọc được cổng của container Hermes" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_OK" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_HERMES_INSPECT_RC=1" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

# F3: compose ps -q hermes rỗng cũng là unknown, không phải "không publish".
CASE="$TMP/case-hermes-missing-id"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "compose ps -q hermes rỗng: rc != 0" 1 \
  "❌ Không đọc được cổng của container Hermes" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_OK" \
  "STUB_HERMES_ID=" "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" \
  "STUB_DASHBOARD_STATUS=$STATUS_OK"

# Caddy listen sai địa chỉ: fail.
CASE="$TMP/case-caddy-wildcard"
make_fixture "$CASE"
enable_dashboard "$CASE"
run_case "Caddy listen wildcard: rc != 0" 1 \
  "❌ Caddy chỉ được listen 9119 trên" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_DASH" "STUB_SS_OUTPUT=$SS_WILDCARD" \
  "STUB_HERMES_PORTS_JSON=$HERMES_PORTS_NONE" "STUB_DASHBOARD_STATUS=$STATUS_OK"

# Ops không healthy: fail sớm.
CASE="$TMP/case-ops-unhealthy"
make_fixture "$CASE"
run_case "Ops không healthy: rc != 0" 1 \
  "❌ Hermes hoặc Ops chưa chạy" "$CASE" \
  "STUB_RUNNING_SERVICES=$RUNNING_BASE" "STUB_OPS_HEALTH=unhealthy"

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
