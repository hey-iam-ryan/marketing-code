#!/usr/bin/env bash
# Kiểm tra trước khi deploy: đối chiếu TÊN GitHub Secret/Variable mà deploy.yml và các
# script ghi env dùng với tên đang có trên repo. Chỉ tải TÊN bằng
# `gh secret list --json name` và `gh variable list --json name` (không tải giá trị). Ngoại lệ:
# giá trị của hai Variable không bí mật qua `gh variable get`: APPROVAL_TARGET_QUEUES (so tên tài
# khoản đích) và COMPOSE_PROFILES (kiểm còn profile video). Không bao giờ in giá trị.
#
# Dùng: scripts/check-deploy-config.sh
#   Repo: $GITHUB_REPOSITORY; nếu biến này trống thì `gh repo view`.
#   DEPLOY_YML (chỉ dùng cho test): đường dẫn deploy.yml thay thế.
#   Thoát 0 khi đủ mọi tên bắt buộc ở phase hiện tại; 1 khi thiếu tên bắt buộc, tên bắt
#   buộc nằm sai loại, hoặc deploy.yml dùng tên mà script chưa khai báo.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEPLOY_YML="${DEPLOY_YML:-$SRC/.github/workflows/deploy.yml}"
OPS_EXAMPLE="$SRC/infra/secrets/ops.env.example"
HERMES_EXAMPLE="$SRC/infra/secrets/hermes.env.example"
SETTINGS_MANAGED="$SRC/infra/settings.env.managed"

FEATURE_GROUPS=(
  "Deploy/SSH"
  "Hermes"
  "Telegram duyệt"
  "Telegram Channel"
  "Dispatcher"
  "Planner/thẻ nội dung"
  "Báo cáo"
  "Phòng ban sống"
  "Một topic"
  "Ops DB"
  "Model"
  "YouTube"
  "Analyst"
  "Kanban (Hermes)"
  "Facebook (tạm dừng)"
)

die() { echo "❌ $*"; exit 1; }

for f in "$DEPLOY_YML" "$OPS_EXAMPLE" "$HERMES_EXAMPLE" "$SETTINGS_MANAGED"; do
  [ -f "$f" ] || die "Thiếu $f"
