#!/usr/bin/env bash
# Kiểm thử scripts/check-deploy-config.sh với `gh` giả trên PATH: không gọi mạng,
# không dùng Secret/Variable thật. Fixture liệt kê tên và một giá trị COMPOSE_PROFILES giả;
# kiểm tra không in giá trị của các biến hay Secret.
# Dùng: bash scripts/test-check-deploy-config.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CHECK="$ROOT/scripts/check-deploy-config.sh"
DEPLOY_YML="$ROOT/.github/workflows/deploy.yml"
mkdir -p "$ROOT/.test-tmp"
TMP="$(mktemp -d "$ROOT/.test-tmp/check-deploy-config.XXXXXX")"
trap 'rm -rf "$TMP"; rmdir "$ROOT/.test-tmp" 2>/dev/null || true' EXIT
PASS=0
FAIL=0
RC=0

ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$TMP/out" 2>/dev/null || true; }
no_values() { ! grep -qE 'fake-value-sentinel|2026-11-15T00:00:00Z|/data/' "$TMP/out"; }

# `gh` giả: `secret list`/`variable list` chỉ trả tên khi được gọi đúng dạng
# `--json name -q .[].name`; giá trị của APPROVAL_TARGET_QUEUES và COMPOSE_PROFILES được trả qua
# `variable get <TÊN>` (biến không bí mật). Mọi dạng khác trả cả cột giả để test bắt được việc
# đọc giá trị (nhất là khi chạy bash -x). `repo view` trả tên repo giả. Lệnh khác: lỗi.
mkdir -p "$TMP/bin" "$TMP/gh"
cat >"$TMP/bin/gh" <<'FAKE'
#!/usr/bin/env bash
set -euo pipefail
dir="${FAKE_GH_DIR:?}"
if [ "${1:-}" = "repo" ] && [ "${2:-}" = "view" ]; then
  printf '%s\n' "${FAKE_GH_REPO:-owner/marketing-code}"
  exit 0
fi
if [ "${FAKE_GH_FAIL:-}" = "1" ]; then
  echo "fake-gh-failure-detail" >&2
  exit 1
fi
if [ "${1:-}" = "variable" ] && [ "${2:-}" = "get" ] && [ "${3:-}" = "COMPOSE_PROFILES" ]; then
  cat "$dir/compose-profiles.txt"
  exit 0
fi
kind="${1:-}"
shift || true
case "$kind" in
  secret|variable) ;;
  *) echo "fake gh: lệnh lạ: $kind" >&2; exit 2 ;;
esac
case "$kind" in
  secret) fixture="$dir/secrets.txt" ;;
  variable) fixture="$dir/variables.txt" ;;
esac
# `variable get <TÊN>`: chỉ trả giá trị của đúng một biến không bí mật đã thoả thuận.
if [ "$kind" = "variable" ] && [ "${1:-}" = "get" ]; then
  name="${2:-}"
  case "$name" in
    APPROVAL_TARGET_QUEUES|TELEGRAM_SINGLE_TOPIC_THREAD_ID|TELEGRAM_SINGLE_TOPIC_CHAT_ID) ;;
    *) echo "fake gh: chỉ được đọc biến không bí mật đã thoả thuận" >&2; exit 4 ;;
  esac
  awk -F'\t' -v n="$name" '$1 == n { print $2 }' "$fixture"
  exit 0
fi
repo=""
json=""
query=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -R|--repo) repo="${2:-}"; shift 2 ;;
    --json) json="${2:-}"; shift 2 ;;
    -q|--jq) query="${2:-}"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$repo" ] || { echo "fake gh: thiếu -R" >&2; exit 2; }
[ "$repo" = "${FAKE_GH_EXPECT_REPO:-owner/marketing-code}" ] || { echo "fake gh: repo lạ" >&2; exit 3; }
if [ "$json" = "name" ] && [ "$query" = ".[].name" ]; then
  awk -F'\t' 'NF { print $1 }' "$fixture"
else
  cat "$fixture"
fi
FAKE
chmod +x "$TMP/bin/gh"

