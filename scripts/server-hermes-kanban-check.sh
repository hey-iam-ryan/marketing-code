#!/usr/bin/env bash
# Kiểm Kanban của Hermes trên đúng image đang chạy (T067, phase 00). Chỉ đọc.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Thu thập: phiên bản Hermes và image đang chạy, `hermes kanban --help` cùng `--help` của từng lệnh
# boards, create, edit, comment, block, unblock, complete, request-review, list, show, runs, assign,
# archive (lệnh thiếu ghi "không có"), board hiện có (`boards list --json` nếu image hỗ trợ), số task
# theo trạng thái từ `list --json` (chỉ đếm, không in thân task), phần `kanban:` của config.yaml đang
# mount, và việc bộ điều phối trong gateway có bật hay không. Kiểm thêm tab Pipeline: danh sách
# `GET /api/dashboard/plugins` có `marketing-pipeline` và `marketing-tasks` (bỏ qua nếu dashboard tắt) và container Hermes
# đọc được `/ops-status/dispatcher-status.json` (chỉ in kích thước, không in nội dung).
# Không tạo board/task, không dispatch, không ghi gì trên server; không đọc file key, không in biến
# môi trường hay giá trị bí mật.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
cd "$DEPLOY_DIR/current/infra" || { echo "❌ Không thấy bản deploy hiện tại"; exit 1; }

HERMES_ID="$(docker compose ps -q --status running hermes 2>/dev/null || true)"
if [ -z "$HERMES_ID" ]; then
  echo "=====REPORT-BEGIN====="
  echo "### Kiểm Kanban Hermes (T067): ❌ container hermes không chạy"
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
CMD="$(docker inspect -f '{{.Config.Cmd}}' "$HERMES_ID" 2>/dev/null | redact)"
HOME_IN="$(hx sh -c 'printf %s "${HERMES_HOME:-/opt/data}"' | tail -n1)"

VERSION="$(hx hermes --version | head -n 5 | cut -c1-200 | redact)"
if [ -z "$VERSION" ]; then VERSION="không đọc được"; fi

# Trợ giúp một lệnh con của `hermes kanban`; lệnh thiếu in "không có" và trả mã 1.
help_of() {
  local out rc
  out="$(hx sh -c "hermes kanban $1 --help")"; rc=$?
  out="$(printf '%s\n' "$out" | head -n 60 | cut -c1-200 | redact)"
  if [ "$rc" -ne 0 ] \
     || printf '%s' "$out" | grep -qiE 'no such command|unknown command|invalid choice|unrecognized|not found'; then
    printf 'không có\n'
    return 1
  fi
  printf '%s\n' "$out"
  return 0
}

VERBS="boards create edit comment block unblock complete request-review list show runs assign archive"
HELP_MISSING=""
HELP_BLOCKS=""
BOARDS_OK=0
LIST_OK=0
for verb in $VERBS; do
  if out="$(help_of "$verb")"; then
    case "$verb" in
      boards) BOARDS_OK=1 ;;
      list) LIST_OK=1 ;;
    esac
  else
    HELP_MISSING="$HELP_MISSING $verb"
  fi
  HELP_BLOCKS="${HELP_BLOCKS}