done

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Bảng tên đã biết: khớp đúng từng tên, không dùng wildcard, để tên gõ sai như
# REPORT_MORNING_TIM bị bắt thay vì lọt vào nhóm REPORT_*.
# Cột: tên|nhóm|mức|ghi chú
#   mức 1          = bắt buộc ở phase hiện tại
#   mức recommended = khuyến nghị, không chặn deploy
#   mức schedule    = bắt buộc khi có lịch báo cáo (REPORT_MORNING_TIME hoặc REPORT_WEEKLY_*)
#   mức 0          = không bắt buộc
# deploy.yml dùng tên chưa có dòng ở đây sẽ bị báo lỗi (test có ca tên gõ sai).
cat >"$WORK/known-names.txt" <<'NAMES'
SSH_HOST|Deploy/SSH|0|chỉ khi chạy tay deploy-ssh.sh với DEPLOY_TRANSPORT=ssh; CI chạy local
SSH_USER|Deploy/SSH|0|chỉ khi chạy tay với DEPLOY_TRANSPORT=ssh
SSH_PASSWORD|Deploy/SSH|0|chỉ khi chạy tay với DEPLOY_TRANSPORT=ssh
SSH_KNOWN_HOSTS|Deploy/SSH|0|chỉ khi chạy tay với DEPLOY_TRANSPORT=ssh
SSH_PORT|Deploy/SSH|0|chỉ khi chạy tay với DEPLOY_TRANSPORT=ssh
DEPLOY_DIR|Deploy/SSH|0|mặc định $HOME/marketing-deploy của user chạy runner
DEPLOY_ENABLED|Deploy/SSH|1|
DOCKERHUB_USERNAME|Deploy/SSH|0|tùy chọn; đăng nhập Docker Hub trước khi kéo image
DOCKERHUB_TOKEN|Deploy/SSH|0|tùy chọn; token chỉ đọc, chỉ vào stdin của docker login
REGISTRY_MIRROR|Deploy/SSH|0|tùy chọn; mirror Docker Hub, ví dụ mirror.gcr.io
TS_OAUTH_CLIENT_ID|Deploy/SSH|0|đã bỏ: runner self-hosted không dùng Tailscale
TS_OAUTH_SECRET|Deploy/SSH|0|đã bỏ: runner self-hosted không dùng Tailscale
TELEGRAM_BOT_TOKEN|Hermes|1|
TELEGRAM_OWNER_ID|Hermes|1|
TELEGRAM_ALLOWED_USERS|Hermes|1|
OPENROUTER_API_KEY|Hermes|1|
HERMES_GITHUB_TOKEN|Hermes|1|
OPENCODE_GO_API_KEY|Hermes|0|chỉ khi dùng OpenCode Go
APPROVAL_ENABLED|Telegram duyệt|1|
APPROVAL_TELEGRAM_CHAT_ID|Telegram duyệt|1|
APPROVAL_TELEGRAM_THREAD_ID|Telegram duyệt|1|topic #duyệt; không bắt buộc khi đặt TELEGRAM_SINGLE_TOPIC_THREAD_ID
APPROVAL_TARGET_QUEUES|Telegram duyệt|1|
APPROVAL_APPROVER_IDS|Telegram duyệt|0|tùy chọn; TELEGRAM_OWNER_ID luôn duyệt được
APPROVAL_STATE_DB|Telegram duyệt|0|
APPROVAL_VIDEO_UPLOAD_TIMEOUT_SECONDS|Telegram duyệt|0|
APPROVAL_DELEGATION_ENABLED|Telegram duyệt|0|tùy chọn, T058
TELEGRAM_CHANNEL_BOT_TOKEN|Telegram Channel|1|
TELEGRAM_CHANNEL_CHAT_ID|Telegram Channel|1|
TELEGRAM_CHANNEL_TARGET|Telegram Channel|0|mặc định telegram-channel; APPROVAL_TARGET_QUEUES phải chứa mọi đích mặc định của brief
DISPATCHER_ENABLED|Dispatcher|1|
DISPATCHER_GITHUB_REPO|Dispatcher|0|mặc định marketing-code
DISPATCHER_INTERVAL_SECONDS|Dispatcher|0|
DISPATCHER_STATE_DB|Dispatcher|0|
DISPATCHER_REPO_ROOT|Dispatcher|0|
VIDEO_FACTORY_DIR|Dispatcher|0|
DISPATCHER_RENDER_TIMEOUT_SECONDS|Dispatcher|0|
DISPATCHER_MAX_STEP_ATTEMPTS|Dispatcher|0|
PACKAGES_ROOT|Dispatcher|0|
PACKAGE_RETENTION_DAYS|Dispatcher|0|
IMAGE_FACTORY_ENABLED|Dispatcher|0|
COMPOSE_PROFILES|Dispatcher|0|giữ đầy đủ profile đang chạy
IMAGE_MODEL_HOST_DIR|Dispatcher|0|
IMAGE_PASS_BUDGET_SECONDS|Dispatcher|0|mặc định 600 giây
KANBAN_MIRROR_ENABLED|Kanban (Hermes)|0|T067, mặc định tắt
KANBAN_MIRROR_BOARD|Kanban (Hermes)|0|mặc định phong-marketing
KANBAN_MIRROR_INTERVAL_SECONDS|Kanban (Hermes)|0|mặc định 30 giây, 10-3600
KANBAN_INTAKE_ENABLED|Kanban (Hermes)|0|phase 01, mặc định tắt
KANBAN_INTAKE_DIR|Kanban (Hermes)|0|mặc định /kanban-intake
KANBAN_INTAKE_MAX_PER_HOUR|Kanban (Hermes)|0|mặc định 10 thẻ/giờ; mỗi nhịp tối đa 3
PLANNER_REPO|Planner/thẻ nội dung|0|mặc định marketing-code
PLANNER_GITHUB_TOKEN|Planner/thẻ nội dung|1|
PLANNER_SLOTS|Planner/thẻ nội dung|0|
PLANNER_TIMEZONE|Planner/thẻ nội dung|0|
PLANNER_SLOT_BUDGET_USD|Planner/thẻ nội dung|0|
PLANNER_RSS_FEEDS|Planner/thẻ nội dung|0|
PLANNER_ALLOWED_DOMAINS|Planner/thẻ nội dung|0|
REPORT_MORNING_TIME|Báo cáo|recommended|báo cáo sáng; Giám đốc muốn ở phase này
REPORT_WEEKLY_DAY|Báo cáo|0|báo cáo tuần, tùy chọn
REPORT_WEEKLY_TIME|Báo cáo|0|báo cáo tuần, tùy chọn
REPORT_TELEGRAM_CHAT_ID|Báo cáo|schedule|chỉ bắt buộc khi có lịch báo cáo và chưa bật một topic
REPORT_TELEGRAM_THREAD_ID|Báo cáo|schedule|chỉ bắt buộc khi có lịch báo cáo và chưa bật một topic
REPORT_TIMEZONE|Báo cáo|0|
REPORT_STATE_DB|Báo cáo|0|
OPS_REPORT_QUEUES|Báo cáo|0|
DEPARTMENT_CHAT_ENABLED|Phòng ban sống|0|T054, mặc định tắt
DEPARTMENT_CHAT_TELEGRAM_CHAT_ID|Phòng ban sống|0|topic phòng ban, chỉ khi bật người kể chuyện
DEPARTMENT_CHAT_TELEGRAM_THREAD_ID|Phòng ban sống|0|topic phòng ban, chỉ khi bật người kể chuyện
DEPARTMENT_CHAT_STATE_DB|Phòng ban sống|0|SQLite riêng của người kể chuyện
DEPARTMENT_CHAT_BACKFILL_WINDOW_SECONDS|Phòng ban sống|0|bỏ qua sự kiện cũ hơn số giây này khi bật lại; mặc định 7200
DEPARTMENT_BOT_TOKEN_COPYWRITER|Phòng ban sống|0|T057, bot riêng của Copywriter, chỉ gửi tin; trống thì bot Ops nói thay
DEPARTMENT_BOT_TOKEN_BRAND_GUARD|Phòng ban sống|0|T057, bot riêng của Brand Guard, chỉ gửi tin; trống thì bot Ops nói thay
DEPARTMENT_BOT_TOKEN_VIDEO_EDITOR|Phòng ban sống|0|T057, bot riêng của Video Editor, chỉ gửi tin; trống thì bot Ops nói thay
TELEGRAM_SINGLE_TOPIC_CHAT_ID|Một topic|0|T055, chat/group của topic chung; trống thì giữ chat id từng phần
TELEGRAM_SINGLE_TOPIC_THREAD_ID|Một topic|0|T055, topic chung cho duyệt/báo cáo/nháp/phòng ban; trống = hai topic cũ
OPS_DB_ENCRYPTION_KEY|Ops DB|0|chưa dùng (chưa có code đọc)
MODEL_CHEAP|Model|0|
MODEL_WRITER_VN|Model|0|
MODEL_REVIEWER|Model|0|
MODEL_MOTION|Model|0|
TEXT_LLM_PROVIDER|Model|0|
MOTION_LLM_PROVIDER|Model|0|provider riêng của vai trò motion, mặc định openrouter
STORY_LLM_PROVIDER|Model|0|provider riêng của chấm chuyện, mặc định openrouter
STORY_MODEL|Model|0|model riêng của chấm chuyện, trống thì dùng MODEL_CHEAP
MODEL_FRAME_REVIEW|Model|0|T063, model vision của vai trò frame-review
FRAME_REVIEW_LLM_PROVIDER|Model|0|provider riêng của vai trò frame-review, mặc định opencode-go
FRAME_REVIEW_MAX_REQUESTS|Model|0|trần request mỗi video, 1-24, mặc định 18
FRAME_REVIEW_ENABLED|Dispatcher|0|T063, review frame sau QA, mặc định tắt
FRAME_REVIEW_BUDGET_SECONDS|Dispatcher|0|T063, ngân sách mỗi video, 30-600 giây, mặc định 120
VIDEO_REVIEW_STATE_DB|Dispatcher|0|T063, SQLite nhận xét frame trên volume ops-data
FRAME_REVIEW_NOTES_ENABLED|Dispatcher|0|T063 slice 2, ghép ghi chú lỗi hình lặp lại vào prompt writer/motion, mặc định tắt
MODEL_RENDER_DIRECTOR|Model|0|T070, model vision của vai trò render-director, mặc định deepseek-v4.1-flash
RENDER_DIRECTOR_LLM_PROVIDER|Model|0|provider riêng của vai trò render-director, mặc định opencode-go
RENDER_DIRECTOR_ENABLED|Dispatcher|0|T070 slice 2, Đạo diễn dựng xem frame và chỉnh beat, mặc định tắt
RENDER_DIRECTOR_BUDGET_SECONDS|Dispatcher|0|T070, ngân sách mỗi video, 30-600 giây, mặc định 180
RENDER_DIRECTOR_MAX_SCENES|Dispatcher|0|T070, trần cảnh xem mỗi video, 1-12, mặc định 8
RENDER_DIRECTOR_NOTES_ENABLED|Dispatcher|0|T070 slice 3, ghép lỗi trình tự lặp lại vào prompt motion, mặc định tắt
OPENCODE_API_KEY|Model|0|chỉ khi TEXT_LLM_PROVIDER, MOTION_LLM_PROVIDER, STORY_LLM_PROVIDER, FRAME_REVIEW_LLM_PROVIDER hoặc RENDER_DIRECTOR_LLM_PROVIDER=opencode-go
YOUTUBE_CLIENT_ID|YouTube|0|bắt buộc từ T035
YOUTUBE_CLIENT_SECRET|YouTube|0|bắt buộc từ T035
YOUTUBE_REFRESH_TOKEN|YouTube|0|bắt buộc từ T035
YOUTUBE_ANALYST_ACCESS_TOKEN|YouTube|0|T023, không bắt buộc
ANALYST_ENABLED|Analyst|0|T023, mặc định tắt
ANALYST_DB|Analyst|0|
ANALYST_QUEUES|Analyst|0|
ANALYST_PROPOSALS_DIR|Analyst|0|
ANALYST_MONETARY_REVENUE|Analyst|0|
ANALYST_COMMENT_IDEAS_ENABLED|Analyst|0|T074, ý tưởng thẻ từ bình luận, mặc định tắt
ANALYST_COMMENT_IDEAS_FILE|Analyst|0|T074, mặc định /ops-status/kanban-comment-ideas.json
ANALYST_COMMENT_IDEAS_MIN_REQUESTS|Analyst|0|T074, số bình luận tối thiểu, mặc định 2
FB_PAGE_ID|Facebook (tạm dừng)|0|tạm dừng (T015)
FB_PAGE_TOKEN|Facebook (tạm dừng)|0|tạm dừng (T015)
META_APP_ID|Facebook (tạm dừng)|0|tạm dừng (T015)
META_APP_SECRET|Facebook (tạm dừng)|0|tạm dừng (T015)
NAMES

