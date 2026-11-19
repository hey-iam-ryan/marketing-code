#!/usr/bin/env bash
# Chẩn đoán vì sao Hermes không còn skill truong-phong (T043, Issue #201). Chỉ đọc.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Thu thập: mount của container hermes (đường dẫn host rút gọn, không lộ home), file trong
# /opt/skills/truong-phong và phần đầu SKILL.md, phần skills của config.yaml đang mount, skill riêng
# của Hermes trong $HERMES_HOME/skills (bản trùng tên sẽ che skill ngoài), danh sách skill theo CLI,
# các dòng log có chữ skill/quarantine/shadow (đã lọc dòng có token/key/secret), và danh sách tool
# `tools/list` của container ops-mcp đối chiếu allowlist `mcp_servers.ops.tools.include` trong
# config.yaml đang mount (chỉ đọc, không gọi tool, không ghi gì).
# Không đổi gì trên server, không đọc settings.env hay file key, không in biến môi trường.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
cd "$DEPLOY_DIR/current/infra" || { echo "❌ Không thấy bản deploy hiện tại"; exit 1; }

HERMES_ID="$(docker compose ps -q --status running hermes 2>/dev/null || true)"
if [ -z "$HERMES_ID" ]; then
  echo "=====REPORT-BEGIN====="
  echo "### Chẩn đoán skill Hermes (T043): ❌ container hermes không chạy"
  echo "=====REPORT-END====="
  exit 1
fi

redact() {
  # Bỏ home của user deploy khỏi đường dẫn; bỏ dòng có dấu hiệu bí mật.
  sed -e "s#${HOME}#~#g" | grep -v -i -E 'token|secret|password|api[_-]?key|bearer|authorization' || true
}
hx() { docker compose exec -T hermes "$@" 2>&1; }

RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"
IMAGE="$(docker inspect -f '{{.Config.Image}}' "$HERMES_ID" 2>/dev/null)"
STARTED="$(docker inspect -f '{{.State.StartedAt}}' "$HERMES_ID" 2>/dev/null | cut -c1-19)"
MOUNTS="$(docker inspect -f '{{range .Mounts}}{{.Type}} {{.Source}} -> {{.Destination}} rw={{.RW}}{{println}}{{end}}' "$HERMES_ID" 2>/dev/null \
  | sed -E 's#^(volume) [^ ]*/volumes/([^/]+)/_data#\1 \2#' | redact)"
HOME_IN="$(hx sh -c 'printf %s "${HERMES_HOME:-/opt/data}"' | tail -n1)"

EXTERNAL="$(hx sh -c 'ls -la /opt/skills /opt/skills/truong-phong 2>&1' | redact)"
SKILL_HEAD="$(hx sh -c 'head -n 4 /opt/skills/truong-phong/SKILL.md 2>&1 | cut -c1-200' | redact)"
CONFIG_SKILLS="$(hx sh -c "sed -n '/^skills:/,/^[a-z_]*:/p' \"$HOME_IN/config.yaml\" 2>&1 | head -n 8" | redact)"
LOCAL_SKILLS="$(hx sh -c "find \"$HOME_IN/skills\" -maxdepth 3 -name SKILL.md 2>&1 | head -n 40; echo; ls -la \"$HOME_IN/skills\" 2>&1 | head -n 30" | redact)"
QUARANTINE="$(hx sh -c "find \"$HOME_IN\" -maxdepth 4 -iname '*quarantin*' 2>/dev/null | head -n 20" | redact)"
CLI_LIST="$(hx sh -c 'hermes skills list 2>&1 | head -n 60' | redact)"
LOGS="$(docker compose logs --no-color --since 72h hermes 2>&1 \
  | grep -i -E 'skill|quarantin|shadow|truong-phong|external_dirs' | tail -n 40 | cut -c1-300 | redact)"

# Tool của ops-mcp: một POST JSON-RPC tools/list trong container, chỉ in tên tool đã sắp xếp.
# Nếu server từ chối tools/list khi chưa initialize thì initialize rồi thử lại một lần.
OPS_TOOLS_RAW="$(
  docker compose exec -T ops-mcp python - 2>&1 <<'PY'
import json
import os
import sys
import urllib.request

