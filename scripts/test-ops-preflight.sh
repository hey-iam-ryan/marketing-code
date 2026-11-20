#!/usr/bin/env bash
# Kiểm thử scripts/ops-preflight.sh bằng fixture giả, stub docker và thư mục tạm.
# Không dùng key thật, không kết nối server, không khởi động Docker.
# Dùng: bash scripts/test-ops-preflight.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/ops-preflight.sh"
FIX="$ROOT/scripts/fixtures/ops-preflight"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
OUT="$TMP/out"
PASS=0
FAIL=0

[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/ops-preflight.sh"; exit 1; }
[ -f "$FIX/settings.env.fixture" ] || { echo "FAIL: thiếu fixture settings"; exit 1; }

ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$OUT" 2>/dev/null || true; }

# run_case <tên> <mã thoát> <chuỗi cần thấy> [--also <chuỗi>] -- <lệnh...>
run_case() {
  local name="$1" want="$2" needle="$3" extra=""
  shift 3
  if [ "${1:-}" = "--also" ]; then
    extra="$2"
    shift 2
  fi
  if [ "${1:-}" = "--" ]; then
    shift
  fi
  set +e
  "$@" >"$OUT" 2>&1
  local rc=$?
  set -e
  if [ "$rc" -ne "$want" ]; then
    bad "$name (mã thoát $rc, cần $want)"
  elif ! grep -qF -- "$needle" "$OUT"; then
    bad "$name (thiếu: $needle)"
  elif [ -n "$extra" ] && ! grep -qF -- "$extra" "$OUT"; then
    bad "$name (thiếu: $extra)"
  elif grep -qE 'fixture-value|fixture-client|1000000001' "$OUT"; then
    bad "$name (in lộ giá trị biến giả)"
  else
    ok "$name"
  fi
}

# Stub docker: chỉ trả lời các lệnh đọc của preflight.
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
if [ "${1:-}" = "compose" ]; then
  shift
  if [ "${1:-}" = "-f" ]; then shift 2; fi
  case "${1:-}" in
    version) exit 0 ;;
    ps)
      case "${2:-}" in
        --status) printf '%s\n' "${STUB_RUNNING-ops}"; exit 0 ;;
        -q) printf '%s\n' "${STUB_CID-cid123}"; exit 0 ;;
      esac
      ;;
  esac
  exit 1
fi
if [ "${1:-}" = "inspect" ]; then
  printf '%s\n' "${STUB_HEALTH-healthy}"
  exit 0
fi
exit 1
STUB
chmod +x "$STUB_BIN/docker"

make_queue_db() {  # $1 = path, $2 = "1" (paused) hoặc "0"
  python3 - "$1" "$2" <<'PY'
import sqlite3
import sys

conn = sqlite3.connect(sys.argv[1])
conn.executescript(
    """
    CREATE TABLE jobs (
        content_id TEXT NOT NULL,
        account TEXT NOT NULL,
        approved_hash TEXT NOT NULL,
        state TEXT NOT NULL,
        remote_id TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at REAL NOT NULL,
        run_at REAL NOT NULL,
        last_error TEXT,
        updated_at REAL NOT NULL,
        PRIMARY KEY (content_id, account)
    ) WITHOUT ROWID;
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """
)
conn.execute("INSERT INTO meta (key, value) VALUES ('paused', ?)", (sys.argv[2],))
conn.commit()
conn.close()
PY
}

BASE=(--settings "$FIX/settings.env.fixture" --secrets "$FIX/ops.env.fixture" --no-docker)

# env_value đọc dòng cuối, nên nối thêm dòng vào bản sao fixture để ghi đè.
settings_with() {  # $1 = tên file, các tham số còn lại = dòng nối thêm
  local file="$TMP/$1"
  shift
  cp "$FIX/settings.env.fixture" "$file"
  printf '%s\n' "$@" >>"$file"
  printf '%s' "$file"
}

run_case "cấu hình hợp lệ, cờ duyệt bật" 0 "APPROVAL_ENABLED: đang bật" \
  -- env bash "$SCRIPT" "${BASE[@]}"

