#!/usr/bin/env bash
# Kiểm thử scripts/server-hermes-skills-check.sh bằng stub docker và DEPLOY_DIR tạm.
# Không cần Docker, không vào server, không đọc secrets thật. Stub chạy awk thật của phần đọc
# allowlist trên một config.yaml giả, nên phép tách `mcp_servers.ops.tools.include` cũng được kiểm.
# Dùng: bash scripts/test-server-hermes-skills-check.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/server-hermes-skills-check.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0
OUT="$TMP/out"

[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/server-hermes-skills-check.sh"; exit 1; }

# Stub docker: ps/inspect/logs/exec trả lời theo biến môi trường của từng ca.
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "ps" ]; then
  if [ "${3:-}" = "-q" ]; then
    printf '%s\n' "${STUB_HERMES_ID-hermes123}"
    exit 0
  fi
fi
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "exec" ]; then
  svc="${4:-}"
  if [ "$svc" = "ops-mcp" ]; then
    cat >/dev/null
    printf '%s\n' "${STUB_OPS_OUT-}"
    if [ -n "${STUB_OPS_ERR-}" ]; then
      printf '%s\n' "$STUB_OPS_ERR" >&2
    fi
    exit "${STUB_OPS_RC:-0}"
  fi
  if [ "$svc" = "hermes" ]; then
    # Phần đọc allowlist: chạy đúng đoạn awk của script trên config.yaml giả.
    if [ "${5:-}" = "sh" ] && [ "${6:-}" = "-s" ]; then
      if [ -n "${STUB_OPS_ALLOW_CONFIG-}" ]; then
        sh -s "$STUB_OPS_ALLOW_CONFIG"
        exit $?
      fi
      cat >/dev/null
      printf '%s\n' "${STUB_OPS_ALLOW-}"
      exit "${STUB_OPS_ALLOW_RC:-0}"
    fi
    joined="$*"
    case "$joined" in
      *HERMES_HOME*) printf '%s\n' '/opt/data' ;;
      *"ls -la /opt/skills"*) printf '%s\n' 'drwxr-xr-x truong-phong' ;;
      *"head -n 4"*) printf '%s\n' '---' 'name: truong-phong' 'description: fake' '---' ;;
      *"hermes skills list"*) printf '%s\n' 'truong-phong' 'other-skill' ;;
      *quarantin*) : ;;
      *"sed -n"*) printf '%s\n' 'skills:' '  external_dirs: [/opt/skills]' ;;
      *find*) printf '%s\n' '/opt/data/skills/truong-phong/SKILL.md' ;;
      *) : ;;
    esac
    exit 0
  fi
fi
if [ "${1:-}" = "inspect" ]; then
  case "${3:-}" in
    *Image*) printf '%s\n' 'stub/hermes:test' ;;
    *StartedAt*) printf '%s\n' '2026-01-01T00:00:00.000000000Z' ;;
    *Mounts*) printf '%s\n' "${STUB_MOUNTS:-}" ;;
  esac
  exit 0
fi
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "logs" ]; then
  printf '%s\n' "${STUB_LOGS:-}"
  exit 0
fi
exit 1
STUB
chmod +x "$STUB_BIN/docker"

# Dựng DEPLOY_DIR tạm: current → thư mục release có infra/ và config.yaml giả cho phần allowlist.
make_fixture() {
  local dir="$1"
  mkdir -p "$dir/current/infra/hermes"
  cat >"$dir/current/infra/hermes/config.yaml" <<'YAML'
skills:
  external_dirs: [/opt/skills]
mcp_servers:
  github:
    url: https://example.invalid/mcp/
    tools:
      include: [issue_read, issue_write]
  ops:
    url: http://ops-mcp:8765/mcp
    timeout: 900
    tools:
      include: [list_briefs, list_script_drafts, list_dispatcher_jobs, get_bot_info, create_script_draft, send_script_draft, revise_script, resend_approval]
      prompts: false
      resources: false
YAML
}

ok() { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; sed 's/^/       | /' "$OUT" 2>/dev/null || true; }