known_lookup() {  # $1 = tên; in "nhóm|mức|ghi chú"; trả 1 nếu tên lạ
  awk -F'|' -v n="$1" '$1 == n { print $2 "|" $3 "|" $4; found = 1 } END { exit !found }' \
    "$WORK/known-names.txt"
}

REPO="${GITHUB_REPOSITORY:-}"
if [ -z "$REPO" ]; then
  command -v gh >/dev/null 2>&1 \
    || die "Không có gh; đặt GITHUB_REPOSITORY=owner/repo rồi chạy lại."
  REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null)" \
    || die "Không xác định được repo; đặt GITHUB_REPOSITORY=owner/repo rồi chạy lại."
fi
[ -n "$REPO" ] || die "Repo rỗng; đặt GITHUB_REPOSITORY=owner/repo."

command -v gh >/dev/null 2>&1 || die "Không có gh; cài GitHub CLI và đăng nhập."

list_names() {  # $1 = secret|variable; $2 = file đầu ra (chỉ tên, đã sắp xếp)
  local names
  # --json name + jq: chỉ tên vào tiến trình, giá trị không bao giờ bị tải (an toàn bash -x).
  names="$(gh "$1" list -R "$REPO" --json name -q '.[].name' 2>/dev/null)" || return 1
  printf '%s\n' "$names" | awk 'NF { print $1 }' \
    | grep -E '^[A-Za-z_][A-Za-z0-9_]*$' | sort -u >"$2" || true
}
list_names secret "$WORK/secrets.txt" \
  || die "Không đọc được danh sách Secret của $REPO (kiểm tra gh auth status)."
