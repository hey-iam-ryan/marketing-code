#!/usr/bin/env bash
# Kiểm thử scripts/approval_diagnostics.py bằng stub docker và thư mục tạm.
# Không cần Docker daemon, không vào server, không đọc secrets: chỉ kiểm tra cách thu thập,
# kết luận, làm sạch token/chat id và việc nối workflow → script.
# Dùng: bash scripts/test-server-approvals-check.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/approval_diagnostics.py"
SSH_SCRIPT="$ROOT/scripts/server-check-ssh.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
OUT="$TMP/out"
CALLS="$TMP/calls"
PASS=0
FAIL=0

[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/approval_diagnostics.py"; exit 1; }

ok() { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$OUT" 2>/dev/null || true; }
check() {
  if eval "$2"; then ok "$1"; else bad "$1"; fi
}
report_of() { awk '/^=====REPORT-BEGIN=====$/{p=1; next} /^=====REPORT-END=====$/{p=0} p' "$1"; }

# --- stub docker: trả lời các lệnh đọc, ghi lại lệnh đã gọi --------------------------------
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
printf '%s\n' "$*" >>"${STUB_CALLS:?}"
if [ "${1:-}" = "inspect" ]; then
  case "$*" in
    *State.Health*) printf '%s\n' "${STUB_HEALTH:-healthy}" ;;
    *) printf '%s\n' "${STUB_STARTED:-2026-01-01T00:00:00Z}" ;;
  esac
  exit 0
fi
if [ "${1:-}" != "compose" ]; then exit 1; fi
shift
case "${1:-}" in
  ps)
    case "$*" in
      *--services*) printf '%s\n' "${STUB_SERVICES:-ops}" ;;
      *-q*) printf '%s\n' "${STUB_OPS_ID:-ops-id}" ;;
    esac
    exit 0
    ;;
  exec)
    service="${3:-}"
    shift 3
    if [ "${1:-}" = "sh" ]; then
      case "$service" in
        ops) printf '%s\n' "${STUB_HOLDER_OPS:-}" ;;
        ops-mcp) printf '%s\n' "${STUB_HOLDER_OPS_MCP:-}" ;;
        hermes) printf '%s\n' "${STUB_HOLDER_HERMES:-}" ;;
      esac
      exit "${STUB_EXEC_RC:-0}"
    fi
    if [ "${1:-}" = "python3" ]; then
      cat >"${STUB_DISCARD:?}"
      if [ -n "${STUB_PROBE_FILE:-}" ] && [ -f "${STUB_PROBE_FILE}" ]; then
        printf 'APPROVAL_PROBE '
        cat "${STUB_PROBE_FILE}"
        printf '\n'
      fi
      exit "${STUB_PROBE_RC:-0}"
    fi
    exit 1
    ;;
  logs)
    if [ -n "${STUB_LOGS_FILE:-}" ] && [ -f "${STUB_LOGS_FILE}" ]; then
      cat "${STUB_LOGS_FILE}"
    fi
    exit 0
    ;;
esac
exit 0
STUB
chmod +x "$STUB_BIN/docker"

# Bản "đang chạy" giả: chỉ cần infra/ để script cd vào và đọc release.
DEPLOY="$TMP/deploy"
mkdir -p "$DEPLOY/rel-20260101-1200/infra"
ln -s "$DEPLOY/rel-20260101-1200" "$DEPLOY/current"

export DEPLOY_DIR="$DEPLOY" PATH="$STUB_BIN:$PATH" STUB_CALLS="$CALLS"
export STUB_DISCARD="$TMP/discard"
export HOME="$TMP/home"
mkdir -p "$HOME"

NOW="$(python3 -c 'import time; print(int(time.time()))')"
BOT_TOKEN="123456789:$(printf 'A%.0s' {1..35})"
CHAT_ID="-1001234567890"
USER_ID="987654321"

write_probe() {  # $1 = đường dẫn, $2 = JSON (một dòng)
  printf '%s\n' "$2" >"$1"
}

probe_healthy="$TMP/probe-healthy.json"
write_probe "$probe_healthy" "{\"approval_enabled\":true,\"token_present\":true,\"webhook\":{\"checked\":true,\"url_set\":false,\"pending_update_count\":0,\"last_error_date\":null,\"last_error_message\":null,\"error\":null},\"store\":{\"present\":true,\"path\":\"/data/ops-approvals.db\",\"error\":null,\"pending\":[],\"decisions\":[{\"at\":$((NOW - 60)),\"action\":\"approved\",\"content_id\":\"vn-0200\",\"authorized\":true}],\"offset\":120},\"processes\":[\"python3 (pid 7)\"]}"