make_fixtures() {  # danh sách TÊN lấy từ deploy.yml; cột 2/3 là dữ liệu giả, không phải bí mật
  printf '%s\n' 'video,image' >"$TMP/gh/compose-profiles.txt"
  : >"$TMP/gh/secrets.txt"
  : >"$TMP/gh/variables.txt"
  grep -oE '(secrets|vars)\.[A-Z][A-Z0-9_]*' "$DEPLOY_YML" | sort -u |
    while IFS=. read -r kind name; do
      case "$kind" in
        secrets) printf '%s\t2026-11-15T00:00:00Z\tfake-value-sentinel\n' "$name" >>"$TMP/gh/secrets.txt" ;;
        vars)
          if [ "$name" = "APPROVAL_TARGET_QUEUES" ]; then
            # Giá trị giả của biến không bí mật này phải chứa mọi đích mặc định của brief.
            printf '%s\ttelegram-channel=/data/ops.db,youtube-main=/data/youtube.db\tfake-value-sentinel\n' \
              "$name" >>"$TMP/gh/variables.txt"
          elif [ "$name" = "TELEGRAM_SINGLE_TOPIC_THREAD_ID" ] || [ "$name" = "TELEGRAM_SINGLE_TOPIC_CHAT_ID" ]; then
            # T055: có TÊN nhưng giá trị rỗng = chế độ một topic TẮT (như runtime).
            printf '%s\t\n' "$name" >>"$TMP/gh/variables.txt"
          else
            printf '%s\t2026-11-15T00:00:00Z\tfake-value-sentinel\n' "$name" >>"$TMP/gh/variables.txt"
          fi
          ;;
      esac
    done
}

drop_name() {  # bỏ một tên khỏi cả hai fixture
  local name="$1"
  awk -F'\t' -v n="$name" '$1 != n' "$TMP/gh/secrets.txt" >"$TMP/gh/secrets.new"
  mv "$TMP/gh/secrets.new" "$TMP/gh/secrets.txt"
  awk -F'\t' -v n="$name" '$1 != n' "$TMP/gh/variables.txt" >"$TMP/gh/variables.new"
  mv "$TMP/gh/variables.new" "$TMP/gh/variables.txt"
}

set_variable_value() {  # $1 = tên biến, $2 = giá trị giả không bí mật
  local name="$1" value="$2"
  awk -F'\t' -v n="$name" -v v="$value" 'BEGIN { OFS = "\t" } $1 == n { $2 = v } { print }' \
    "$TMP/gh/variables.txt" >"$TMP/gh/variables.new"
  mv "$TMP/gh/variables.new" "$TMP/gh/variables.txt"
}

run_check() {  # $1 = repo hoặc "-" (để script gọi gh repo view); $2 = deploy.yml hoặc "-"; $3 = 1 để gh lỗi; $4 = x để chạy bash -x
  : >"$TMP/out"
  : >"$TMP/rc"
  (
    export PATH="$TMP/bin:$PATH" HOME="$TMP" TMPDIR="$TMP" FAKE_GH_DIR="$TMP/gh"
    export FAKE_GH_EXPECT_REPO="owner/marketing-code"
    # CI đặt GITHUB_REPOSITORY; ca "-" phải bỏ biến này để kiểm tra nhánh `gh repo view`.
    if [ "$1" = "-" ]; then unset GITHUB_REPOSITORY; else export GITHUB_REPOSITORY="$1"; fi
    [ "$2" = "-" ] || export DEPLOY_YML="$2"
    [ "$3" = "0" ] || export FAKE_GH_FAIL=1
    rc=0
    if [ "${4:-}" = "x" ]; then
      bash -x "$CHECK" >"$TMP/out" 2>&1 || rc=$?
    else
      bash "$CHECK" >"$TMP/out" 2>&1 || rc=$?
    fi
    printf '%s\n' "$rc" >"$TMP/rc"
  )
  RC="$(cat "$TMP/rc")"
}