list_names variable "$WORK/variables.txt" \
  || die "Không đọc được danh sách Variable của $REPO (kiểm tra gh auth status)."

# Giá trị rỗng giữ cấu hình trên server; giá trị khác rỗng phải giữ profile video.
if grep -Fxq COMPOSE_PROFILES "$WORK/variables.txt"; then
  gh variable get COMPOSE_PROFILES -R "$REPO" >"$WORK/compose-profiles" 2>/dev/null \
    || die "Không đọc được Variable COMPOSE_PROFILES của $REPO."
  if ! awk 'BEGIN { FS="," } { if (length($0) > 0) { present=1; for (i=1; i<=NF; i++) { gsub(/^[[:space:]]+|[[:space:]]+$/, "", $i); if ($i == "video") video=1 } } } END { exit (present && !video) }' "$WORK/compose-profiles"; then
    die "COMPOSE_PROFILES thiếu profile video; deploy sẽ tắt container video."
  fi
fi

# T055: cặp "một topic" phải đọc GIÁ TRỊ (như runtime), không chỉ tên: Variable rỗng
# không bật chế độ một topic, và giá trị sai phải chặn deploy thay vì để Ops tắt im lặng.
single_topic_thread=""
single_topic_chat=""
for name in TELEGRAM_SINGLE_TOPIC_THREAD_ID TELEGRAM_SINGLE_TOPIC_CHAT_ID; do
  value=""
  if grep -Fxq "$name" "$WORK/variables.txt"; then
    value="$(gh variable get "$name" -R "$REPO" 2>/dev/null)" \
      || die "Không đọc được Variable $name của $REPO (kiểm tra gh auth status)."
    case "$value" in
      *$'\n'*) die "$name phải là một dòng (giá trị nhiều dòng không dùng được)." ;;
    esac
    value="$(printf '%s' "$value" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
  fi
  case "$name" in
    TELEGRAM_SINGLE_TOPIC_THREAD_ID) single_topic_thread="$value" ;;
    *) single_topic_chat="$value" ;;
  esac