probe_webhook="$TMP/probe-webhook.json"
write_probe "$probe_webhook" "{\"approval_enabled\":true,\"token_present\":true,\"webhook\":{\"checked\":true,\"url_set\":true,\"pending_update_count\":2,\"last_error_date\":null,\"last_error_message\":null,\"error\":null},\"store\":{\"present\":true,\"path\":\"/data/ops-approvals.db\",\"error\":null,\"pending\":[{\"short_id\":\"AbCdEfGh\",\"kind\":\"package\",\"content_id\":\"vn-0201\",\"created_at\":$((NOW - 43200))}],\"decisions\":[],\"offset\":100},\"processes\":[\"python3 (pid 7)\"]}"

probe_secret="$TMP/probe-secret.json"
write_probe "$probe_secret" "{\"approval_enabled\":true,\"token_present\":true,\"webhook\":{\"checked\":true,\"url_set\":false,\"pending_update_count\":0,\"last_error_date\":$NOW,\"last_error_message\":\"lỗi $BOT_TOKEN chat_id=$CHAT_ID\",\"error\":null},\"store\":{\"present\":true,\"path\":\"/data/ops-approvals.db\",\"error\":null,\"pending\":[],\"decisions\":[],\"offset\":1},\"processes\":[\"python3 (pid 7)\"]}"

run_check() {  # chạy script với env hiện tại; trả mã thoát
  set +e
  python3 "$SCRIPT" check-1 120 0 >"$OUT" 2>&1
  local rc=$?
  set -e
  echo "$rc"
}

export STUB_PROBE_FILE="$probe_healthy"
: >"$CALLS"
rc="$(run_check)"
report_of "$OUT" >"$TMP/report"
check "ca ổn: mã thoát 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "ca ổn: kết luận ổn" 'grep -q "^### Chẩn đoán duyệt Telegram: ✅ ổn" "$TMP/report"'
check "ca ổn: có đúng một cặp dấu báo cáo" \
  '[ "$(grep -c "^=====REPORT-BEGIN=====$" "$OUT")" = "1" ] && [ "$(grep -c "^=====REPORT-END=====$" "$OUT")" = "1" ]'
check "ca ổn: có mục getWebhookInfo và sổ duyệt" \
  'grep -q "getWebhookInfo" "$TMP/report" && grep -q "Sổ duyệt" "$TMP/report"'
check "ca ổn: hiện quyết định gần nhất" 'grep -q "approved.*vn-0200.*authorized: có" "$TMP/report"'
check "ca ổn: có gọi probe ops và không gọi getUpdates" \
  'grep -q "compose exec -T ops python3 -" "$CALLS" && ! grep -qi "getupdates" "$CALLS"'

export STUB_PROBE_FILE="$probe_webhook"
: >"$CALLS"
rc="$(run_check)"
report_of "$OUT" >"$TMP/report"
check "webhook bật: mã thoát 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "webhook bật: kết luận nêu webhook" \
  'grep -q "webhook đang bật: getUpdates không nhận được nút" "$TMP/report"'
check "webhook bật: nêu số update đang chờ" 'grep -q "Telegram còn 2 update chưa ai đọc" "$TMP/report"'
check "webhook bật: nêu yêu cầu chờ vn-0201" 'grep -q "vn-0201.*package.*AbCdEfGh" "$TMP/report"'
check "webhook bật: nêu chưa thấy callback" 'grep -q "chưa thấy callback nào tới Ops" "$TMP/report"'

export STUB_PROBE_FILE="$probe_healthy"
export STUB_SERVICES=$'ops\nhermes'
export STUB_HOLDER_OPS="TELEGRAM_CHANNEL_BOT_TOKEN=0123456789"
export STUB_HOLDER_HERMES="TELEGRAM_BOT_TOKEN=0123456789"
: >"$CALLS"
rc="$(run_check)"
report_of "$OUT" >"$TMP/report"
check "trùng token: mã thoát 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "trùng token: kết luận hai tiến trình" 'grep -q "hai tiến trình cùng đọc bot" "$TMP/report"'
check "trùng token: đánh dấu ⚠️ trùng" 'grep -q "0123456789.*⚠️ trùng" "$TMP/report"'
check "trùng token: chỉ in hash, không in giá trị" '! grep -q "$BOT_TOKEN" "$TMP/report"'

# Deploy chép token duyệt sang ops-mcp (chỉ gửi tin): không phải tiến trình thứ hai đọc bot.
export STUB_SERVICES=$'ops\nops-mcp'
export STUB_HOLDER_OPS="TELEGRAM_CHANNEL_BOT_TOKEN=0123456789"
export STUB_HOLDER_OPS_MCP="TELEGRAM_CHANNEL_BOT_TOKEN=0123456789"
: >"$CALLS"
rc="$(run_check)"
report_of "$OUT" >"$TMP/report"
check "ops-mcp chỉ gửi: mã thoát 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "ops-mcp chỉ gửi: không báo hai tiến trình cùng đọc bot" \
  '! grep -q "hai tiến trình cùng đọc bot" "$TMP/report"'
check "ops-mcp chỉ gửi: ghi chú giữ token (chỉ gửi)" \
  'grep -q "ops-mcp.*giữ token (chỉ gửi)" "$TMP/report"'