# 1. Đủ mọi tên: thoát 0, báo đủ, đủ nhóm, không lộ cột giá trị.
make_fixtures
total="$(grep -oE '(secrets|vars)\.[A-Z][A-Z0-9_]*' "$DEPLOY_YML" | sort -u | wc -l | tr -d ' ')"
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "Đã có: $total/$total" "$TMP/out" \
   && grep -q "Deploy/SSH" "$TMP/out" && grep -q "Hermes" "$TMP/out" \
   && grep -q "Telegram duyệt" "$TMP/out" && grep -q "Telegram Channel" "$TMP/out" \
   && grep -q "Dispatcher" "$TMP/out" && grep -q "Planner/thẻ nội dung" "$TMP/out" \
   && grep -q "Báo cáo" "$TMP/out" && grep -q "Model" "$TMP/out" \
   && grep -q "YouTube" "$TMP/out" && grep -q "Analyst" "$TMP/out" \
   && grep -q "Facebook (tạm dừng)" "$TMP/out" && no_values; then
  ok "đủ tên: thoát 0, đủ nhóm, không in giá trị"
else bad "đủ tên (rc=$RC)"; fi

# 2. Thiếu tên bắt buộc: thoát 1, nêu đúng tên, không lộ giá trị.
make_fixtures
for n in DISPATCHER_ENABLED TELEGRAM_CHANNEL_CHAT_ID PLANNER_GITHUB_TOKEN REPORT_TELEGRAM_THREAD_ID; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "DISPATCHER_ENABLED" "$TMP/out" \
   && grep -q "TELEGRAM_CHANNEL_CHAT_ID" "$TMP/out" \
   && grep -q "PLANNER_GITHUB_TOKEN" "$TMP/out" \
   && grep -q "REPORT_TELEGRAM_THREAD_ID" "$TMP/out" \
   && grep -qi "bắt buộc" "$TMP/out" && no_values; then
  ok "thiếu tên bắt buộc: thoát 1, nêu tên"; else bad "thiếu tên bắt buộc (rc=$RC)"; fi

# 3. Chỉ thiếu tên không bắt buộc: thoát 0, ghi rõ không bắt buộc.
make_fixtures
for n in FB_PAGE_TOKEN FB_PAGE_ID ANALYST_ENABLED YOUTUBE_REFRESH_TOKEN MODEL_CHEAP \
         MODEL_RENDER_DIRECTOR RENDER_DIRECTOR_ENABLED RENDER_DIRECTOR_BUDGET_SECONDS \
         RENDER_DIRECTOR_MAX_SCENES RENDER_DIRECTOR_NOTES_ENABLED; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "FB_PAGE_TOKEN" "$TMP/out" && grep -q "MODEL_CHEAP" "$TMP/out" \
   && grep -q "RENDER_DIRECTOR_MAX_SCENES" "$TMP/out" \
   && grep -q "RENDER_DIRECTOR_NOTES_ENABLED" "$TMP/out" \
   && grep -q "không bắt buộc" "$TMP/out" && no_values; then
  ok "chỉ thiếu tên không bắt buộc: thoát 0"; else bad "chỉ thiếu tên không bắt buộc (rc=$RC)"; fi

# 3b. Repo nội dung để trống dùng mặc định marketing-code: không bắt buộc.
make_fixtures
for n in DISPATCHER_GITHUB_REPO PLANNER_REPO; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "DISPATCHER_GITHUB_REPO" "$TMP/out" \
   && grep -q "PLANNER_REPO" "$TMP/out" && grep -q "mặc định marketing-code" "$TMP/out" \
   && grep -q "không bắt buộc" "$TMP/out" && no_values; then
  ok "repo nội dung để trống: không bắt buộc, hiện mặc định"; else bad "repo nội dung mặc định (rc=$RC)"; fi

# 4. deploy.yml dùng tên lạ (chưa khai báo nhóm): thoát 1.
make_fixtures
cat >"$TMP/deploy-la.yml" <<'YAML'
jobs:
  deploy:
    steps:
      - env:
          KHONG_CO_TRONG_NHOM: ${{ secrets.KHONG_CO_TRONG_NHOM }}
