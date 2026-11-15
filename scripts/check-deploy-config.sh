#!/usr/bin/env bash
# Kiểm tra trước khi deploy: đối chiếu TÊN GitHub Secret/Variable mà deploy.yml và các
# script ghi env dùng với tên đang có trên repo. Chỉ trích cột TÊN từ `gh secret list` và
# `gh variable list`; không gọi API riêng để lấy giá trị và không bao giờ in giá trị.
#
# Dùng: scripts/check-deploy-config.sh
#   Repo: $GITHUB_REPOSITORY, nếu trống thì `gh repo view`.
#   DEPLOY_YML (chỉ dùng cho test): đường dẫn deploy.yml thay thế.
#   Thoát 0 khi đủ mọi tên bắt buộc ở phase hiện tại; 1 khi thiếu tên bắt buộc, tên bắt
#   buộc nằm sai loại, hoặc deploy.yml dùng tên mà script chưa khai báo nhóm.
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
  "Ops DB"
  "Model"
  "YouTube"
  "Analyst"
  "Facebook (tạm dừng)"
)

die() { echo "❌ $*"; exit 1; }

for f in "$DEPLOY_YML" "$OPS_EXAMPLE" "$HERMES_EXAMPLE" "$SETTINGS_MANAGED"; do
  [ -f "$f" ] || die "Thiếu $f"
done

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Nhóm hiển thị của từng tên. Tên không khớp nhóm nào là lỗi cấu hình: thêm vào đây và
# vào required_of() (nếu bắt buộc), kèm test. Cách này để deploy.yml thêm tên mới thì
# script báo lỗi thay vì bỏ sót.
group_of() {
  case "$1" in
    SSH_*|DEPLOY_*|TS_OAUTH_*) printf '%s' "Deploy/SSH" ;;
    APPROVAL_*) printf '%s' "Telegram duyệt" ;;
    TELEGRAM_CHANNEL_*) printf '%s' "Telegram Channel" ;;
    DISPATCHER_*|VIDEO_FACTORY_DIR|PACKAGES_*|PACKAGE_*) printf '%s' "Dispatcher" ;;
    PLANNER_*) printf '%s' "Planner/thẻ nội dung" ;;
    REPORT_*|OPS_REPORT_QUEUES) printf '%s' "Báo cáo" ;;
    OPS_DB_ENCRYPTION_KEY) printf '%s' "Ops DB" ;;
    MODEL_*|TEXT_LLM_*|OPENCODE_API_KEY) printf '%s' "Model" ;;
    YOUTUBE_*) printf '%s' "YouTube" ;;
    ANALYST_*) printf '%s' "Analyst" ;;
    META_*|FB_*) printf '%s' "Facebook (tạm dừng)" ;;
    TELEGRAM_BOT_TOKEN|TELEGRAM_OWNER_ID|TELEGRAM_ALLOWED_USERS|OPENROUTER_API_KEY|HERMES_GITHUB_TOKEN|OPENCODE_GO_API_KEY)
      printf '%s' "Hermes" ;;
    *) return 1 ;;
  esac
}

# Tên bắt buộc ở phase hiện tại (Phase 3: Deploy/SSH + Hermes + duyệt + Telegram Channel
# + Dispatcher + Planner + báo cáo + khóa DB Ops). YouTube bắt buộc từ T035, Facebook
# (T015) tạm dừng, Analyst/Model không chặn deploy.
required_of() {
  case "$1" in
    SSH_HOST|SSH_USER|SSH_PASSWORD|SSH_KNOWN_HOSTS|DEPLOY_ENABLED) return 0 ;;
    TELEGRAM_BOT_TOKEN|TELEGRAM_OWNER_ID|TELEGRAM_ALLOWED_USERS|OPENROUTER_API_KEY|HERMES_GITHUB_TOKEN)
      return 0 ;;
    APPROVAL_ENABLED|APPROVAL_TELEGRAM_CHAT_ID|APPROVAL_TELEGRAM_THREAD_ID|APPROVAL_TARGET_QUEUES)
      return 0 ;;
    TELEGRAM_CHANNEL_BOT_TOKEN|TELEGRAM_CHANNEL_CHAT_ID|TELEGRAM_CHANNEL_TARGET) return 0 ;;
    DISPATCHER_ENABLED|DISPATCHER_GITHUB_REPO) return 0 ;;
    PLANNER_REPO|PLANNER_GITHUB_TOKEN) return 0 ;;
    REPORT_MORNING_TIME|REPORT_TELEGRAM_CHAT_ID|REPORT_TELEGRAM_THREAD_ID) return 0 ;;
    OPS_DB_ENCRYPTION_KEY) return 0 ;;
    *) return 1 ;;
  esac
}

note_of() {
  case "$1" in
    YOUTUBE_*) printf '%s' "bắt buộc từ T035" ;;
    META_*|FB_*) printf '%s' "tạm dừng (T015)" ;;
    ANALYST_*) printf '%s' "T023, mặc định tắt" ;;
    *) printf '%s' "" ;;
  esac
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
  local raw
  raw="$(gh "$1" list -R "$REPO" 2>/dev/null)" || return 1
  printf '%s\n' "$raw" | awk 'NF { print $1 }' \
    | grep -E '^[A-Za-z_][A-Za-z0-9_]*$' | sort -u >"$2" || true
}
list_names secret "$WORK/secrets.txt" \
  || die "Không đọc được danh sách Secret của $REPO (kiểm tra gh auth status)."
