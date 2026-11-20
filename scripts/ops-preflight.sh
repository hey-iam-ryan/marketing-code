#!/usr/bin/env bash
# Kiểm tra trước dry-run T019 (đường đăng Telegram Channel, YouTube khi có hàng đợi) — CHỈ ĐỌC.
#
# Không in giá trị biến, token hay nội dung DB. Chỉ in TÊN biến, trạng thái bật/tắt,
# đường dẫn DB và kết quả kiểm tra.
#
# Dùng trên server:
#   bash scripts/ops-preflight.sh
#   bash scripts/ops-preflight.sh --settings /duong/dan/settings.env \
#     --secrets /duong/dan/ops.env --deploy-dir /duong/dan/marketing-deploy
#
# Trên máy dev (không có Ops): thêm --no-docker để bỏ qua kiểm tra container.
# Mặc định KHÔNG gọi Docker trên macOS để tránh khởi động Docker Desktop; đặt
# OPS_PREFLIGHT_DOCKER=on nếu thật sự muốn kiểm tra container đang chạy sẵn.
#
# Thoát mã 0 khi mọi mục bắt buộc đạt; 1 khi có mục lỗi; 2 khi tham số sai.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
SETTINGS="$DEPLOY_DIR/shared/settings.env"
SECRETS="$DEPLOY_DIR/shared/secrets/ops.env"
COMPOSE_FILE=""
SERVICE="ops"
DOCKER_MODE="${OPS_PREFLIGHT_DOCKER:-auto}"
QUEUE_DBS=()
FAILURES=()
PASS=0
FAIL=0
SKIP=0

usage() {
  cat <<'EOF'
Dùng: scripts/ops-preflight.sh [tùy chọn]

  --settings FILE      File cấu hình không bí mật (mặc định $DEPLOY_DIR/shared/settings.env)
  --secrets FILE       File key của Ops (mặc định $DEPLOY_DIR/shared/secrets/ops.env)
  --deploy-dir DIR     Thư mục deploy (mặc định $HOME/marketing-deploy)
  --compose-file FILE  File docker-compose (mặc định $DEPLOY_DIR/current/infra/docker-compose.yml)
  --service NAME       Tên service Ops trong compose (mặc định ops)
  --queue-db PATH      Kiểm tra thêm một DB hàng đợi (lặp lại được)
  --no-docker          Không kiểm tra container Ops/docker (chỉ đọc file và DB trên host)
  -h, --help           In hướng dẫn này

Luôn chỉ đọc: không tạo DB, không ghi file, không khởi động Docker hay ứng dụng nào.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --settings)
      [ "$#" -ge 2 ] || { echo "❌ --settings cần đường dẫn" >&2; exit 2; }
      SETTINGS="$2"; shift 2 ;;
    --secrets)
      [ "$#" -ge 2 ] || { echo "❌ --secrets cần đường dẫn" >&2; exit 2; }
      SECRETS="$2"; shift 2 ;;
    --deploy-dir)
      [ "$#" -ge 2 ] || { echo "❌ --deploy-dir cần đường dẫn" >&2; exit 2; }
      DEPLOY_DIR="$2"; shift 2 ;;
    --compose-file)
      [ "$#" -ge 2 ] || { echo "❌ --compose-file cần đường dẫn" >&2; exit 2; }
      COMPOSE_FILE="$2"; shift 2 ;;
    --service)
      [ "$#" -ge 2 ] || { echo "❌ --service cần tên" >&2; exit 2; }
      SERVICE="$2"; shift 2 ;;
    --queue-db)
      [ "$#" -ge 2 ] || { echo "❌ --queue-db cần đường dẫn" >&2; exit 2; }
      QUEUE_DBS+=("$2"); shift 2 ;;
    --no-docker)
      DOCKER_MODE="off"; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "❌ Tham số lạ: $1" >&2
      usage >&2
      exit 2 ;;
  esac
done

if [ -z "$COMPOSE_FILE" ]; then
  COMPOSE_FILE="$DEPLOY_DIR/current/infra/docker-compose.yml"
