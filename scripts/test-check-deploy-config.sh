#!/usr/bin/env bash
# Kiểm thử scripts/check-deploy-config.sh với `gh` giả trên PATH: không gọi mạng,
# không dùng Secret/Variable thật. Fixture là danh sách TÊN (kèm cột giả để chắc
# script không in giá trị/cột phụ).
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
no_values() { ! grep -qE 'fake-value-sentinel|2026-11-15T00:00:00Z' "$TMP/out"; }

# `gh` giả: `secret list`/`variable list` đọc fixture theo FAKE_GH_DIR; `repo view` trả
# tên repo giả. Không nhận lệnh khác để phát hiện script gọi API ngoài phạm vi.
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
kind="${1:-}"
shift || true
case "$kind" in
  secret|variable) ;;
  *) echo "fake gh: lệnh lạ: $kind" >&2; exit 2 ;;
esac
repo=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -R|--repo) repo="${2:-}"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$repo" ] || { echo "fake gh: thiếu -R" >&2; exit 2; }
[ "$repo" = "${FAKE_GH_EXPECT_REPO:-owner/marketing-code}" ] || { echo "fake gh: repo lạ" >&2; exit 3; }
case "$kind" in
  secret) cat "$dir/secrets.txt" ;;
  variable) cat "$dir/variables.txt" ;;
esac
FAKE
chmod +x "$TMP/bin/gh"

make_fixtures() {  # danh sách TÊN lấy từ deploy.yml; cột 2/3 là dữ liệu giả, không phải giá trị
  : >"$TMP/gh/secrets.txt"
  : >"$TMP/gh/variables.txt"
  grep -oE '(secrets|vars)\.[A-Z][A-Z0-9_]*' "$DEPLOY_YML" | sort -u |
    while IFS=. read -r kind name; do
      case "$kind" in
        secrets) printf '%s\t2026-11-15T00:00:00Z\tfake-value-sentinel\n' "$name" >>"$TMP/gh/secrets.txt" ;;
        vars) printf '%s\t2026-11-15T00:00:00Z\tfake-value-sentinel\n' "$name" >>"$TMP/gh/variables.txt" ;;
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

run_check() {  # $1 = repo hoặc "-" (để script gọi gh repo view); $2 = deploy.yml hoặc "-"; $3 = 1 để gh lỗi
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
    bash "$CHECK" >"$TMP/out" 2>&1 || rc=$?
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
for n in DISPATCHER_ENABLED TELEGRAM_CHANNEL_CHAT_ID PLANNER_GITHUB_TOKEN OPS_DB_ENCRYPTION_KEY; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "DISPATCHER_ENABLED" "$TMP/out" \
   && grep -q "TELEGRAM_CHANNEL_CHAT_ID" "$TMP/out" \
   && grep -q "PLANNER_GITHUB_TOKEN" "$TMP/out" \
   && grep -q "OPS_DB_ENCRYPTION_KEY" "$TMP/out" \
   && grep -qi "bắt buộc" "$TMP/out" && no_values; then
  ok "thiếu tên bắt buộc: thoát 1, nêu tên"; else bad "thiếu tên bắt buộc (rc=$RC)"; fi

# 3. Chỉ thiếu tên không bắt buộc: thoát 0, ghi rõ không bắt buộc.
make_fixtures
for n in FB_PAGE_TOKEN FB_PAGE_ID ANALYST_ENABLED YOUTUBE_REFRESH_TOKEN MODEL_CHEAP; do
  drop_name "$n"
done
run_check owner/marketing-code - 0
if [ "$RC" -eq 0 ] && grep -q "FB_PAGE_TOKEN" "$TMP/out" && grep -q "MODEL_CHEAP" "$TMP/out" \
   && grep -q "không bắt buộc" "$TMP/out" && no_values; then
  ok "chỉ thiếu tên không bắt buộc: thoát 0"; else bad "chỉ thiếu tên không bắt buộc (rc=$RC)"; fi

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
make_fixtures
awk -F'\t' -v n="SSH_HOST" '$1 != n' "$TMP/gh/secrets.txt" >"$TMP/gh/secrets.new"
mv "$TMP/gh/secrets.new" "$TMP/gh/secrets.txt"
printf 'SSH_HOST\t2026-11-15T00:00:00Z\tfake-value-sentinel\n' >>"$TMP/gh/variables.txt"
run_check owner/marketing-code - 0
if [ "$RC" -eq 1 ] && grep -q "SSH_HOST" "$TMP/out" && grep -qi "sai loại" "$TMP/out"; then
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

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
