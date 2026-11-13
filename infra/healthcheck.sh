#!/usr/bin/env bash
# Kiểm tra sau khi deploy: mọi container đang chạy + Hermes có key dùng được.
# Không in giá trị key ra log.
set -euo pipefail
cd "$(dirname "$0")"
MODE="${SECRETS_MODE:-file}"

# Chờ cả hai service chạy và heartbeat của Ops được Docker xác nhận.
healthy=false
for _ in $(seq 1 12); do
  running="$(docker compose ps --status running --services)" || running=""
  ops_id="$(docker compose ps -q ops)" || ops_id=""
  if grep -qx hermes <<<"$running" && grep -qx ops <<<"$running" && [ -n "$ops_id" ] \
     && [ "$(docker inspect --format '{{.State.Health.Status}}' "$ops_id")" = healthy ]; then
    healthy=true
    break
  fi
  sleep 5
done
if [ "$healthy" != true ]; then
  echo "❌ Hermes hoặc Ops chưa chạy, hoặc Ops chưa healthy"; docker compose ps; exit 1
fi
echo "✅ Hermes và Ops đang chạy; Ops healthy"

if [ "$MODE" = "bitwarden" ]; then
  if docker compose exec -T hermes hermes secrets bitwarden status >/dev/null 2>&1; then
    echo "✅ Hermes kéo được key từ Bitwarden"
  else
    echo "❌ Hermes không kết nối được Bitwarden"; exit 1
  fi
elif [ -f secrets/hermes.env ]; then
  # Bot token còn hiệu lực (getMe chỉ đọc thông tin bot, không gửi gì)
  token="$(grep -E '^TELEGRAM_BOT_TOKEN=' secrets/hermes.env | cut -d= -f2- || true)"
  if curl -fsS "https://api.telegram.org/bot${token}/getMe" >/dev/null 2>&1; then
    echo "✅ Bot Telegram phản hồi"
  else
    echo "❌ Bot Telegram không phản hồi (token sai hoặc bị thu hồi?)"; exit 1
  fi
fi

# ---- Dashboard (chỉ kiểm khi HERMES_DASHBOARD bật hoặc profile dashboard có trong .env) ----
# Dùng chung validator với deploy/verify thay vì tự grep .env: Compose chấp nhận
# `export KEY=...` và khoảng trắng thụt lề, nên grep "^KEY=" có thể coi dashboard
# là tắt và bỏ qua toàn bộ kiểm runtime (đạt giả).
DASHBOARD_CONFIG="$(cd "$(dirname "$0")/.." && pwd)/scripts/dashboard_config.py"
dash_enabled=false
dash_bind=""
if [ ! -f "$DASHBOARD_CONFIG" ]; then
  echo "❌ Thiếu scripts/dashboard_config.py để xác định cấu hình dashboard"; exit 1
fi
if ! dash_info="$(python3 "$DASHBOARD_CONFIG" --settings .env --runtime 2>/dev/null)"; then
  echo "❌ Không đọc được cấu hình dashboard từ .env"; exit 1
fi
dash_enabled_value="$(printf '%s\n' "$dash_info" | sed -n 's/^enabled=//p')"
dash_bind="$(printf '%s\n' "$dash_info" | sed -n 's/^bind_ip=//p')"
[ "$dash_enabled_value" = "1" ] && dash_enabled=true

dashboard_status_ok() {
  local raw
  raw="$(docker compose exec -T hermes curl -fsS --max-time 5 http://127.0.0.1:9119/api/status 2>/dev/null)" || return 1
  python3 -c '
import json
import sys

try:
    data = json.loads(sys.argv[1])
except Exception:
    sys.exit(1)
sys.exit(0 if data.get("auth_required") is True and "basic" in (data.get("auth_providers") or []) else 1)
' "$raw"
}

if [ "$dash_enabled" = true ]; then
  if ! python3 -c '
import ipaddress
import sys

try:
    address = ipaddress.ip_address(sys.argv[1])
except ValueError:
    sys.exit(1)
sys.exit(0 if address in ipaddress.ip_network("100.64.0.0/10") else 1)
' "$dash_bind"; then
    echo "❌ HERMES_DASHBOARD_BIND_IP không phải IPv4 Tailscale"; exit 1
  fi
  dash_ready=false
  for _ in $(seq 1 12); do
    if docker compose ps --status running --services | grep -qx caddy && dashboard_status_ok; then
      dash_ready=true
      break
    fi
    sleep 5
  done
  if [ "$dash_ready" != true ]; then
    echo "❌ Caddy chưa chạy hoặc dashboard chưa yêu cầu đăng nhập basic"; docker compose ps; exit 1
  fi

  caddy_id="$(docker compose ps -q caddy)" || caddy_id=""
  caddy_ports=""
  if [ -z "$caddy_id" ]; then
    map_status="unknown"
  elif caddy_ports="$(docker inspect --format '{{json .NetworkSettings.Ports}}' "$caddy_id" 2>/dev/null)"; then
    map_status="$(python3 -c '
import json
import sys

bind, raw = sys.argv[1], sys.argv[2]
if not bind:
    print("nobind")
    sys.exit(0)
if not raw:
    print("unknown")
    sys.exit(0)
try:
    ports = json.loads(raw)
except Exception:
    print("error")
    sys.exit(0)
bindings = ports.get("8080/tcp") or []
if len(bindings) != 1 or not isinstance(bindings[0], dict):
    print("bad")
elif bindings[0].get("HostIp") != bind or str(bindings[0].get("HostPort")) != "9119":
    print("bad")
else:
    print("ok")
' "$dash_bind" "$caddy_ports")" || map_status="error"
  else
    map_status="unknown"
  fi
  case "$map_status" in
    ok) ;;
    nobind) echo "❌ Thiếu HERMES_DASHBOARD_BIND_IP"; exit 1 ;;
    unknown|error) echo "❌ Không đọc được thông tin cổng của container Caddy"; exit 1 ;;
    *) echo "❌ Caddy không publish đúng 9119 trên HERMES_DASHBOARD_BIND_IP"; exit 1 ;;
  esac

  hermes_id="$(docker compose ps -q hermes)" || hermes_id=""
  port_status="unknown"
  if [ -z "$hermes_id" ]; then
    port_status="unknown"
  elif hermes_ports="$(docker inspect --format '{{json .NetworkSettings.Ports}}' "$hermes_id" 2>/dev/null)"; then
    port_status="$(python3 -c '
import json
import sys

raw = sys.argv[1]
if not raw:
    print("unknown")
    sys.exit(0)
try:
    ports = json.loads(raw)
except Exception:
    print("error")
    sys.exit(0)
bad = []
for key, bindings in ports.items():
    if not bindings:
        continue
    if key.startswith("9119/") or any(str(item.get("HostPort")) == "9119" for item in bindings if isinstance(item, dict)):
        bad.append(key)
print("bad" if bad else "ok")
' "$hermes_ports")" || port_status="error"
  else
    port_status="unknown"
  fi
  if [ "$port_status" != ok ]; then
    if [ "$port_status" = bad ]; then
      echo "❌ Hermes đang publish cổng 9119 ra host (chỉ Caddy được publish)"; exit 1
    fi
    echo "❌ Không đọc được cổng của container Hermes để xác minh nó không publish 9119"; exit 1
  fi

  echo "✅ Caddy chạy, chỉ publish 9119 trên IP Tailscale; dashboard yêu cầu đăng nhập basic"
fi