fi

ok()   { PASS=$((PASS + 1)); printf '✅ %s\n' "$1"; }
bad()  { FAIL=$((FAIL + 1)); printf '❌ %s\n' "$1"; FAILURES+=("$1"); }
skip() { SKIP=$((SKIP + 1)); printf '⏭️  %s\n' "$1"; }

# Đọc giá trị một biến từ file env mà không `source` (không thực thi nội dung file).
# Không dùng giá trị để in; chỉ dùng nội bộ. Trả về 1 nếu không có dòng.
env_value() {
  local file="$1" key="$2" line value
  [ -f "$file" ] || return 1
  line="$(grep -E "^[[:space:]]*(export[[:space:]]+)?${key}=" "$file" | tail -n 1 || true)"
  [ -n "$line" ] || return 1
  value="${line#*=}"
  value="${value%$'\r'}"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  if [ "${#value}" -ge 2 ]; then
    case "$value" in
      \"*\") value="${value:1:${#value}-2}" ;;
      \'*\') value="${value:1:${#value}-2}" ;;
    esac
  fi
  printf '%s' "$value"
}

is_enabled() {
  case "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" in
    1|true|yes|on) return 0 ;;
    *) return 1 ;;
  esac
}

compose() {
  local dir file
  dir="$(dirname "$COMPOSE_FILE")"
  file="$(basename "$COMPOSE_FILE")"
  ( cd "$dir" && docker compose -f "$file" "$@" 2>/dev/null )
}

docker_ready() {
  [ "$DOCKER_MODE" = "off" ] && return 1
  # Trên macOS, gọi Docker CLI có thể mở Docker Desktop — chỉ chạy khi được bật rõ.
  if [ "$(uname -s)" = "Darwin" ] && [ "$DOCKER_MODE" != "on" ]; then
    return 1
  fi
  command -v docker >/dev/null 2>&1 || return 1
  docker compose version >/dev/null 2>&1 || return 1
  return 0
}

# Trả ok-db | ok-new | nodir | nowrite | noread | error. Chỉ dùng os.access/sqlite3 ở
# chế độ chỉ đọc, không tạo thư mục/DB.
ACCESS_PY='import os, sqlite3, sys
path = sys.argv[1]
directory = os.path.dirname(path) or "."
if not os.path.isdir(directory):
    print("nodir")
elif not os.access(directory, os.W_OK):
    print("nowrite")
elif not os.path.exists(path):
    print("ok-new")
else:
    try:
        conn = sqlite3.connect("file:" + path + "?mode=ro", uri=True)
        conn.execute("PRAGMA schema_version").fetchone()
        conn.close()
    except sqlite3.Error:
        print("noread")
    else:
        print("ok-db")'

# Trả paused | running | error; DB mở ở mode=ro.
PAUSE_PY='import sqlite3, sys
try:
    conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
    row = conn.execute("SELECT value FROM meta WHERE key = ?", ("paused",)).fetchone()
    conn.close()
except sqlite3.Error:
    print("error")
else:
    if row is not None and str(row[0]).strip() == "1":
        print("paused")
    else:
        print("running")'

require_name() {  # $1 = file, $2 = tên biến, $3 = nhãn file
  local file="$1" key="$2" label="$3"
  if [ -z "$(env_value "$file" "$key" || true)" ]; then
    bad "Thiếu biến $key trong $label"
  else
    ok "$key có trong $label"
  fi
}