YAML
run_check owner/marketing-code "$TMP/deploy-la.yml" 0
if [ "$RC" -eq 1 ] && grep -q "KHONG_CO_TRONG_NHOM" "$TMP/out" \
   && grep -qi "chưa khai báo" "$TMP/out"; then
  ok "deploy.yml có tên lạ: thoát 1, nêu tên"; else bad "tên lạ trong deploy.yml (rc=$RC)"; fi

# 5. Tên bắt buộc nằm sai loại (Secret ↔ Variable): thoát 1, báo sai loại.
#    Dùng TELEGRAM_BOT_TOKEN (Secret bắt buộc, CI vẫn truyền) chứ không dùng SSH_HOST: deploy chạy
#    tại chỗ trên runner self-hosted nên deploy.yml không còn đọc SSH_*.
make_fixtures
awk -F'\t' -v n="TELEGRAM_BOT_TOKEN" '$1 != n' "$TMP/gh/secrets.txt" >"$TMP/gh/secrets.new"
mv "$TMP/gh/secrets.new" "$TMP/gh/secrets.txt"
printf 'TELEGRAM_BOT_TOKEN\t2026-11-15T00:00:00Z\tfake-value-sentinel\n' >>"$TMP/gh/variables.txt"
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "TELEGRAM_BOT_TOKEN" "$TMP/out" && grep -qi "sai loại" "$TMP/out"; then
  ok "sai loại Secret/Variable: thoát 1"; else bad "sai loại (rc=$RC)"; fi

# 6. Không có GITHUB_REPOSITORY: lấy repo bằng `gh repo view`.
make_fixtures
run_check - - 0
if [ "$RC" -eq 0 ] && grep -q "owner/marketing-code" "$TMP/out" && no_values; then
  ok "repo lấy từ gh repo view"; else bad "gh repo view (rc=$RC)"; fi

# 7. `gh` lỗi: thoát 1, không in stderr thô của gh.
make_fixtures
run_check owner/marketing-code - 1
if [ "$RC" -eq 1 ] && grep -q "Không đọc được" "$TMP/out" \
   && ! grep -q "fake-gh-failure-detail" "$TMP/out"; then
  ok "gh lỗi: thoát 1, không in lỗi thô"; else bad "gh lỗi (rc=$RC)"; fi

# 8. Chỉ thiếu REPORT_MORNING_TIME: báo cáo tắt hoặc dùng lịch tuần; không chặn deploy,
#    hiện là khuyến nghị.
make_fixtures
drop_name REPORT_MORNING_TIME
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "REPORT_MORNING_TIME" "$TMP/out" \
   && grep -q "khuyến nghị" "$TMP/out"; then
  ok "REPORT_MORNING_TIME thiếu: thoát 0, hiện khuyến nghị"; else bad "REPORT_MORNING_TIME khuyến nghị (rc=$RC)"; fi

# 9. Không đặt lịch báo cáo và thiếu chat/thread: báo cáo tắt, thoát 0.
make_fixtures
for n in REPORT_MORNING_TIME REPORT_WEEKLY_DAY REPORT_WEEKLY_TIME REPORT_TELEGRAM_CHAT_ID REPORT_TELEGRAM_THREAD_ID; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "REPORT_TELEGRAM_CHAT_ID" "$TMP/out" \
   && grep -q "REPORT_TELEGRAM_THREAD_ID" "$TMP/out" && grep -q "không bắt buộc" "$TMP/out"; then
  ok "không có lịch báo cáo: chat/thread không bắt buộc"; else bad "báo cáo tắt (rc=$RC)"; fi

# 10. Có lịch báo cáo nhưng thiếu chat/thread và chưa bật một topic: thoát 1.
make_fixtures
for n in REPORT_TELEGRAM_CHAT_ID REPORT_TELEGRAM_THREAD_ID \
         TELEGRAM_SINGLE_TOPIC_THREAD_ID TELEGRAM_SINGLE_TOPIC_CHAT_ID; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "REPORT_TELEGRAM_CHAT_ID" "$TMP/out" \
   && grep -q "REPORT_TELEGRAM_THREAD_ID" "$TMP/out"; then
  ok "có lịch báo cáo: chat/thread bắt buộc"; else bad "lịch báo cáo thiếu chat/thread (rc=$RC)"; fi