port = os.environ.get("OPS_MCP_PORT") or "8765"
url = "http://127.0.0.1:%s/mcp" % port
headers = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


def post(payload):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip() else {}


def tool_names():
    payload = post({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    if not isinstance(payload, dict) or "error" in payload:
        raise RuntimeError("tools/list bị từ chối")
    result = payload.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
        raise RuntimeError("tools/list không trả danh sách tool")
    return [item.get("name") for item in result["tools"] if isinstance(item, dict)]


try:
    names = tool_names()
except Exception:
    try:
        init = post({
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "server-hermes-skills-check", "version": "0"},
            },
        })
        version = init.get("result", {}).get("protocolVersion") if isinstance(init, dict) else None
        if isinstance(version, str) and version:
            headers["MCP-Protocol-Version"] = version
        names = tool_names()
    except Exception as exc:
        print("%s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        raise SystemExit(1)

for name in sorted({name for name in names if isinstance(name, str)}):
    print(name)
PY
)"
OPS_TOOLS_RC=$?
# Chỉ tin danh sách tool khi lệnh thành công; stderr lẫn vào (vd "Killed") không được thành tên tool.
OPS_SERVED=""
if [ "$OPS_TOOLS_RC" -eq 0 ]; then
  OPS_SERVED="$(printf '%s\n' "$OPS_TOOLS_RAW" | tr -d '\r' \
    | grep -E '^[A-Za-z0-9_.-]+$' | LC_ALL=C sort -u || true)"
fi

# Allowlist đọc từ config.yaml đang mount trong container hermes; không cần PyYAML (flow list).
OPS_ALLOW_RAW="$(
  hx sh -s "$HOME_IN/config.yaml" <<'SH'