run_case "một topic thay chat/thread duyệt" 0 "TELEGRAM_SINGLE_TOPIC_THREAD_ID thay topic duyệt riêng" \
  -- env bash "$SCRIPT" \
     --settings "$(settings_with single-topic.env \
       'APPROVAL_TELEGRAM_CHAT_ID=' 'APPROVAL_TELEGRAM_THREAD_ID=' \
       TELEGRAM_SINGLE_TOPIC_CHAT_ID=-1000000000000 TELEGRAM_SINGLE_TOPIC_THREAD_ID=55)" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "một topic: chat id mà thiếu thread id" 1 "thiếu TELEGRAM_SINGLE_TOPIC_THREAD_ID" \
  -- env bash "$SCRIPT" \
     --settings "$(settings_with single-topic-chat-only.env \
       'APPROVAL_TELEGRAM_CHAT_ID=' 'APPROVAL_TELEGRAM_THREAD_ID=' \
       TELEGRAM_SINGLE_TOPIC_CHAT_ID=-1000000000000)" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "một topic: thread id không phải số" 1 "TELEGRAM_SINGLE_TOPIC_THREAD_ID phải là số nguyên > 1" \
  -- env bash "$SCRIPT" \
     --settings "$(settings_with single-topic-bad-thread.env \
       TELEGRAM_SINGLE_TOPIC_THREAD_ID=abc)" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "một topic: thread id 1 là General" 1 "topic con, không dùng General" \
  -- env bash "$SCRIPT" \
     --settings "$(settings_with single-topic-general.env \
       TELEGRAM_SINGLE_TOPIC_THREAD_ID=1)" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "một topic: chat id không phải số" 1 "TELEGRAM_SINGLE_TOPIC_CHAT_ID phải là ID số" \
  -- env bash "$SCRIPT" \
     --settings "$(settings_with single-topic-bad-chat.env \
       TELEGRAM_SINGLE_TOPIC_CHAT_ID=-100abc TELEGRAM_SINGLE_TOPIC_THREAD_ID=55)" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "cờ tắt thì trường chỉ cần khi bật được để trống" 0 "APPROVAL_ENABLED: đang tắt" \
  -- env bash "$SCRIPT" --settings "$FIX/settings-off.env.fixture" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "thiếu settings: báo rõ tên file" 1 "Thiếu file settings" \
  -- env bash "$SCRIPT" --settings "$TMP/khong-co.env" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "thiếu biến bắt buộc trong settings" 1 "APPROVAL_TARGET_QUEUES" \
  --also "PACKAGES_ROOT" \
  -- env bash "$SCRIPT" --settings "$FIX/settings-missing.env.fixture" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "thiếu biến bắt buộc trong secrets" 1 "TELEGRAM_OWNER_ID" \
  -- env bash "$SCRIPT" --settings "$FIX/settings.env.fixture" \
     --secrets "$FIX/ops-missing.env.fixture" --no-docker

run_case "Dispatcher bật thiếu token" 1 "PLANNER_GITHUB_TOKEN" \
  -- env bash "$SCRIPT" --settings "$FIX/settings-dispatcher.env.fixture" \
     --secrets "$FIX/ops.env.fixture" --no-docker

run_case "Dispatcher bật, repo để trống dùng mặc định" 0 "PLANNER_GITHUB_TOKEN" \
  -- env bash "$SCRIPT" --settings "$FIX/settings-dispatcher.env.fixture" \
     --secrets "$FIX/ops-dispatcher.env.fixture" --no-docker

mkdir -p "$TMP/queue"
run_case "thư mục DB ghi được" 0 "Thư mục DB ghi được" \
  -- env bash "$SCRIPT" "${BASE[@]}" --queue-db "$TMP/queue/ops.db"

run_case "thư mục DB không tồn tại" 1 "Thư mục DB không tồn tại" \
  -- env bash "$SCRIPT" "${BASE[@]}" --queue-db "khong-co-thu-muc-preflight/ops.db"

make_queue_db "$TMP/paused.db" "1"
run_case "hàng đợi đang tạm dừng bị chặn" 1 "đang tạm dừng" \
  -- env bash "$SCRIPT" "${BASE[@]}" --queue-db "$TMP/paused.db"

make_queue_db "$TMP/running.db" "0"
run_case "hàng đợi không tạm dừng" 0 "không tạm dừng" \
  -- env bash "$SCRIPT" "${BASE[@]}" --queue-db "$TMP/running.db"

run_case "Ops chạy và healthy" 0 "Container Ops đang chạy và healthy" \
  -- env OPS_PREFLIGHT_DOCKER=on PATH="$STUB_BIN:$PATH" \
     STUB_RUNNING=ops STUB_HEALTH=healthy \
     bash "$SCRIPT" --settings "$FIX/settings.env.fixture" \
     --secrets "$FIX/ops.env.fixture" \
     --compose-file "$ROOT/infra/docker-compose.yml"

run_case "Ops chạy nhưng unhealthy bị chặn" 1 "health=unhealthy" \
  -- env OPS_PREFLIGHT_DOCKER=on PATH="$STUB_BIN:$PATH" \
     STUB_RUNNING=ops STUB_HEALTH=unhealthy \
     bash "$SCRIPT" --settings "$FIX/settings.env.fixture" \
     --secrets "$FIX/ops.env.fixture" \
     --compose-file "$ROOT/infra/docker-compose.yml"

run_case "Ops chưa chạy thì bỏ qua, không tự khởi động" 0 "Container Ops chưa chạy" \
  -- env OPS_PREFLIGHT_DOCKER=on PATH="$STUB_BIN:$PATH" STUB_RUNNING= \
     bash "$SCRIPT" --settings "$FIX/settings.env.fixture" \
     --secrets "$FIX/ops.env.fixture" \
     --compose-file "$ROOT/infra/docker-compose.yml"