done

if [ -n "$single_topic_chat" ] && [ -z "$single_topic_thread" ]; then
  die "TELEGRAM_SINGLE_TOPIC_CHAT_ID đã đặt nhưng thiếu TELEGRAM_SINGLE_TOPIC_THREAD_ID; đặt thread id hoặc xóa chat id."
fi
if [ -n "$single_topic_thread" ]; then
  case "$single_topic_thread" in
    *[!0-9]*)
      die "TELEGRAM_SINGLE_TOPIC_THREAD_ID phải là số nguyên > 1 (topic con, không dùng General)."
      ;;
  esac
  if [ "$single_topic_thread" -le 1 ]; then
    die "TELEGRAM_SINGLE_TOPIC_THREAD_ID phải là số nguyên > 1 (topic con, không dùng General)."
  fi
fi
if [ -n "$single_topic_chat" ]; then
  chat_digits="${single_topic_chat#-}"
  case "$chat_digits" in
    *[!0-9]*|'')
      die "TELEGRAM_SINGLE_TOPIC_CHAT_ID phải là ID số của group (ví dụ -1001234567890)."
      ;;
  esac
fi

# Tên thực sự được deploy.yml truyền vào: secrets.X là Secret, vars.X là Variable.
grep -oE '(secrets|vars)\.[A-Z][A-Z0-9_]*' "$DEPLOY_YML" | sort -u |
  while IFS=. read -r kind name; do
    case "$kind" in
      secrets) printf '%s\t%s\n' "$name" "Secret" ;;
      vars) printf '%s\t%s\n' "$name" "Variable" ;;
    esac
  done >"$WORK/deploy-names.txt"