check_queue_path() {  # $1 = đường dẫn DB
  local path="$1" dir result
  dir="$(dirname "$path")"
  if [ -d "$dir" ]; then
    if [ -w "$dir" ]; then
      ok "Thư mục DB ghi được: $dir"
    else
      bad "Thư mục DB không ghi được: $dir"
    fi
    result="$(printf '%s' "$ACCESS_PY" | python3 - "$path" 2>/dev/null || true)"
    case "$result" in
      ok-db) ok "DB hàng đợi đọc được (chỉ đọc): $path" ;;
      ok-new) skip "DB chưa tồn tại (Ops sẽ tạo khi approve): $path" ;;
      noread) bad "DB hàng đợi không mở được ở chế độ chỉ đọc: $path" ;;
      *) bad "Không kiểm tra được DB hàng đợi: $path" ;;
    esac
    return
  fi
  if [ "$OPS_RUNNING" -eq 1 ] && [ "$DOCKER_AVAILABLE" -eq 1 ]; then
    result="$(printf '%s' "$ACCESS_PY" | compose exec -T "$SERVICE" python3 - "$path" 2>/dev/null || true)"
    case "$result" in
      ok-db) ok "DB hàng đợi trong container đọc được (chỉ đọc): $path" ;;
      ok-new) skip "DB trong container chưa tồn tại: $path" ;;
      nodir) bad "Thư mục DB không tồn tại trong container: $dir" ;;
      nowrite) bad "Thư mục DB không ghi được trong container: $dir" ;;
      noread) bad "DB hàng đợi trong container không mở được ở chế độ chỉ đọc: $path" ;;
      *) skip "Không kiểm tra được DB trong container: $path" ;;
    esac
    return
  fi
  case "$path" in
    /*) skip "Không kiểm tra được $path: đường dẫn trong container và Ops chưa chạy" ;;
    *) bad "Thư mục DB không tồn tại: $dir" ;;
  esac
}

check_pause() {  # $1 = đường dẫn DB
  local path="$1" result
  if [ -e "$path" ]; then
    result="$(printf '%s' "$PAUSE_PY" | python3 - "$path" 2>/dev/null || true)"
    case "$result" in
      paused) bad "Hàng đợi đang tạm dừng: $path (resume trước khi chạy dry-run)" ;;
      running) ok "Hàng đợi không tạm dừng: $path" ;;
      *) bad "Không đọc được cờ pause trong DB: $path" ;;
    esac
    return
  fi
  if [ "$OPS_RUNNING" -eq 1 ] && [ "$DOCKER_AVAILABLE" -eq 1 ]; then
    result="$(printf '%s' "$PAUSE_PY" | compose exec -T "$SERVICE" python3 - "$path" 2>/dev/null || true)"
    case "$result" in
      paused) bad "Hàng đợi trong container đang tạm dừng: $path" ;;
      running) ok "Hàng đợi trong container không tạm dừng: $path" ;;
      *) skip "Chưa đọc được cờ pause trong container: $path" ;;
    esac
    return
  fi
  skip "Chưa có DB hàng đợi để đọc cờ pause: $path"
}

echo "Kiểm tra trước dry-run T019 (chỉ đọc; không in giá trị biến)"
echo "Settings: $SETTINGS"
echo "Secrets:  $SECRETS"
echo

SETTINGS_OK=0
SECRETS_OK=0
[ -f "$SETTINGS" ] && SETTINGS_OK=1 || bad "Thiếu file settings: $SETTINGS"
[ -f "$SECRETS" ] && SECRETS_OK=1 || bad "Thiếu file secrets: $SECRETS"

approval_on=0
dispatcher_on=0
if [ "$SETTINGS_OK" -eq 1 ]; then
  is_enabled "$(env_value "$SETTINGS" APPROVAL_ENABLED || true)" && approval_on=1
  is_enabled "$(env_value "$SETTINGS" DISPATCHER_ENABLED || true)" && dispatcher_on=1
fi

# --- Biến bắt buộc cho đường đăng Telegram ---
if [ "$SETTINGS_OK" -eq 1 ]; then
  require_name "$SETTINGS" APPROVAL_TARGET_QUEUES "settings.env"
  require_name "$SETTINGS" PACKAGES_ROOT "settings.env"
  # T055: kiểm GIÁ TRỊ của cặp "một topic" (runtime fail-closed nếu sai), không chỉ tên.
  single_thread="$(env_value "$SETTINGS" TELEGRAM_SINGLE_TOPIC_THREAD_ID || true)"
  single_chat="$(env_value "$SETTINGS" TELEGRAM_SINGLE_TOPIC_CHAT_ID || true)"
  if [ -n "$single_chat" ] && [ -z "$single_thread" ]; then
    bad "Có TELEGRAM_SINGLE_TOPIC_CHAT_ID nhưng thiếu TELEGRAM_SINGLE_TOPIC_THREAD_ID trong settings.env; đặt thread id hoặc xóa chat id"
  fi
  if [ -n "$single_thread" ]; then
    case "$single_thread" in
      *[!0-9]*)
        bad "TELEGRAM_SINGLE_TOPIC_THREAD_ID phải là số nguyên > 1 (topic con, không dùng General)"
        ;;
      *)
        if [ "$single_thread" -le 1 ]; then
          bad "TELEGRAM_SINGLE_TOPIC_THREAD_ID phải là số nguyên > 1 (topic con, không dùng General)"
        else
          ok "TELEGRAM_SINGLE_TOPIC_THREAD_ID có giá trị hợp lệ"
        fi
        ;;
    esac
  fi
  if [ -n "$single_chat" ]; then
    single_chat_digits="${single_chat#-}"
    case "$single_chat_digits" in
      *[!0-9]*|'')
        bad "TELEGRAM_SINGLE_TOPIC_CHAT_ID phải là ID số của group (ví dụ -1001234567890)"
        ;;
      *)
        ok "TELEGRAM_SINGLE_TOPIC_CHAT_ID có giá trị hợp lệ"
        ;;
    esac
  fi
  if [ "$approval_on" -eq 1 ]; then
    # Topic chung chỉ thay chat/thread riêng khi giá trị hợp lệ (đã kiểm ở trên).
    single_valid=0
    if [ -n "$single_thread" ]; then
      case "$single_thread" in
        *[!0-9]*) ;;
        *)
          if [ "$single_thread" -gt 1 ]; then
            single_valid=1
          fi
          ;;
      esac
    fi
    if [ -z "$single_chat" ]; then
      require_name "$SETTINGS" APPROVAL_TELEGRAM_CHAT_ID "settings.env (APPROVAL_ENABLED đang bật)"
    fi
    if [ "$single_valid" -eq 1 ]; then
      ok "TELEGRAM_SINGLE_TOPIC_THREAD_ID thay topic duyệt riêng"
    else
      require_name "$SETTINGS" APPROVAL_TELEGRAM_THREAD_ID "settings.env (APPROVAL_ENABLED đang bật)"
    fi
    require_name "$SETTINGS" TELEGRAM_CHANNEL_CHAT_ID "settings.env (APPROVAL_ENABLED đang bật)"
  fi
  # DISPATCHER_GITHUB_REPO để trống thì code dùng hey-iam-ryan/marketing-code, nên không bắt buộc.
fi
if [ "$SECRETS_OK" -eq 1 ]; then
  require_name "$SECRETS" TELEGRAM_CHANNEL_BOT_TOKEN "secrets/ops.env"
  require_name "$SECRETS" TELEGRAM_OWNER_ID "secrets/ops.env"
  if [ "$dispatcher_on" -eq 1 ]; then
    require_name "$SECRETS" PLANNER_GITHUB_TOKEN "secrets/ops.env (DISPATCHER_ENABLED đang bật)"
  fi
fi

# --- Trạng thái hai cờ (chỉ in bật/tắt, không in giá trị) ---
if [ "$approval_on" -eq 1 ]; then
  ok "APPROVAL_ENABLED: đang bật"
else
  ok "APPROVAL_ENABLED: đang tắt (mặc định)"
fi
if [ "$dispatcher_on" -eq 1 ]; then
  ok "DISPATCHER_ENABLED: đang bật"
else
  ok "DISPATCHER_ENABLED: đang tắt (mặc định)"
fi
if [ "$dispatcher_on" -eq 1 ] && [ "$approval_on" -eq 0 ]; then
  bad "DISPATCHER_ENABLED bật nhưng APPROVAL_ENABLED tắt: Dispatcher sẽ không khởi động"
fi

# --- Ánh xạ tài khoản đích -> DB hàng đợi ---
queue_paths=()
queue_accounts=()
queue_dbs=()
if [ "$SETTINGS_OK" -eq 1 ]; then
  targets_raw="$(env_value "$SETTINGS" APPROVAL_TARGET_QUEUES || true)"
  channel_target="$(env_value "$SETTINGS" TELEGRAM_CHANNEL_TARGET || true)"
  channel_target="${channel_target:-telegram-channel}"
  if [ -n "$targets_raw" ]; then
    IFS=',' read -r -a parts <<<"$targets_raw"
    target_found=0
    for part in "${parts[@]}"; do
      part="$(printf '%s' "$part" | tr -d '[:space:]')"
      [ -n "$part" ] || continue
      account="${part%%=*}"
      db_path="${part#*=}"
      queue_paths+=("$db_path")
      queue_accounts+=("$account")
      queue_dbs+=("$db_path")
      if [ "$account" = "$channel_target" ]; then
        target_found=1
      fi
    done
    if [ "$target_found" -eq 1 ]; then
      ok "TELEGRAM_CHANNEL_TARGET có hàng đợi trong APPROVAL_TARGET_QUEUES"
    else
      bad "TELEGRAM_CHANNEL_TARGET không có hàng đợi trong APPROVAL_TARGET_QUEUES"
    fi
  fi
fi
# --- YouTube Publisher (T053) ---
# Chỉ kiểm khi YOUTUBE_TARGET có hàng đợi trong APPROVAL_TARGET_QUEUES: key YouTube một mình
# có thể chỉ phục vụ Analyst (T023), nên thiếu hàng đợi nghĩa là Publisher tắt, không phải lỗi.
# Luật khớp build_youtube_channel trong services/ops/runner.py; runner tắt binding (một dòng
# log) khi sai, còn preflight báo lỗi để người vận hành thấy trước khi chạy thật.
if [ "$SETTINGS_OK" -eq 1 ]; then
  yt_target="$(env_value "$SETTINGS" YOUTUBE_TARGET || true)"
  yt_target="${yt_target:-youtube-main}"
  yt_db=""
  for i in "${!queue_accounts[@]}"; do
    if [ "${queue_accounts[$i]}" = "$yt_target" ]; then
      yt_db="${queue_dbs[$i]}"
    fi
  done
  if [ -z "$yt_db" ]; then
    ok "YouTube Publisher: tắt (YOUTUBE_TARGET không có hàng đợi trong APPROVAL_TARGET_QUEUES)"
  else
    yt_fail_before="$FAIL"
    if [ "$approval_on" -eq 0 ]; then
      bad "YouTube có hàng đợi nhưng APPROVAL_ENABLED tắt: runner sẽ không gắn YouTube"
    fi
    if [ "$SECRETS_OK" -eq 1 ]; then
      for key in YOUTUBE_CLIENT_ID YOUTUBE_CLIENT_SECRET YOUTUBE_REFRESH_TOKEN; do
        require_name "$SECRETS" "$key" "secrets/ops.env (YouTube Publisher; scope upload + readonly)"
      done
    fi
    # Mỗi DB chỉ thuộc một nền tảng: publish_due không lọc theo tài khoản.
    clashing=()
    for i in "${!queue_accounts[@]}"; do
      if [ "${queue_accounts[$i]}" != "$yt_target" ] && [ "${queue_dbs[$i]}" = "$yt_db" ]; then
        clashing+=("${queue_accounts[$i]}")
      fi
    done
    if [ "${#clashing[@]}" -gt 0 ]; then
      bad "YOUTUBE_TARGET $yt_target dùng chung DB với tài khoản: ${clashing[*]} (mỗi DB chỉ thuộc một nền tảng)"
    fi
    yt_privacy="$(env_value "$SETTINGS" YOUTUBE_PRIVACY_STATUS || true)"
    yt_privacy="${yt_privacy:-private}"
    case "$yt_privacy" in
      private|unlisted) ;;
      public)
        if ! is_enabled "$(env_value "$SETTINGS" YOUTUBE_ALLOW_PUBLIC || true)"; then
          bad "YOUTUBE_PRIVACY_STATUS=public cần YOUTUBE_ALLOW_PUBLIC=1 có chủ đích (POC T004 chưa có kết luận)"
        fi
        ;;
      *) bad "YOUTUBE_PRIVACY_STATUS phải là private, unlisted hoặc public" ;;
    esac
    yt_max="$(env_value "$SETTINGS" YOUTUBE_MAX_UPLOAD_BYTES || true)"
    # Cùng phép đọc với runner: int(...) > 0 và float(...) > 0 (preflight chặn thêm inf/nan).
    if [ -n "$yt_max" ] && ! python3 -c 'import sys; sys.exit(0 if int(sys.argv[1]) > 0 else 1)' "$yt_max" 2>/dev/null; then
      bad "YOUTUBE_MAX_UPLOAD_BYTES phải là số nguyên dương (byte)"
    fi
    yt_timeout="$(env_value "$SETTINGS" YOUTUBE_UPLOAD_TIMEOUT_SECONDS || true)"
    if [ -n "$yt_timeout" ] && ! python3 -c 'import math, sys; v = float(sys.argv[1]); sys.exit(0 if v > 0 and math.isfinite(v) else 1)' "$yt_timeout" 2>/dev/null; then
      bad "YOUTUBE_UPLOAD_TIMEOUT_SECONDS phải là số dương (giây)"
    fi
    if [ "$FAIL" -eq "$yt_fail_before" ]; then
      ok "YouTube: đăng bật qua tài khoản $yt_target ($yt_privacy)"
    fi
  fi
fi
if [ "${#QUEUE_DBS[@]}" -gt 0 ]; then
  for extra_db in "${QUEUE_DBS[@]}"; do
    queue_paths+=("$extra_db")
  done
fi

# --- Docker/Ops: chỉ kiểm tra nếu Docker sẵn sàng và container ĐANG chạy ---
DOCKER_AVAILABLE=0
OPS_RUNNING=0
if docker_ready; then
  DOCKER_AVAILABLE=1
  if [ ! -f "$COMPOSE_FILE" ]; then
    skip "Không thấy compose file $COMPOSE_FILE; bỏ qua kiểm tra container Ops"
  else
    running="$(compose ps --status running --services || true)"
    if printf '%s\n' "$running" | grep -qx "$SERVICE"; then
      OPS_RUNNING=1
      container_id="$(compose ps -q "$SERVICE" || true)"
      if [ -n "$container_id" ]; then
        health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id" 2>/dev/null || true)"
        if [ "$health" = "healthy" ]; then
          ok "Container Ops đang chạy và healthy"
        else
          bad "Container Ops đang chạy nhưng health=${health:-không đọc được} (cần healthy)"
        fi
      else
        bad "Container Ops đang chạy nhưng không lấy được container id"
      fi
    else
      skip "Container Ops chưa chạy; không tự khởi động, bỏ qua kiểm tra healthy"
    fi
  fi
else
  skip "Docker không sẵn sàng hoặc đã tắt kiểm tra; bỏ qua container Ops"
fi

# --- Thư mục DB hàng đợi ghi được + cờ pause ---
if [ "${#queue_paths[@]}" -eq 0 ]; then
  skip "Không có DB hàng đợi nào để kiểm tra (APPROVAL_TARGET_QUEUES trống?)"
else
  for db_path in "${queue_paths[@]}"; do
    if [ -z "$db_path" ]; then
      bad "APPROVAL_TARGET_QUEUES có mục thiếu đường dẫn DB"
      continue
    fi
    check_queue_path "$db_path"
    check_pause "$db_path"
  done
fi

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi, $SKIP bỏ qua"
if [ "$FAIL" -ne 0 ]; then
  echo "Việc cần xử lý trước khi chạy dry-run:"
  for item in "${FAILURES[@]}"; do
    printf ' - %s\n' "$item"
  done
  exit 1
fi
exit 0