# --- YouTube Publisher (T053): chỉ kiểm khi có hàng đợi cho YOUTUBE_TARGET ---
# env_value đọc dòng cuối, nên nối thêm dòng vào bản sao fixture để ghi đè.
yt_settings() {  # $1 = tên file, các tham số còn lại = dòng nối thêm
  local file="$TMP/$1"
  shift
  cp "$FIX/settings.env.fixture" "$file"
  printf '%s\n' "$@" >>"$file"
  printf '%s' "$file"
}
YT_QUEUES='APPROVAL_TARGET_QUEUES=telegram-main=/data/ops.db,youtube-main=/data/ops-youtube.db'
YT_OK="$(yt_settings yt-ok.env "$YT_QUEUES" YOUTUBE_PRIVACY_STATUS=unlisted)"

run_case "YouTube đủ cấu hình" 0 "YouTube: đăng bật qua tài khoản youtube-main (unlisted)" \
  -- env bash "$SCRIPT" --settings "$YT_OK" --secrets "$FIX/ops-youtube.env.fixture" --no-docker

run_case "không có hàng đợi YouTube thì Publisher tắt, không lỗi" 0 "YouTube Publisher: tắt" \
  -- env bash "$SCRIPT" "${BASE[@]}"

run_case "YouTube thiếu refresh token" 1 "Thiếu biến YOUTUBE_REFRESH_TOKEN" \
  -- env bash "$SCRIPT" --settings "$YT_OK" --secrets "$FIX/ops.env.fixture" --no-docker

run_case "YouTube dùng chung DB với tài khoản khác" 1 "dùng chung DB" --also "telegram-main" \
  -- env bash "$SCRIPT" --settings "$(yt_settings yt-shared.env \
       'APPROVAL_TARGET_QUEUES=telegram-main=/data/ops.db,youtube-main=/data/ops.db')" \
     --secrets "$FIX/ops-youtube.env.fixture" --no-docker

run_case "YouTube public thiếu YOUTUBE_ALLOW_PUBLIC" 1 "YOUTUBE_ALLOW_PUBLIC" \
  -- env bash "$SCRIPT" --settings "$(yt_settings yt-public.env "$YT_QUEUES" \
       YOUTUBE_PRIVACY_STATUS=public)" \
     --secrets "$FIX/ops-youtube.env.fixture" --no-docker

run_case "YouTube public có YOUTUBE_ALLOW_PUBLIC=1" 0 "YouTube: đăng bật qua tài khoản youtube-main (public)" \
  -- env bash "$SCRIPT" --settings "$(yt_settings yt-public-ok.env "$YT_QUEUES" \
       YOUTUBE_PRIVACY_STATUS=public YOUTUBE_ALLOW_PUBLIC=1)" \
     --secrets "$FIX/ops-youtube.env.fixture" --no-docker

run_case "YouTube privacy sai" 1 "YOUTUBE_PRIVACY_STATUS phải là private, unlisted hoặc public" \
  -- env bash "$SCRIPT" --settings "$(yt_settings yt-privacy.env "$YT_QUEUES" \
       YOUTUBE_PRIVACY_STATUS=Unlisted)" \
     --secrets "$FIX/ops-youtube.env.fixture" --no-docker

run_case "YouTube giới hạn upload sai" 1 "YOUTUBE_MAX_UPLOAD_BYTES phải là số nguyên dương" \
  --also "YOUTUBE_UPLOAD_TIMEOUT_SECONDS phải là số dương" \
  -- env bash "$SCRIPT" --settings "$(yt_settings yt-limits.env "$YT_QUEUES" \
       YOUTUBE_MAX_UPLOAD_BYTES=0 YOUTUBE_UPLOAD_TIMEOUT_SECONDS=abc)" \
     --secrets "$FIX/ops-youtube.env.fixture" --no-docker

run_case "YouTube có hàng đợi nhưng APPROVAL_ENABLED tắt" 1 "YouTube có hàng đợi nhưng APPROVAL_ENABLED tắt" \
  -- env bash "$SCRIPT" --settings "$(yt_settings yt-noapproval.env "$YT_QUEUES" \
       APPROVAL_ENABLED=)" \
     --secrets "$FIX/ops-youtube.env.fixture" --no-docker

run_case "YOUTUBE_TARGET riêng có hàng đợi" 0 "YouTube: đăng bật qua tài khoản youtube-vn (private)" \
  -- env bash "$SCRIPT" --settings "$(yt_settings yt-target.env \
       'APPROVAL_TARGET_QUEUES=telegram-main=/data/ops.db,youtube-vn=/data/yt-vn.db' \
       YOUTUBE_TARGET=youtube-vn)" \
     --secrets "$FIX/ops-youtube.env.fixture" --no-docker

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