# run_case <tên> <mã thoát> <chuỗi cần thấy> <fixture> [BIẾN_STUB=giá trị ...]
run_case() {
  local name="$1" want="$2" needle="$3" dir="$4" rc
  shift 4
  set +e
  env DEPLOY_DIR="$dir" PATH="$STUB_BIN:$PATH" \
    STUB_OPS_ALLOW_CONFIG="$dir/current/infra/hermes/config.yaml" \
    "$@" bash "$SCRIPT" >"$OUT" 2>&1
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

# assert_out <tên> <chuỗi cần thấy> — kiểm thêm trên kết quả của ca vừa chạy.
assert_out() {
  if grep -qF -- "$2" "$OUT"; then ok "$1"; else bad "$1 (thiếu: $2)"; fi
}

# assert_not <tên> <chuỗi không được có>
assert_not() {
  if grep -qF -- "$2" "$OUT"; then bad "$1 (không được có: $2)"; else ok "$1"; fi
}

ALL_8="list_briefs
list_script_drafts
list_dispatcher_jobs
get_bot_info
create_script_draft
send_script_draft
revise_script
resend_approval"
NO_REVISE="list_briefs
list_script_drafts
list_dispatcher_jobs
get_bot_info
create_script_draft
send_script_draft
resend_approval"

CASE="$TMP/case-ok"
make_fixture "$CASE"
run_case "ops-mcp trả đủ allowlist → ✅" 0 "✅ ops MCP serves all 8 allowlisted tools" "$CASE" \
  "STUB_OPS_OUT=$ALL_8"

CASE="$TMP/case-missing"
make_fixture "$CASE"
run_case "thiếu revise_script → ❌ nêu tên tool" 0 "❌ ops MCP missing: revise_script" "$CASE" \
  "STUB_OPS_OUT=$NO_REVISE"
assert_out "allowlist vẫn được in khi thiếu tool" "- Thiếu trên server: ❌ revise_script"

CASE="$TMP/case-down"
make_fixture "$CASE"
run_case "ops-mcp không chạy → ❌, vẫn in báo cáo skill" 0 "❌ ops MCP không trả lời:" "$CASE" \
  "STUB_OPS_RC=1" 'STUB_OPS_ERR=service "ops-mcp" is not running'
assert_out "lỗi ops-mcp vẫn in mục hermes skills list" '**`hermes skills list`**'
assert_out "lỗi ops-mcp vẫn in skill truong-phong" "truong-phong"

CASE="$TMP/case-killed"
make_fixture "$CASE"
run_case "lỗi một từ không bị coi là tool" 0 "❌ ops MCP không trả lời:" "$CASE" \
  "STUB_OPS_RC=137" "STUB_OPS_ERR=Killed"
assert_out "không có tool khi ops-mcp lỗi" "Tool server trả về (0):"
assert_out "tool thừa không xác định khi không so được" "(chỉ thông tin): không xác định"

CASE="$TMP/case-error"
make_fixture "$CASE"
run_case "tools/list lỗi mạng → ❌ kèm lý do ngắn" 0 "❌ ops MCP không trả lời:" "$CASE" \
  "STUB_OPS_RC=1" 'STUB_OPS_ERR=urllib.error.URLError: <urlopen error [Errno 111] Connection refused>'
assert_out "lý do lỗi mạng được nêu" "Connection refused"

CASE="$TMP/case-extra"
make_fixture "$CASE"
run_case "tool thừa ngoài allowlist chỉ là info, header ✅" 0 "✅ ops MCP serves all 8 allowlisted tools" "$CASE" \
  "STUB_OPS_OUT=$ALL_8
extra_tool"
assert_out "tool thừa được liệt kê là info" "- Có trên server nhưng không nằm trong allowlist (chỉ thông tin): ℹ️ extra_tool"
assert_not "tool thừa không tạo dấu ❌" "❌"

CASE="$TMP/case-bad-allow"
make_fixture "$CASE"
sed 's/^      include: \[.*$/      include:/' "$CASE/current/infra/hermes/config.yaml" >"$TMP/config"
mv "$TMP/config" "$CASE/current/infra/hermes/config.yaml"
run_case "allowlist không đọc được → ❌" 0 "❌ không đọc được allowlist" "$CASE" \
  "STUB_OPS_OUT=$ALL_8"
assert_out "vẫn in tool server trả về khi allowlist lỗi" "list_briefs"

CASE="$TMP/case-redact"
make_fixture "$CASE"
run_case "lỗi chứa token bị lọc" 0 "❌ ops MCP không trả lời:" "$CASE" \
  "STUB_OPS_RC=1" "STUB_OPS_ERR=request failed token=SHOULD_NOT_APPEAR"
assert_not "không in giá trị giống token" "SHOULD_NOT_APPEAR"

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