list_names variable "$WORK/variables.txt" \
  || die "Không đọc được danh sách Variable của $REPO (kiểm tra gh auth status)."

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

# Bản ghi kỳ vọng: tên, loại, nhóm, bắt buộc, ghi chú. Tên lạ trong deploy.yml là lỗi.
: >"$WORK/expected.txt"
while IFS=$'\t' read -r name kind; do
  if ! group="$(group_of "$name")"; then
    echo "❌ $DEPLOY_YML dùng $name nhưng scripts/check-deploy-config.sh chưa khai báo nhóm/bắt buộc."
    drift=1
    continue
  fi
  req=0
  if required_of "$name"; then req=1; fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$kind" "$group" "$req" "$(note_of "$name")" \
    >>"$WORK/expected.txt"
done <"$WORK/deploy-names.txt"
sort -u "$WORK/expected.txt" -o "$WORK/expected.txt"

# So sánh với tên đang có. Sai loại cũng tính là thiếu: deploy.yml đọc secrets.X còn
# repo đặt X là Variable thì giá trị vẫn rỗng.
: >"$WORK/state.txt"
total=0
have=0
miss_req=0
miss_opt=0
miss_req_names=""
miss_opt_names=""
while IFS=$'\t' read -r name kind group req note; do
  [ -n "$name" ] || continue
  total=$((total + 1))
  case "$kind" in
    Secret) present="$WORK/secrets.txt"; other="$WORK/variables.txt"; other_label="Variable" ;;
    *) present="$WORK/variables.txt"; other="$WORK/secrets.txt"; other_label="Secret" ;;
  esac
  if grep -Fxq "$name" "$present"; then
    have=$((have + 1))
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$kind" "$group" "$req" "ok" "" >>"$WORK/state.txt"
  elif grep -Fxq "$name" "$other"; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$kind" "$group" "$req" "mismatch" "$other_label" \
      >>"$WORK/state.txt"
    if [ "$req" = "1" ]; then
      miss_req=$((miss_req + 1)); miss_req_names="$miss_req_names $name"
    else
      miss_opt=$((miss_opt + 1)); miss_opt_names="$miss_opt_names $name"
    fi
  else
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$kind" "$group" "$req" "missing" "" >>"$WORK/state.txt"
    if [ "$req" = "1" ]; then
      miss_req=$((miss_req + 1)); miss_req_names="$miss_req_names $name"
    else
      miss_opt=$((miss_opt + 1)); miss_opt_names="$miss_opt_names $name"
    fi
  fi
done <"$WORK/expected.txt"

echo "Kiểm tra cấu hình deploy — chỉ đọc TÊN Secret/Variable, không gọi API riêng để lấy giá trị."
echo "Repo: $REPO"
echo

for g in "${FEATURE_GROUPS[@]}"; do
  # Chỉ in nhóm có ít nhất một tên. Không dùng case trong "$(...)": bash 3.2 (macOS)
  # hiểu nhầm dấu ')' của pattern case là kết thúc command substitution.
  if ! awk -F'\t' -v group="$g" '$3 == group { found = 1 } END { exit !found }' \
    "$WORK/state.txt"; then
    continue
  fi
  printf '%s\n' "$g"
  while IFS=$'\t' read -r name kind group req state other; do
    [ "$group" = "$g" ] || continue
    note="$(note_of "$name")"
    case "$state" in
      ok) printf '  ✅ %s (%s)\n' "$name" "$kind" ;;
      missing)
        if [ "$req" = "1" ]; then
          printf '  ❌ %s (%s) — THIẾU, bắt buộc\n' "$name" "$kind"
        else
          printf '  ⬜ %s (%s) — không bắt buộc' "$name" "$kind"
          [ -z "$note" ] || printf ' (%s)' "$note"
          printf '\n'
        fi
        ;;
      mismatch)
        if [ "$req" = "1" ]; then
          printf '  ❌ %s (%s) — THIẾU, bắt buộc: sai loại, đang là %s, phải là %s\n' \
            "$name" "$kind" "$other" "$kind"
        else
          printf '  ⚠️ %s (%s) — không bắt buộc: sai loại, đang là %s, phải là %s' \
            "$name" "$kind" "$other" "$kind"
          [ -z "$note" ] || printf ' (%s)' "$note"
          printf '\n'
        fi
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

if [ "$miss_req" -gt 0 ]; then
  echo "❌ Thiếu ${miss_req} tên bắt buộc ở phase hiện tại:${miss_req_names}"
  echo "   Tạo ở Settings → Secrets and variables → Actions (hoặc gh secret/variable set <TÊN>),"
  echo "   rồi chạy lại script. Hướng dẫn lấy giá trị: docs/credentials.md mục «Kiểm tra trước khi deploy (T039)»."
  exit 1
fi

if [ "$miss_opt" -gt 0 ]; then
  echo "ℹ️ Thiếu ${miss_opt} tên không bắt buộc ở phase hiện tại:${miss_opt_names}"
fi
echo "✅ Đủ mọi tên bắt buộc ở phase hiện tại."