# 10b. T055: bật một topic thì chat/thread riêng của duyệt và báo cáo không bắt buộc.
make_fixtures
set_variable_value TELEGRAM_SINGLE_TOPIC_CHAT_ID -1001234567890
set_variable_value TELEGRAM_SINGLE_TOPIC_THREAD_ID 77
for n in APPROVAL_TELEGRAM_CHAT_ID APPROVAL_TELEGRAM_THREAD_ID \
         REPORT_TELEGRAM_CHAT_ID REPORT_TELEGRAM_THREAD_ID; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "APPROVAL_TELEGRAM_THREAD_ID" "$TMP/out" \
   && grep -q "REPORT_TELEGRAM_THREAD_ID" "$TMP/out" \
   && grep -q "không bắt buộc" "$TMP/out" && grep -q "Một topic" "$TMP/out"; then
  ok "một topic: chat/thread riêng không bắt buộc"; else bad "một topic thay chat/thread riêng (rc=$RC)"; fi

# 10c. T055/P3: Variable một topic có TÊN nhưng giá trị RỖNG = tắt, nên cặp cũ vẫn bắt buộc.
make_fixtures
for n in APPROVAL_TELEGRAM_CHAT_ID APPROVAL_TELEGRAM_THREAD_ID \
         REPORT_TELEGRAM_CHAT_ID REPORT_TELEGRAM_THREAD_ID; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "APPROVAL_TELEGRAM_THREAD_ID" "$TMP/out" \
   && grep -q "REPORT_TELEGRAM_THREAD_ID" "$TMP/out" \
   && grep -qi "bắt buộc" "$TMP/out"; then
  ok "một topic rỗng không nới cổng: cặp cũ vẫn bắt buộc"; else bad "một topic rỗng (rc=$RC)"; fi

# 10d. T055/P3+P4: giá trị sai phải chặn deploy với thông điệp rõ.
make_fixtures
set_variable_value TELEGRAM_SINGLE_TOPIC_THREAD_ID abc
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "TELEGRAM_SINGLE_TOPIC_THREAD_ID" "$TMP/out" \
   && grep -q "số nguyên > 1" "$TMP/out"; then
  ok "thread id không phải số: chặn deploy"; else bad "thread id không phải số (rc=$RC)"; fi

make_fixtures
set_variable_value TELEGRAM_SINGLE_TOPIC_CHAT_ID '-100abc'
set_variable_value TELEGRAM_SINGLE_TOPIC_THREAD_ID 77
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "TELEGRAM_SINGLE_TOPIC_CHAT_ID" "$TMP/out" \
   && grep -q "ID số" "$TMP/out"; then
  ok "chat id không phải số: chặn deploy"; else bad "chat id không phải số (rc=$RC)"; fi

# 10e. T055/P4: có chat id mà thiếu thread id: chặn deploy, không để Ops tắt im lặng.
make_fixtures
set_variable_value TELEGRAM_SINGLE_TOPIC_CHAT_ID -1001234567890
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "TELEGRAM_SINGLE_TOPIC_CHAT_ID" "$TMP/out" \
   && grep -q "thiếu TELEGRAM_SINGLE_TOPIC_THREAD_ID" "$TMP/out"; then
  ok "chat id thiếu thread id: chặn deploy"; else bad "chat id thiếu thread id (rc=$RC)"; fi

# 10f. T055/P5: General (thread id 1) không nhận message_thread_id nên bị từ chối.
make_fixtures
set_variable_value TELEGRAM_SINGLE_TOPIC_THREAD_ID 1
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "TELEGRAM_SINGLE_TOPIC_THREAD_ID" "$TMP/out" \
   && grep -q "General" "$TMP/out"; then
  ok "thread id 1 (General): chặn deploy"; else bad "thread id 1 (rc=$RC)"; fi

