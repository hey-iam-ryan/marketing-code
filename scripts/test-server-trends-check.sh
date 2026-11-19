#!/usr/bin/env bash
# Kiểm thử scripts/server-trends-check.sh bằng stub docker và thư mục tạm.
# Không cần Docker daemon, không vào server, không đọc secrets: chỉ kiểm tra dòng cấu hình
# stories đọc trong container (tên biến + đã đặt/chưa đặt, không in giá trị key), thứ tự
# đọc cấu hình trước khi chạy stories và việc nối workflow → script.
# Dùng: bash scripts/test-server-trends-check.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/server-trends-check.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

check() { if eval "$2"; then PASS=$((PASS + 1)); else FAIL=$((FAIL + 1)); echo "FAIL: $1"; fi; }
report_of() { awk '/^=====REPORT-BEGIN=====$/{p=1; next} /^=====REPORT-END=====$/{p=0} p' "$1"; }

[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/server-trends-check.sh"; exit 1; }

# --- stub docker/timeout: chạy thật probe python3 -c, giả lập hai lệnh content -------------
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/timeout" <<'STUB'
#!/usr/bin/env bash
set -u
shift
exec "$@"
STUB
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
printf '%s\n' "$*" >>"${STUB_CALLS:-/dev/null}"
mode=""
for arg in "$@"; do
  case "$arg" in
    ps|exec) mode="$arg" ;;
  esac
done
case "$mode" in
  ps) printf 'ops-id\n' ;;
  exec)
    joined="$*"
    case "$joined" in
      *content.trends*) printf '%s\n' "${STUB_TRENDS_OUT:-}"; exit "${STUB_TRENDS_RC:-0}" ;;
      *"content stories"*) printf '%s\n' "${STUB_STORIES_OUT:-}"; exit "${STUB_STORIES_RC:-0}" ;;
    esac
    # Bỏ "exec -T ops", chạy python3 thật cho probe cấu hình (-c ...).
    while [ "$#" -gt 0 ] && [ "$1" != "python3" ]; do shift; done
    shift || true
    exec python3 "$@"
    ;;
esac
exit 0
STUB
chmod +x "$STUB_BIN/docker" "$STUB_BIN/timeout"

# Bản "đang chạy" giả: script chỉ cần cd vào infra/.
DEPLOY="$TMP/deploy"
mkdir -p "$DEPLOY/rel-20260101-1200/infra"
ln -s "$DEPLOY/rel-20260101-1200" "$DEPLOY/current"
export DEPLOY_DIR="$DEPLOY" PATH="$STUB_BIN:$PATH" STUB_CALLS="$TMP/calls"
export STUB_TRENDS_OUT="### đo trend ok" STUB_STORIES_OUT="stories ok"

# --- ca 1: cấu hình đủ, key chỉ hiện đã đặt/chưa đặt, đọc trước khi chạy stories -----------
: >"$TMP/calls"
export STORY_LLM_PROVIDER="openrouter"
export STORY_MODEL="story/test-model:free"
export MODEL_CHEAP="openrouter/test-model:free"
export TEXT_LLM_PROVIDER="opencode-go"
export OPENROUTER_API_KEY="sk-or-v1-SECRET-should-not-appear"
export OPENCODE_API_KEY=""
OUT="$TMP/out"
if bash "$SCRIPT" check-1 30 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report"
check "chạy xong trả mã 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "báo cáo có STORY_LLM_PROVIDER" 'grep -q "STORY_LLM_PROVIDER=openrouter" "$TMP/report"'
check "báo cáo có STORY_MODEL" 'grep -q "STORY_MODEL=story/test-model:free" "$TMP/report"'
check "báo cáo có MODEL_CHEAP" 'grep -q "MODEL_CHEAP=openrouter/test-model:free" "$TMP/report"'
check "báo cáo có TEXT_LLM_PROVIDER" 'grep -q "TEXT_LLM_PROVIDER=opencode-go" "$TMP/report"'
check "key chỉ hiện đã đặt/chưa đặt" \
  'grep -q "OPENROUTER_API_KEY=đã đặt" "$TMP/report" && grep -q "OPENCODE_API_KEY=chưa đặt" "$TMP/report"'