check "ops-mcp chỉ gửi: kết luận vẫn ổn" 'grep -q "✅ ổn" "$TMP/report"'

export STUB_HOLDER_OPS_MCP=""
export STUB_HOLDER_OPS=""
export STUB_HOLDER_HERMES=""
export STUB_SERVICES="ops"

# getUpdates lỗi: log cảnh báo không phải bằng chứng có callback, và phải thành kết luận riêng.
probe_pending="$TMP/probe-pending.json"
write_probe "$probe_pending" "{\"approval_enabled\":true,\"token_present\":true,\"webhook\":{\"checked\":true,\"url_set\":false,\"pending_update_count\":0,\"last_error_date\":null,\"last_error_message\":null,\"error\":null},\"store\":{\"present\":true,\"path\":\"/data/ops-approvals.db\",\"error\":null,\"pending\":[{\"short_id\":\"AbCdEfGh\",\"kind\":\"package\",\"content_id\":\"vn-0202\",\"created_at\":$((NOW - 43200))}],\"decisions\":[],\"offset\":130},\"processes\":[\"python3 (pid 7)\"]}"
printf 'ops-1  | WARNING Không đọc được callback duyệt; thử lại lượt sau\n' >"$TMP/logs-failed-poll"
export STUB_PROBE_FILE="$probe_pending"
export STUB_LOGS_FILE="$TMP/logs-failed-poll"
rc="$(run_check)"
report_of "$OUT" >"$TMP/report"
check "getUpdates lỗi: không kết luận ổn" '! grep -q "✅ ổn" "$TMP/report"'
check "getUpdates lỗi: nêu Ops không đọc được tin" \
  'grep -q "Ops không đọc được tin từ Telegram (getUpdates lỗi)" "$TMP/report"'
export STUB_PROBE_FILE=""
export STUB_LOGS_FILE=""

# Log có token/chat id/user id giả: báo cáo phải làm sạch hết.
{
  printf 'ops-1  | INFO Giám đốc duyệt vn-0200 (package): 1 tài khoản\n'
  printf 'ops-1  | WARNING lỗi %s tại chat_id=%s user id %s\n' "$BOT_TOKEN" "$CHAT_ID" "$USER_ID"
  printf 'ops-1  | INFO Giám đốc duyệt vn-0200 (package): 1 tài khoản\n'
} >"$TMP/logs"
export STUB_PROBE_FILE="$probe_secret"
export STUB_LOGS_FILE="$TMP/logs"
: >"$CALLS"
rc="$(run_check)"
report_of "$OUT" >"$TMP/report"
check "làm sạch: mã thoát 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "làm sạch: không in token" '! grep -qF -- "$BOT_TOKEN" "$TMP/report"'
check "làm sạch: không in chat id" '! grep -qF -- "$CHAT_ID" "$TMP/report"'
check "làm sạch: không in user id" '! grep -qF -- "$USER_ID" "$TMP/report"'
check "làm sạch: log trùng chỉ còn một dòng" \
  '[ "$(grep -c "Giám đốc duyệt vn-0200" "$TMP/report")" = "1" ]'
check "làm sạch: last_error_message đã che" 'grep -q "lỗi \[token\]" "$TMP/report"'

export STUB_PROBE_FILE=""
export STUB_LOGS_FILE=""
export STUB_SERVICES="hermes"
rc="$(run_check)"
check "ops không chạy: mã thoát 1 (nhận $rc)" '[ "$rc" = "1" ]'
check "ops không chạy: báo rõ" 'grep -q "container ops không chạy" "$OUT"'

export STUB_SERVICES="ops"
export DEPLOY_DIR="$TMP/khong-co"
rc="$(run_check)"
check "thiếu bản deploy: mã thoát 1 (nhận $rc)" '[ "$rc" = "1" ]'
check "thiếu bản deploy: báo rõ" 'grep -q "không thấy bản deploy hiện tại" "$OUT"'
export DEPLOY_DIR="$DEPLOY"

# --- nối workflow và server-check-ssh.sh ----------------------------------------------------
check "server-check-ssh.sh ánh xạ approvals → approval_diagnostics.py" \
  'grep -q "approvals)" "$SSH_SCRIPT" && grep -q "approval_diagnostics.py" "$SSH_SCRIPT"'
check "server-check-ssh.sh chạy Python cho approvals" \
  'grep -q "REMOTE_RUNNER=\"python3\"" "$SSH_SCRIPT"'
check "workflow có lựa chọn approvals" \
  'grep -Eq "options: \[([a-z-]+, )*approvals(, [a-z-]+)*\]" "$ROOT/.github/workflows/server-check.yml"'
if bash "$SSH_SCRIPT" bogus tag 60 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
check "server-check-ssh.sh chặn kiểm tra không hỗ trợ (nhận $rc)" '[ "$rc" = "2" ]'

echo
if [ "$FAIL" -gt 0 ]; then
  echo "❌ $FAIL ca lỗi, $PASS ca đạt"
  exit 1
fi
echo "✅ $PASS ca đạt"