awk '
  /^mcp_servers:[[:space:]]*(#.*)?$/ { inmcp = 1; inops = 0; next }
  inmcp && /^[^[:space:]#]/ { inmcp = 0; inops = 0 }
  inmcp && /^  [A-Za-z0-9_-]+:/ {
    name = $0
    sub(/^  /, "", name)
    sub(/:.*/, "", name)
    inops = (name == "ops")
    next
  }
  inops && /^[[:space:]]+include:[[:space:]]*\[/ {
    line = $0
    sub(/^[^[]*\[/, "", line)
    sub(/\].*/, "", line)
    total = split(line, parts, ",")
    for (i = 1; i <= total; i++) {
      gsub(/[[:space:]"]/, "", parts[i])
      if (parts[i] != "") print parts[i]
    }
    found = 1
    exit
  }
  END { if (!found) exit 3 }
' "$1"
SH
)"
OPS_ALLOW_RC=$?
OPS_ALLOW="$(printf '%s\n' "$OPS_ALLOW_RAW" | tr -d '\r' \
  | grep -E '^[A-Za-z0-9_.-]+$' | LC_ALL=C sort -u || true)"

OPS_MISSING=""
OPS_EXTRA=""
if [ "$OPS_TOOLS_RC" -eq 0 ] && [ "$OPS_ALLOW_RC" -eq 0 ] && [ -n "$OPS_ALLOW" ]; then
  while IFS= read -r tool; do
    [ -n "$tool" ] || continue
    if ! printf '%s\n' "$OPS_SERVED" | grep -qxF -- "$tool"; then
      OPS_MISSING="${OPS_MISSING}${OPS_MISSING:+, }$tool"
    fi
  done <<<"$OPS_ALLOW"
  while IFS= read -r tool; do
    [ -n "$tool" ] || continue
    if ! printf '%s\n' "$OPS_ALLOW" | grep -qxF -- "$tool"; then
      OPS_EXTRA="${OPS_EXTRA}${OPS_EXTRA:+, }$tool"
    fi
  done <<<"$OPS_SERVED"
fi

OPS_SERVED_COUNT="$(printf '%s\n' "$OPS_SERVED" | grep -c . || true)"
OPS_ALLOW_COUNT="$(printf '%s\n' "$OPS_ALLOW" | grep -c . || true)"
OPS_REASON="$(printf '%s\n' "$OPS_TOOLS_RAW" | head -n 3 | cut -c1-300 | redact \
  | tr '\n' ' ' | sed 's/[[:space:]]*$//' | cut -c1-300)"

if [ "$OPS_TOOLS_RC" -ne 0 ]; then
  OPS_STATUS="❌ ops MCP không trả lời: ${OPS_REASON:-không rõ lỗi}"
elif [ -z "$OPS_SERVED" ]; then
  OPS_STATUS="❌ ops MCP trả danh sách tool rỗng"
elif [ "$OPS_ALLOW_RC" -ne 0 ] || [ -z "$OPS_ALLOW" ]; then
  OPS_STATUS="❌ không đọc được allowlist mcp_servers.ops.tools.include"
elif [ -n "$OPS_MISSING" ]; then
  OPS_STATUS="❌ ops MCP missing: $OPS_MISSING"
else
  OPS_STATUS="✅ ops MCP serves all $OPS_ALLOW_COUNT allowlisted tools"
fi

OPS_TOOLS_VIEW="${OPS_SERVED:-không có}"
OPS_ALLOW_VIEW="${OPS_ALLOW:-không có}"
OPS_MISSING_VIEW="không xác định"
if [ "$OPS_TOOLS_RC" -eq 0 ] && [ "$OPS_ALLOW_RC" -eq 0 ] && [ -n "$OPS_ALLOW" ]; then
  OPS_MISSING_VIEW="không có"
  if [ -n "$OPS_MISSING" ]; then OPS_MISSING_VIEW="❌ $OPS_MISSING"; fi
fi
OPS_EXTRA_VIEW="không xác định"
if [ "$OPS_TOOLS_RC" -eq 0 ] && [ "$OPS_ALLOW_RC" -eq 0 ] && [ -n "$OPS_ALLOW" ]; then
  OPS_EXTRA_VIEW="không có"
fi
if [ -n "$OPS_EXTRA" ]; then OPS_EXTRA_VIEW="ℹ️ $OPS_EXTRA"; fi

found="❓"
if printf '%s' "$CLI_LIST" | grep -q 'truong-phong'; then found="✅ CLI liệt kê truong-phong"; else found="❌ CLI không liệt kê truong-phong"; fi

echo "=====REPORT-BEGIN====="
cat <<EOF
### Chẩn đoán skill Hermes (T043): ${found} · ${OPS_STATUS}

Bản đang chạy: \`$RELEASE\` · image \`$IMAGE\` · container chạy từ $STARTED · \`HERMES_HOME\` = \`$HOME_IN\`

**Mount của container hermes** (đường dẫn host rút gọn)
\`\`\`
$MOUNTS
\`\`\`

**Skill ngoài: \`/opt/skills\`**
\`\`\`
$EXTERNAL
\`\`\`

**Đầu \`SKILL.md\` trong container**
\`\`\`
$SKILL_HEAD
\`\`\`

**Phần \`skills:\` của config.yaml đang dùng**
\`\`\`
$CONFIG_SKILLS
\`\`\`

**Skill riêng của Hermes (\`$HOME_IN/skills\`; bản trùng tên sẽ che skill ngoài)**
\`\`\`
$LOCAL_SKILLS
\`\`\`

**Thư mục/tệp quarantine trong \`$HOME_IN\`**
\`\`\`
${QUARANTINE:-không có}
\`\`\`

**\`hermes skills list\`**
\`\`\`
$CLI_LIST
\`\`\`

**Ops MCP tools** (\`tools/list\` qua \`docker compose exec ops-mcp\`)

Trạng thái: ${OPS_STATUS}

Tool server trả về (${OPS_SERVED_COUNT:-0}):
\`\`\`
$OPS_TOOLS_VIEW
\`\`\`

Allowlist \`mcp_servers.ops.tools.include\` (${OPS_ALLOW_COUNT:-0}):
\`\`\`
$OPS_ALLOW_VIEW
\`\`\`

- Thiếu trên server: ${OPS_MISSING_VIEW}
- Có trên server nhưng không nằm trong allowlist (chỉ thông tin): ${OPS_EXTRA_VIEW}

<details><summary>Log hermes 72 giờ có chữ skill/quarantine/shadow (40 dòng cuối)</summary>

\`\`\`
${LOGS:-không có dòng nào}
\`\`\`
</details>
EOF
echo "=====REPORT-END====="