check "không in giá trị key" \
  '! grep -q "SECRET-should-not-appear" "$TMP/report" && ! grep -q "SECRET-should-not-appear" "$TMP/calls"'
cfg_line="$(grep -n "STORY_LLM_PROVIDER=" "$TMP/calls" | head -1 | cut -d: -f1 || true)"
stories_line="$(grep -n "content stories" "$TMP/calls" | head -1 | cut -d: -f1 || true)"
if [ -n "$cfg_line" ] && [ -n "$stories_line" ] && [ "$cfg_line" -lt "$stories_line" ]; then
  PASS=$((PASS + 1))
else
  FAIL=$((FAIL + 1))
  echo "FAIL: đọc cấu hình trước khi chạy stories"
fi

# --- ca 2: biến trống hiện mặc định/(trống); key OpenCode đã đặt --------------------------
: >"$TMP/calls"
unset STORY_LLM_PROVIDER STORY_MODEL MODEL_CHEAP TEXT_LLM_PROVIDER OPENROUTER_API_KEY
export OPENCODE_API_KEY="opencode-key-not-real"
if bash "$SCRIPT" check-2 30 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report"
check "STORY_MODEL trống hiện dùng MODEL_CHEAP" \
  'grep -q "STORY_MODEL=(trống, dùng MODEL_CHEAP)" "$TMP/report"'
check "STORY_LLM_PROVIDER trống hiện mặc định openrouter" \
  'grep -q "STORY_LLM_PROVIDER=(mặc định openrouter)" "$TMP/report"'
check "MODEL_CHEAP trống hiện (trống)" 'grep -q "MODEL_CHEAP=(trống)" "$TMP/report"'
check "TEXT_LLM_PROVIDER trống hiện mặc định openrouter" \
  'grep -q "TEXT_LLM_PROVIDER=(mặc định openrouter)" "$TMP/report"'
check "OPENROUTER_API_KEY chưa đặt" 'grep -q "OPENROUTER_API_KEY=chưa đặt" "$TMP/report"'
check "OPENCODE_API_KEY đã đặt" 'grep -q "OPENCODE_API_KEY=đã đặt" "$TMP/report"'
check "không in giá trị key OpenCode" '! grep -q "opencode-key-not-real" "$TMP/report"'

# --- ca 3: stories lỗi vẫn có báo cáo kèm dòng cấu hình -----------------------------------
: >"$TMP/calls"
export STORY_LLM_PROVIDER="openrouter" MODEL_CHEAP="x/y:free" TEXT_LLM_PROVIDER=""
export OPENROUTER_API_KEY="" OPENCODE_API_KEY=""
export STUB_STORIES_OUT="❌ OpenRouter trả HTTP 404; model có thể không hỗ trợ response_format"
export STUB_STORIES_RC=1
if bash "$SCRIPT" check-3 30 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report"
check "stories lỗi vẫn có báo cáo và dòng cấu hình" \
  'grep -q "❌ thoát mã 1" "$TMP/report" && grep -q "STORY_LLM_PROVIDER=openrouter" "$TMP/report"'
check "TEXT_LLM_PROVIDER trống vẫn hiện mặc định openrouter" \
  'grep -q "TEXT_LLM_PROVIDER=(mặc định openrouter)" "$TMP/report"'

# --- ca 4: nối workflow → script ----------------------------------------------------------
check "server-check-ssh.sh ánh xạ trends → server-trends-check.sh" \
  'grep -q "trends) REMOTE_SCRIPT=\"\$SRC/scripts/server-trends-check.sh\"" "$ROOT/scripts/server-check-ssh.sh"'
check "workflow có lựa chọn trends" \
  'grep -Eq "options: \[([a-z-]+, )*trends(, [a-z-]+)*\]" "$ROOT/.github/workflows/server-check.yml"'

echo "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" = "0" ]