# 11. TELEGRAM_CHANNEL_TARGET không bắt buộc (mặc định telegram-channel): thoát 0.
make_fixtures
drop_name TELEGRAM_CHANNEL_TARGET
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "TELEGRAM_CHANNEL_TARGET" "$TMP/out" \
   && grep -q "telegram-channel" "$TMP/out" && grep -q "không bắt buộc" "$TMP/out"; then
  ok "TELEGRAM_CHANNEL_TARGET: không bắt buộc, hiện mặc định"; else bad "TELEGRAM_CHANNEL_TARGET (rc=$RC)"; fi

# 11b. APPROVAL_TARGET_QUEUES có đủ đích mặc định của brief (kể cả khi có khoảng trắng):
#      thoát 0, không lộ giá trị.
make_fixtures
set_variable_value APPROVAL_TARGET_QUEUES ' youtube-main=/data/youtube.db , telegram-channel=/data/ops.db '
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && no_values; then
  ok "APPROVAL_TARGET_QUEUES đủ đích mặc định của brief: thoát 0"; else bad "APPROVAL_TARGET_QUEUES đủ đích (rc=$RC)"; fi

# 11c. APPROVAL_TARGET_QUEUES thiếu một đích mặc định của brief: thoát 1, nêu tên đích,
#      chỉ đọc giá trị của biến không bí mật này và không in giá trị.
make_fixtures
set_variable_value APPROVAL_TARGET_QUEUES 'telegram-channel=/data/ops.db'
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "youtube-main" "$TMP/out" \
   && grep -qi "brief" "$TMP/out" && no_values; then
  ok "APPROVAL_TARGET_QUEUES thiếu đích brief: thoát 1, nêu tên"; else bad "APPROVAL_TARGET_QUEUES thiếu đích brief (rc=$RC)"; fi

# 12. OPS_DB_ENCRYPTION_KEY chưa dùng: không bắt buộc, thoát 0.
make_fixtures
drop_name OPS_DB_ENCRYPTION_KEY
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "OPS_DB_ENCRYPTION_KEY" "$TMP/out" \
   && grep -q "chưa dùng" "$TMP/out"; then
  ok "OPS_DB_ENCRYPTION_KEY: chưa dùng, không bắt buộc"; else bad "OPS_DB_ENCRYPTION_KEY (rc=$RC)"; fi

# 13. Tên gõ sai gần giống tên thật (REPORT_MORNING_TIM) phải bị bắt: thoát 1.
make_fixtures
cat >"$TMP/deploy-typo.yml" <<'YAML'
jobs:
  deploy:
    steps:
      - env:
          REPORT_MORNING_TIM: ${{ vars.REPORT_MORNING_TIM }}
YAML
run_check owner/marketing-code "$TMP/deploy-typo.yml" 0
if [ "$RC" -eq 1 ] && grep -q "REPORT_MORNING_TIM" "$TMP/out" \
   && grep -qi "chưa khai báo" "$TMP/out"; then
  ok "tên gõ sai trong deploy.yml: thoát 1"; else bad "tên gõ sai (rc=$RC)"; fi

# 14. Chạy bash -x không được lộ giá trị: script chỉ xin `--json name`.
make_fixtures
run_check owner/marketing-code - 0 x
if [ "$RC" -eq 0 ] && no_values; then
  ok "bash -x: không lộ giá trị"; else bad "bash -x lộ giá trị (rc=$RC)"; fi

# 15. Giá trị profile không rỗng phải chứa video như một profile riêng.
make_fixtures
printf '%s\n' 'image,video-extra' >"$TMP/gh/compose-profiles.txt"
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q 'COMPOSE_PROFILES.*video' "$TMP/out"; then
  ok "profile thiếu video: chặn deploy"
else bad "profile thiếu video (rc=$RC)"; fi
printf '%s\n' 'image,video' >"$TMP/gh/compose-profiles.txt"
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ]; then ok "profile có video"; else bad "profile có video (rc=$RC)"; fi
: >"$TMP/gh/compose-profiles.txt"
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ]; then ok "profile rỗng giữ giá trị server"; else bad "profile rỗng (rc=$RC)"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