[ -s "$WORK/deploy-names.txt" ] || die "Không thấy secrets./vars. nào trong $DEPLOY_YML"

drift=0
approval_targets_ok=1

# Brief không khai ``targets`` sẽ dùng DEFAULT_TARGETS; gói đó bị từ chối khi duyệt nếu
# thiếu hàng đợi. Chỉ đọc giá trị của đúng biến không bí mật APPROVAL_TARGET_QUEUES và
# chỉ so tên tài khoản; không tải hoặc in giá trị Secret.
if grep -Fxq APPROVAL_TARGET_QUEUES "$WORK/variables.txt"; then
  gh variable get APPROVAL_TARGET_QUEUES -R "$REPO" 2>/dev/null \
    | tr ',' '\n' | sed 's/=.*//' | tr -d '[:blank:]' | tr -d '\r' | awk 'NF' \
    >"$WORK/approval-queue-accounts.txt" \
    || die "Không đọc được giá trị APPROVAL_TARGET_QUEUES của $REPO (kiểm tra gh auth status)."
  awk -F'[()]' '/^DEFAULT_TARGETS = / { print $2 }' \
    "$SRC/services/ops/content/brief.py" \
    | tr ',' '\n' | tr -d ' "' | awk 'NF' >"$WORK/brief-default-targets.txt"
  [ -s "$WORK/brief-default-targets.txt" ] \
    || die "Không đọc được DEFAULT_TARGETS trong services/ops/content/brief.py."
  while IFS= read -r target; do
    if ! grep -Fxq "$target" "$WORK/approval-queue-accounts.txt"; then
      echo "❌ APPROVAL_TARGET_QUEUES thiếu đích mặc định của brief: $target; thêm tài khoản này vào Variable."
      approval_targets_ok=0
    fi
  done <"$WORK/brief-default-targets.txt"
fi

# Các key mà script ghi env đọc cũng phải được deploy.yml truyền vào, nếu không giá trị
# không bao giờ tới server.
expect_in_deploy() {  # $1 = tên, $2 = Secret|Variable|any, $3 = nguồn
  if [ "$2" = "any" ]; then
    if grep -Eq "^$1"$'\t' "$WORK/deploy-names.txt"; then return 0; fi
  else
    if grep -Fxq "$1"$'\t'"$2" "$WORK/deploy-names.txt"; then return 0; fi
  fi
  echo "❌ $3: $1 không có trong $DEPLOY_YML dạng $2; sửa deploy.yml."
  drift=1
  return 1
}

while IFS= read -r key; do
  case "$key" in GITHUB_*) name="HERMES_$key" ;; *) name="$key" ;; esac
  expect_in_deploy "$name" Secret "infra/secrets/hermes.env.example" || true
done < <(awk -F= '/^[A-Z][A-Z0-9_]*=/ { print $1 }' "$HERMES_EXAMPLE")

while IFS= read -r key; do
  expect_in_deploy "$key" any "infra/secrets/ops.env.example" || true
done < <(awk -F= '/^[A-Z][A-Z0-9_]*=/ { print $1 }' "$OPS_EXAMPLE")