**\`hermes kanban $verb --help\`**
\`\`\`
$out
\`\`\`
"
done

ROOT_HELP="$(hx sh -c 'hermes kanban --help')"; ROOT_RC=$?
ROOT_HELP="$(printf '%s\n' "$ROOT_HELP" | head -n 60 | cut -c1-200 | redact)"

verdict="✅ có Kanban CLI và đủ lệnh cần"
if [ "$ROOT_RC" -ne 0 ] || [ -z "$ROOT_HELP" ]; then
  verdict="❌ không có Kanban CLI trên image này"
elif [ -n "$HELP_MISSING" ]; then
  verdict="⚠️ có Kanban CLI, thiếu lệnh:$HELP_MISSING"
fi

# Board hiện có: ưu tiên --json, không có thì liệt kê dạng thường. Chỉ đọc.
if [ "$BOARDS_OK" = 1 ]; then
  BOARDS_JSON="$(hx sh -c 'hermes kanban boards list --json')"; BOARDS_RC=$?
  if [ "$BOARDS_RC" -eq 0 ] && printf '%s' "$BOARDS_JSON" | grep -qE '^[[:space:]]*[\[{]'; then
    BOARDS_LIST="$(printf '%s\n' "$BOARDS_JSON" | head -n 40 | cut -c1-500 | redact)"
    BOARDS_MODE="--json"
  else
    BOARDS_LIST="$(hx sh -c 'hermes kanban boards list' | head -n 40 | cut -c1-300 | redact)"
    BOARDS_MODE="không hỗ trợ --json; liệt kê dạng thường"
  fi
else
  BOARDS_LIST="không có"
  BOARDS_MODE="lệnh boards không có"
fi
if [ -z "$BOARDS_LIST" ]; then BOARDS_LIST="không có"; fi

# Đếm task theo trạng thái từ `list --json`; không in thân task, chỉ in số lượng.
read -r -d '' COUNT_PY <<'PY'
import collections, json, sys

raw = sys.stdin.read()
try:
    data = json.loads(raw)
except Exception as exc:  # noqa: BLE001 - chỉ báo loại lỗi, không in nội dung
    print("JSON không đọc được:", type(exc).__name__)
    raise SystemExit(0)

if isinstance(data, dict):
    for key in ("tasks", "items", "rows"):
        if isinstance(data.get(key), list):
            data = data[key]
            break
if not isinstance(data, list):
    print("JSON không phải danh sách task")
    raise SystemExit(0)

rows = [row for row in data if isinstance(row, dict)]
counts = collections.Counter(str(row.get("status") or "?") for row in rows)
print(f"tổng: {len(rows)} task")
for status in sorted(counts):
    print(f"- {status}: {counts[status]}")
PY

COUNTS="lệnh \`list\` không có"
if [ "$LIST_OK" = 1 ]; then
  LIST_JSON="$(hx sh -c 'hermes kanban list --json')"; LIST_RC=$?
  if [ "$LIST_RC" -ne 0 ]; then
    COUNTS="lệnh \`list --json\` lỗi (mã thoát $LIST_RC)"
  elif ! printf '%s' "$LIST_JSON" | grep -qE '^[[:space:]]*[\[{]'; then
    COUNTS="\`list --json\` không trả JSON hợp lệ (có thể bản này chưa hỗ trợ \`--json\`)"
  elif command -v python3 >/dev/null 2>&1; then
    COUNTS="$(printf '%s' "$LIST_JSON" | python3 -c "$COUNT_PY" 2>&1 | head -n 20 | redact)"
  else
    COUNTS="máy chạy thiếu python3 nên không đếm được (không in JSON)"
  fi
fi

# Phần `kanban:` của config.yaml đang mount; không đọc file khác, không in biến môi trường.
CONFIG_READABLE="$(hx sh -c "test -r \"$HOME_IN/config.yaml\" && echo yes || echo no" | tail -n1)"
if [ "$CONFIG_READABLE" = "yes" ]; then
  KANBAN_CONFIG="$(hx sh -c "awk '/^kanban:/{p=1} p && /^[a-z_]+:/ && !/^kanban:/{exit} p' \"$HOME_IN/config.yaml\" 2>&1 | head -n 20" | redact)"
else
  KANBAN_CONFIG=""
fi
if [ -z "$KANBAN_CONFIG" ]; then KANBAN_CONFIG="không có mục kanban: (dùng mặc định)"; fi

DISPATCH_CONFIG="$(printf '%s\n' "$KANBAN_CONFIG" \
  | awk -F': *' '/^[[:space:]]*dispatch_in_gateway:/{print $2; found=1} END{if (!found) print "(không có, mặc định bật)"}')"
DISPATCH_ENV="$(hx sh -c 'v=${HERMES_KANBAN_DISPATCH_IN_GATEWAY:-}; case "$v" in "") echo "(không đặt)" ;; 0|false|no|off) echo "tắt" ;; *) echo "bật" ;; esac' \
  | tail -n1 | redact)"


# Tab Kanban của dashboard là plugin đóng gói sẵn (plugins/kanban/dashboard/manifest.json); chỉ đọc.
PLUGIN_FILES="$(hx sh -c 'for d in /opt/hermes /usr/local/lib; do [ -d "$d" ] && find "$d" -maxdepth 6 -path "*plugins/kanban*" -name manifest.json 2>/dev/null; done | head -n 5' | redact)"
[ -n "$PLUGIN_FILES" ] || PLUGIN_FILES="không thấy manifest plugin kanban trong image"
DASH_CONFIG=""
if [ "$CONFIG_READABLE" = "yes" ]; then
  DASH_CONFIG="$(hx sh -c "awk '/^dashboard:/{p=1} p && /^[a-z_]+:/ && !/^dashboard:/{exit} p' \"$HOME_IN/config.yaml\" 2>&1 | head -n 20" | redact)"
fi
[ -n "$DASH_CONFIG" ] || DASH_CONFIG="không có mục dashboard: (dùng mặc định)"
DASH_ENV="$(hx sh -c 'echo "HERMES_DASHBOARD=${HERMES_DASHBOARD:-}"; echo "HERMES_DASHBOARD_PORT=${HERMES_DASHBOARD_PORT:-}"' | redact)"
DASH_HTTP="$(hx sh -c 'p=${HERMES_DASHBOARD_PORT:-9119}; if command -v curl >/dev/null 2>&1; then for u in / /api/dashboard/plugins /api/plugins/kanban/board; do printf "%s -> " "$u"; curl -s -o /dev/null -m 5 -w "%{http_code}\n" "http://127.0.0.1:$p$u"; done; else echo "không có curl trong container"; fi' | redact)"
DASH_PROCS="$(hx sh -c 'ps -eo args 2>/dev/null | grep -i dashboard | grep -v grep | cut -c1-120 | head -n 5' | redact)"
[ -n "$DASH_PROCS" ] || DASH_PROCS="không thấy tiến trình dashboard trong container hermes"

# Plugin Pipeline có trong danh sách plugin không. Dashboard tắt thì bỏ qua kèm ghi chú;
# dashboard bật nhưng cần đăng nhập (401/403) cũng chỉ ghi nhận, không coi là lỗi plugin.
DASH_ENABLED="$(hx sh -c 'v=${HERMES_DASHBOARD:-}; case "$v" in ""|0|false|no|off) echo off ;; *) echo on ;; esac' \
  | tail -n1 | redact)"
PIPELINE_PLUGIN="bỏ qua: dashboard đang tắt (HERMES_DASHBOARD không bật)"
if [ "$DASH_ENABLED" = "on" ]; then
  PIPELINE_PLUGIN="$(hx sh -c 'p=${HERMES_DASHBOARD_PORT:-9119};
    if ! command -v curl >/dev/null 2>&1; then echo "không có curl trong container"; exit 0; fi
    code=$(curl -s -o /dev/null -m 5 -w "%{http_code}" "http://127.0.0.1:$p/api/dashboard/plugins")
    if [ "$code" != "200" ]; then
      echo "dashboard trả HTTP $code cho /api/dashboard/plugins (có thể cần đăng nhập) — chưa xác nhận được plugin"
      exit 0
    fi
    if curl -s -m 5 "http://127.0.0.1:$p/api/dashboard/plugins" | grep -q "marketing-pipeline"; then
      echo "✅ có marketing-pipeline trong /api/dashboard/plugins"
    else
      echo "❌ KHÔNG thấy marketing-pipeline trong /api/dashboard/plugins"
    fi' 2>&1 | head -n 3 | redact)"
fi

# Plugin Tasks (T083): cùng cách kiểm như Pipeline.
TASKS_PLUGIN="bỏ qua: dashboard đang tắt (HERMES_DASHBOARD không bật)"
if [ "$DASH_ENABLED" = "on" ]; then
  TASKS_PLUGIN="$(hx sh -c 'p=${HERMES_DASHBOARD_PORT:-9119};
    if ! command -v curl >/dev/null 2>&1; then echo "không có curl trong container"; exit 0; fi
    code=$(curl -s -o /dev/null -m 5 -w "%{http_code}" "http://127.0.0.1:$p/api/dashboard/plugins")
    if [ "$code" != "200" ]; then
      echo "dashboard trả HTTP $code cho /api/dashboard/plugins (có thể cần đăng nhập) — chưa xác nhận được plugin"
      exit 0
    fi
    if curl -s -m 5 "http://127.0.0.1:$p/api/dashboard/plugins" | grep -q "marketing-tasks"; then
      echo "✅ có marketing-tasks trong /api/dashboard/plugins"
    else
      echo "❌ KHÔNG thấy marketing-tasks trong /api/dashboard/plugins"
    fi' 2>&1 | head -n 3 | redact)"
fi

# Quyền đọc bản trạng thái Ops từ container Hermes. Chỉ in đường dẫn container và kích
# thước; tuyệt đối không in nội dung (có thể chứa lỗi vận hành của job).
OPS_STATUS="$(hx sh -c 'f=${PIPELINE_STATUS_FILE:-/ops-status/dispatcher-status.json};
  if [ ! -e "$f" ]; then echo "❌ không thấy $f"; exit 0; fi
  if [ ! -r "$f" ]; then echo "❌ không đọc được $f"; exit 0; fi
  size=$(wc -c <"$f" | tr -d " ")
  echo "✅ đọc được $f (${size} byte; không in nội dung)"' 2>&1 | head -n 2 | redact)"

echo "=====REPORT-BEGIN====="
cat <<EOF
### Kiểm Kanban Hermes (T067): ${verdict}

Bản đang chạy: \`$RELEASE\` · image \`$IMAGE\` · container chạy từ $STARTED · \`HERMES_HOME\` = \`$HOME_IN\` · lệnh khởi động: \`$CMD\`

**Phiên bản Hermes**
\`\`\`
$VERSION
\`\`\`

**\`hermes kanban --help\`**
\`\`\`
${ROOT_HELP:-không có}
\`\`\`

**Bộ điều phối trong gateway**
- \`kanban.dispatch_in_gateway\` trong config.yaml: $DISPATCH_CONFIG
- ghi đè bằng \`HERMES_KANBAN_DISPATCH_IN_GATEWAY\`: $DISPATCH_ENV
- bằng chứng gateway đang chạy: lệnh khởi động container là \`$CMD\` (bộ điều phối chạy trong tiến trình gateway)

**Phần \`kanban:\` của config.yaml đang mount** (chỉ đọc; không in biến môi trường)
\`\`\`
$KANBAN_CONFIG
\`\`\`

**Board hiện có** ($BOARDS_MODE)
\`\`\`
$BOARDS_LIST
\`\`\`

**Đếm task theo trạng thái** (\`hermes kanban list --json\`; không in thân task)
\`\`\`
$COUNTS
\`\`\`

<details><summary>Trợ giúp từng lệnh kanban (tối đa 60 dòng mỗi lệnh; lệnh thiếu ghi "không có")</summary>

$HELP_BLOCKS
</details>
EOF
cat <<EOF

**Dashboard và tab Kanban** (chỉ đọc)
- Manifest plugin kanban:
\`\`\`
$PLUGIN_FILES
\`\`\`
- Cấu hình \`dashboard:\` đang mount:
\`\`\`
$DASH_CONFIG
\`\`\`
- Biến dashboard:
\`\`\`
$DASH_ENV
\`\`\`
- Tiến trình dashboard:
\`\`\`
$DASH_PROCS
\`\`\`
- Mã HTTP trong container (không gửi đăng nhập):
\`\`\`
$DASH_HTTP
\`\`\`
- Plugin \`marketing-pipeline\` trong \`GET /api/dashboard/plugins\`:
\`\`\`
$PIPELINE_PLUGIN
\`\`\`
- Plugin \`marketing-tasks\` trong \`GET /api/dashboard/plugins\`:
\`\`\`
$TASKS_PLUGIN
\`\`\`
- Hermes đọc bản trạng thái Ops (chỉ kích thước, không nội dung):
\`\`\`
$OPS_STATUS
\`\`\`
EOF
echo "=====REPORT-END====="