while IFS= read -r key; do
  case "$key" in ''|\#*) continue ;; esac
  expect_in_deploy "$key" Variable "infra/settings.env.managed" || true
done <"$SETTINGS_MANAGED"

# Báo cáo chỉ bắt buộc chat/thread khi có lịch (morning hoặc weekly). Lịch tính theo
# TÊN; giá trị rỗng vẫn do Ops tự tắt an toàn.
report_schedule_present=0
while IFS= read -r name; do
  case "$name" in
    REPORT_MORNING_TIME|REPORT_WEEKLY_DAY|REPORT_WEEKLY_TIME) report_schedule_present=1 ;;
  esac
done <"$WORK/variables.txt"

# T055: chỉ coi là bật một topic khi thread id có GIÁ TRỊ; Variable rỗng không bật.
# Chỉ bỏ yêu cầu chat khi có giá trị chat id của topic chung.
single_topic_thread_present=0
single_topic_chat_present=0
if [ -n "$single_topic_thread" ]; then
  single_topic_thread_present=1
fi
if [ -n "$single_topic_chat" ]; then
  single_topic_chat_present=1
fi

# Bản ghi kỳ vọng: tên, loại, nhóm, mức, bắt buộc hiệu lực, ghi chú. Tên lạ là lỗi.
: >"$WORK/expected.txt"
while IFS=$'\t' read -r name kind; do
  if ! meta="$(known_lookup "$name")"; then
    echo "❌ $DEPLOY_YML dùng $name nhưng scripts/check-deploy-config.sh chưa khai báo trong bảng tên."
    drift=1
    continue
  fi
  IFS='|' read -r group level note <<<"$meta"
  eff=0
  case "$level" in
    1) eff=1 ;;
    schedule) if [ "$report_schedule_present" = "1" ]; then eff=1; fi ;;
  esac
  if [ "$single_topic_thread_present" = "1" ]; then
    case "$name" in
      APPROVAL_TELEGRAM_THREAD_ID|REPORT_TELEGRAM_THREAD_ID) eff=0 ;;
    esac
    if [ "$single_topic_chat_present" = "1" ]; then
      case "$name" in
        APPROVAL_TELEGRAM_CHAT_ID|REPORT_TELEGRAM_CHAT_ID) eff=0 ;;
      esac
    fi
  fi
  printf '%s|%s|%s|%s|%s|%s\n' "$name" "$kind" "$group" "$level" "$eff" "$note" \
    >>"$WORK/expected.txt"
done <"$WORK/deploy-names.txt"
sort -u "$WORK/expected.txt" -o "$WORK/expected.txt"

# So sánh với tên đang có. Sai loại cũng tính là thiếu: deploy.yml đọc secrets.X còn
# repo đặt X là Variable thì giá trị vẫn rỗng.
: >"$WORK/state.txt"
total=0
have=0
miss_req=0
miss_rec=0
miss_opt=0
miss_req_names=""
miss_rec_names=""
miss_opt_names=""
while IFS='|' read -r name kind group level eff note; do
  [ -n "$name" ] || continue
  total=$((total + 1))
  case "$kind" in
    Secret) present="$WORK/secrets.txt"; other="$WORK/variables.txt"; other_label="Variable" ;;
    *) present="$WORK/variables.txt"; other="$WORK/secrets.txt"; other_label="Secret" ;;
  esac
  if grep -Fxq "$name" "$present"; then
    have=$((have + 1))
    state="ok"; other_label=""
  elif grep -Fxq "$name" "$other"; then
    state="mismatch"
  else
    state="missing"; other_label=""
  fi
  printf '%s|%s|%s|%s|%s|%s|%s|%s\n' \
    "$name" "$kind" "$group" "$level" "$eff" "$note" "$state" "$other_label" >>"$WORK/state.txt"
  if [ "$state" != "ok" ]; then
    if [ "$eff" = "1" ]; then
      miss_req=$((miss_req + 1)); miss_req_names="$miss_req_names $name"
    elif [ "$level" = "recommended" ]; then
      miss_rec=$((miss_rec + 1)); miss_rec_names="$miss_rec_names $name"
    else
      miss_opt=$((miss_opt + 1)); miss_opt_names="$miss_opt_names $name"
    fi
  fi
done <"$WORK/expected.txt"

echo "Kiểm tra cấu hình deploy — không in giá trị Secret/Variable."
echo "Repo: $REPO"
echo

for g in "${FEATURE_GROUPS[@]}"; do
  # Chỉ in nhóm có ít nhất một tên. Không dùng case trong "$(...)": bash 3.2 (macOS)
  # hiểu nhầm dấu ')' của pattern case là kết thúc command substitution.
  if ! awk -F'|' -v group="$g" '$3 == group { found = 1 } END { exit !found }' \
    "$WORK/state.txt"; then
    continue
  fi
  printf '%s\n' "$g"
  while IFS='|' read -r name kind group level eff note state other; do
    [ "$group" = "$g" ] || continue
    case "$state" in
      ok)
        printf '  ✅ %s (%s)' "$name" "$kind"
        if [ "$level" = "recommended" ]; then
          printf ' — khuyến nghị'
          [ -z "$note" ] || printf ' (%s)' "$note"
        else
          [ -z "$note" ] || printf ' — %s' "$note"
        fi
        printf '\n'
        ;;
      missing)
        if [ "$eff" = "1" ]; then
          printf '  ❌ %s (%s) — THIẾU, bắt buộc' "$name" "$kind"
        elif [ "$level" = "recommended" ]; then
          printf '  ⬜ %s (%s) — khuyến nghị, không chặn deploy' "$name" "$kind"
        else
          printf '  ⬜ %s (%s) — không bắt buộc' "$name" "$kind"
        fi
        [ -z "$note" ] || printf ' (%s)' "$note"
        printf '\n'
        ;;
      mismatch)
        if [ "$eff" = "1" ]; then
          printf '  ❌ %s (%s) — THIẾU, bắt buộc: sai loại, đang là %s, phải là %s' \
            "$name" "$kind" "$other" "$kind"
        elif [ "$level" = "recommended" ]; then
          printf '  ⚠️ %s (%s) — khuyến nghị: sai loại, đang là %s, phải là %s' \
            "$name" "$kind" "$other" "$kind"
        else
          printf '  ⚠️ %s (%s) — không bắt buộc: sai loại, đang là %s, phải là %s' \
            "$name" "$kind" "$other" "$kind"
        fi
        [ -z "$note" ] || printf ' (%s)' "$note"
        printf '\n'
        ;;
    esac
  done <"$WORK/state.txt"
  printf '\n'
done

echo "Đã có: $have/$total tên."

if [ "$drift" -ne 0 ]; then
  echo "❌ Cấu hình lệch giữa deploy.yml và các script ghi env: xem lỗi phía trên."
  exit 1
fi

if [ "$approval_targets_ok" -ne 1 ]; then
  echo "❌ APPROVAL_TARGET_QUEUES thiếu đích mặc định của brief: xem lỗi phía trên."
  exit 1
fi

if [ "$miss_req" -gt 0 ]; then
  echo "❌ Thiếu ${miss_req} tên bắt buộc ở phase hiện tại:${miss_req_names}"
  echo "   Tạo ở Settings → Secrets and variables → Actions (hoặc gh secret/variable set <TÊN>),"
  echo "   rồi chạy lại script. Hướng dẫn lấy giá trị: docs/credentials.md mục «Kiểm tra trước khi deploy (T039)»."
  exit 1
fi

if [ "$miss_rec" -gt 0 ]; then
  echo "ℹ️ Khuyến nghị (không chặn deploy):${miss_rec_names}"
fi
if [ "$miss_opt" -gt 0 ]; then
  echo "ℹ️ Thiếu ${miss_opt} tên không bắt buộc ở phase hiện tại:${miss_opt_names}"
fi
echo "✅ Đủ mọi tên bắt buộc ở phase hiện tại."
