#!/usr/bin/env bash
# Kiểm thử scripts/write-ops-env.sh + scripts/merge-env-patch.sh (bước merge chạy trên server)
# với DEPLOY_DIR tạm và giá trị giả. Không dùng key thật, không gọi SSH.
# Dùng: bash scripts/test-write-ops-env.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WRITER="$ROOT/scripts/write-ops-env.sh"
MERGE="$ROOT/scripts/merge-env-patch.sh"
EXAMPLE="$ROOT/infra/secrets/ops.env.example"
DEPLOY_YML="$ROOT/.github/workflows/deploy.yml"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$TMP/out" 2>/dev/null || true; }
out_clean() { ! grep -q 'fake-' "$TMP/out"; }
perm() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
no_temps() { [ -z "$(find "$1" -type f -name '.*' 2>/dev/null)" ]; }

run() {  # $1 = DEPLOY_DIR trên runner; còn lại là KEY=VALUE
  local dir="$1"; shift
  : >"$TMP/out"
  env -i PATH="$PATH" HOME="$TMP" DEPLOY_DIR="$dir" "$@" bash "$WRITER" >"$TMP/out" 2>&1
}
apply() {  # $1 = file đích (server), $2 = patch; ghi tiếp vào $TMP/out
  bash "$MERGE" "$1" <"$2" >>"$TMP/out" 2>&1
}
patch_of() { printf '%s/shared/secrets/ops.env.patch' "$1"; }

# 1. Không secret nào: không tạo patch, file trên server giữ nguyên, thoát 0.
d="$TMP/c1"; mkdir -p "$TMP/s1/shared/secrets"; printf 'OLD=1\n' >"$TMP/s1/shared/secrets/ops.env"
if run "$d" && [ ! -f "$(patch_of "$d")" ] && [ "$(cat "$TMP/s1/shared/secrets/ops.env")" = "OLD=1" ] \
   && grep -q "giữ nguyên" "$TMP/out"; then
  ok "không secret: không tạo patch, giữ nguyên file server"; else bad "không secret"; fi

# 2. Một phần: merge tại chỗ, giữ nguyên key khác + chú thích, không lộ giá trị.
d="$TMP/c2"; mkdir -p "$TMP/s2/shared/secrets"; chmod 700 "$TMP/s2/shared/secrets"
printf '# chú thích\nTELEGRAM_OWNER_ID=111\nMANUAL_KEY=owner-keeps-this\n' >"$TMP/s2/shared/secrets/ops.env"
if run "$d" TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token && [ -f "$(patch_of "$d")" ] \
   && apply "$TMP/s2/shared/secrets/ops.env" "$(patch_of "$d")" \
   && [ "$(cat "$TMP/s2/shared/secrets/ops.env")" = $'# chú thích\nTELEGRAM_OWNER_ID=111\nMANUAL_KEY=owner-keeps-this\nTELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token' ] \
   && out_clean; then
  ok "một phần: merge, giữ key khác và chú thích, không lộ giá trị"; else bad "một phần"; fi

# 3. Thay tại chỗ (không nhân đôi) + thêm key mới ở cuối.
d="$TMP/c3"; mkdir -p "$TMP/s3/shared/secrets"
printf 'MODEL_CHEAP=openrouter/old:free\nKEEP=1\n' >"$TMP/s3/shared/secrets/ops.env"
if run "$d" 'MODEL_CHEAP=openrouter/new:free' MODEL_REVIEWER=fake-model-reviewer \
   && apply "$TMP/s3/shared/secrets/ops.env" "$(patch_of "$d")" \
   && [ "$(cat "$TMP/s3/shared/secrets/ops.env")" = $'MODEL_CHEAP=openrouter/new:free\nKEEP=1\nMODEL_REVIEWER=fake-model-reviewer' ]; then
  ok "thay tại chỗ + thêm cuối"; else bad "thay tại chỗ + thêm cuối"; fi

# 4. Key trùng trong file server: còn đúng một dòng.
d="$TMP/c4"; mkdir -p "$TMP/s4/shared/secrets"
printf 'MODEL_CHEAP=a\nKEEP=1\nMODEL_CHEAP=b\n' >"$TMP/s4/shared/secrets/ops.env"
if run "$d" 'MODEL_CHEAP=c' && apply "$TMP/s4/shared/secrets/ops.env" "$(patch_of "$d")" \
   && [ "$(grep -c '^MODEL_CHEAP=' "$TMP/s4/shared/secrets/ops.env")" -eq 1 ] \
   && [ "$(cat "$TMP/s4/shared/secrets/ops.env")" = $'MODEL_CHEAP=c\nKEEP=1' ]; then
  ok "key trùng: gộp còn một dòng"; else bad "key trùng"; fi

# 5. Giá trị nhiều dòng: từ chối, không tạo patch.
d="$TMP/c5"
if ! run "$d" $'MODEL_REVIEWER=a\nb' && [ ! -f "$(patch_of "$d")" ] \
   && grep -q MODEL_REVIEWER "$TMP/out" && out_clean; then
  ok "giá trị nhiều dòng: từ chối, không tạo patch"; else bad "giá trị nhiều dòng"; fi

# 6. TELEGRAM_OWNER_ID không phải chữ số: từ chối.
d="$TMP/c6"
if ! run "$d" TELEGRAM_OWNER_ID=owner TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token \
   && [ ! -f "$(patch_of "$d")" ] && grep -q TELEGRAM_OWNER_ID "$TMP/out"; then
  ok "TELEGRAM_OWNER_ID không phải số: từ chối"; else bad "TELEGRAM_OWNER_ID không phải số"; fi

# 7. Quyền: thư mục secrets mới 700, file env 600, patch trên runner 600, không còn file tạm.
d="$TMP/c7"; s="$TMP/s7/shared/secrets"
if run "$d" TELEGRAM_OWNER_ID=222 TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token \
   && apply "$s/ops.env" "$(patch_of "$d")" \
   && [ "$(perm "$s")" = "700" ] && [ "$(perm "$s/ops.env")" = "600" ] \
   && [ "$(perm "$(patch_of "$d")")" = "600" ] && no_temps "$s" && no_temps "$d/shared/secrets"; then
  ok "quyền 700/600 và không còn file tạm"; else bad "quyền/temp"; fi

# 8. ops.env mới tạo qua đúng các guard của scripts/deploy.sh (file tồn tại, 600, owner ID số,
#    trùng owner của hermes.env) — không chạy docker.
d="$TMP/c8"; s="$TMP/s8/shared/secrets"; mkdir -p "$TMP/s8/shared/secrets"
printf 'TELEGRAM_OWNER_ID=333\n' >"$TMP/s8/shared/secrets/hermes.env"
hermes_owner="$(sed -n 's/^TELEGRAM_OWNER_ID=//p' "$TMP/s8/shared/secrets/hermes.env")"
if run "$d" TELEGRAM_OWNER_ID=333 TELEGRAM_CHANNEL_BOT_TOKEN=fake-ch-token \
   && apply "$s/ops.env" "$(patch_of "$d")"; then
  ops_owner="$(sed -n 's/^TELEGRAM_OWNER_ID=//p' "$s/ops.env" | tr -d '[:space:]')"
  if [ -f "$s/ops.env" ] && [ "$(perm "$s/ops.env")" = "600" ] && grep -Eq '^TELEGRAM_OWNER_ID=.+' "$s/ops.env" \
     && [[ "$ops_owner" =~ ^[0-9]+$ ]] && [ "$ops_owner" = "$hermes_owner" ]; then
    ok "ops.env mới tạo qua guard của deploy.sh"; else bad "ops.env mới tạo qua guard của deploy.sh"; fi
else bad "ops.env mới tạo qua guard của deploy.sh (script lỗi)"; fi

# 9. Đủ mọi key trong file mẫu: patch có đủ, merge tạo file đủ, không key nào trùng.
d="$TMP/c9"; s="$TMP/s9/shared/secrets"; args=()
while IFS= read -r k; do
  case "$k" in
    TELEGRAM_OWNER_ID) args+=("$k=444") ;;
    MODEL_*) args+=("$k=fake-$k") ;;
    *) args+=("$k=fake-value-$k") ;;
  esac
done < <(awk -F= '/^[A-Z][A-Z0-9_]*=/ { print $1 }' "$EXAMPLE")
if run "$d" "${args[@]}" && apply "$s/ops.env" "$(patch_of "$d")"; then
  expected="$(awk -F= '/^[A-Z][A-Z0-9_]*=/ { print $1 }' "$EXAMPLE" | wc -l | tr -d ' ')"
  got="$(grep -cE '^[A-Z][A-Z0-9_]*=' "$s/ops.env" || true)"
  dups="$(sed -n 's/=.*//p' "$s/ops.env" | sort | uniq -d)"
  if [ "$got" = "$expected" ] && [ -z "$dups" ] && out_clean; then
    ok "đủ key: $got/$expected dòng, không trùng, không lộ giá trị"
  else bad "đủ key ($got/$expected, trùng: $dups)"; fi
else bad "đủ key: script lỗi"; fi

# 10. Patch sai (dòng không có '='): từ chối, file server không đổi, không để lại file tạm.
s="$TMP/s10/shared/secrets"; mkdir -p "$s"; printf 'KEEP=1\n' >"$s/ops.env"; cp "$s/ops.env" "$TMP/before"
printf 'KEEP=2\nDONG_KHONG_CO_DAU_BANG\n' >"$TMP/bad.patch"
if ! bash "$MERGE" "$s/ops.env" <"$TMP/bad.patch" >"$TMP/out" 2>&1 \
   && cmp -s "$s/ops.env" "$TMP/before" && no_temps "$s"; then
  ok "patch sai: từ chối, file không đổi, không rác tạm"; else bad "patch sai"; fi

# 11. Patch trùng key: từ chối (writer không bao giờ tạo ra, nhưng chặn ở biên).
printf 'KEEP=2\nKEEP=3\n' >"$TMP/dup.patch"
if ! bash "$MERGE" "$s/ops.env" <"$TMP/dup.patch" >"$TMP/out" 2>&1 \
   && cmp -s "$s/ops.env" "$TMP/before" && grep -q "trùng" "$TMP/out"; then
  ok "patch trùng key: từ chối"; else bad "patch trùng key"; fi

# 12. Mọi key trong ops.env.example phải được deploy.yml truyền vào (secrets.<KEY> hoặc vars.<KEY>).
missing=""
while IFS= read -r k; do
  if ! awk -v key="$k" '$1 == key ":" { if (index($0, "secrets." key " ") || index($0, "vars." key " ")) found = 1 } END { exit(found ? 0 : 1) }' "$DEPLOY_YML"; then
    missing="$missing $k"
  fi
done < <(awk -F= '/^[A-Z][A-Z0-9_]*=/ { print $1 }' "$EXAMPLE")
if [ -z "$missing" ]; then ok "deploy.yml truyền đủ key của ops.env.example"; else bad "deploy.yml thiếu key:$missing"; fi

# 13. Chạy đúng hàm trong deploy.sh với file giả, không chạy deploy hoặc đọc key thật.
# Ghi hàm ra file tạm rồi source: `source <(...)` không đọc được process substitution
# trên bash 3.2 của macOS (hàm không được định nghĩa), trong khi CI chạy bash mới hơn.
sed -n '/^write_ops_mcp_env() /,/^}/p' "$ROOT/scripts/deploy.sh" >"$TMP/write_ops_mcp_env.sh"
# shellcheck disable=SC1090
source "$TMP/write_ops_mcp_env.sh"
printf '%s\n' 'TELEGRAM_CHANNEL_BOT_TOKEN=fake-bot' 'OPENROUTER_API_KEY=fake-or' \
  'OPENCODE_API_KEY=fake-oc' 'MODEL_WRITER_VN=writer' 'MODEL_REVIEWER=reviewer' \
  'TEXT_LLM_PROVIDER=opencode-go' 'TEXT_LLM_MAX_REQUESTS=3' 'MODEL_CHEAP=cheap' \
  'STORY_LLM_PROVIDER=openrouter' 'STORY_MODEL=story' 'STORY_LLM_MAX_REQUESTS=2' \
  'STORY_LLM_MAX_TOKENS=16000' 'MODEL_MOTION=excluded' \
  'YOUTUBE_CLIENT_ID=excluded' 'YOUTUBE_REFRESH_TOKEN=excluded' \
  'PLANNER_GITHUB_TOKEN=fake-private' 'TELEGRAM_OWNER_ID=123' >"$TMP/source-fixture"
printf '%s\n' 'TELEGRAM_CHANNEL_BOT_TOKEN=fake-bot' 'OPENROUTER_API_KEY=fake-or' \
  'OPENCODE_API_KEY=fake-oc' 'MODEL_WRITER_VN=writer' 'MODEL_REVIEWER=reviewer' \
  'TEXT_LLM_PROVIDER=opencode-go' 'TEXT_LLM_MAX_REQUESTS=3' 'MODEL_CHEAP=cheap' \
  'STORY_LLM_PROVIDER=openrouter' 'STORY_MODEL=story' 'STORY_LLM_MAX_REQUESTS=2' \
  'STORY_LLM_MAX_TOKENS=16000' >"$TMP/expected-fixture"
if write_ops_mcp_env "$TMP/source-fixture" "$TMP/output-fixture" >"$TMP/out" 2>&1 \
   && cmp -s "$TMP/expected-fixture" "$TMP/output-fixture" \
   && [ "$(perm "$TMP/output-fixture")" = 600 ] && [ ! -s "$TMP/out" ]; then
  ok "ops-mcp: chỉ sao chép allowlist, quyền 600, không log giá trị"
else bad "ops-mcp allowlist/quyền/log"; fi
if write_ops_mcp_env "$TMP/missing-fixture" "$TMP/output-fixture" >"$TMP/out" 2>&1 \
   && [ ! -s "$TMP/output-fixture" ] && [ "$(perm "$TMP/output-fixture")" = 600 ] \
   && [ ! -s "$TMP/out" ] && [ -z "$(find "$TMP" -name 'output-fixture.tmp.*')" ]; then
  ok "ops-mcp: nguồn thiếu tạo file rỗng, không giữ key cũ"
else bad "ops-mcp nguồn thiếu"; fi

# 14. Biến của Đạo diễn dựng (T070 slice 2+3) đi qua writer như mọi key khác, không lộ giá trị.
d="$TMP/c14"; s="$TMP/s14/shared/secrets"; mkdir -p "$s"
if run "$d" RENDER_DIRECTOR_ENABLED=1 RENDER_DIRECTOR_BUDGET_SECONDS=180 \
     RENDER_DIRECTOR_MAX_SCENES=8 RENDER_DIRECTOR_NOTES_ENABLED=1 \
     MODEL_RENDER_DIRECTOR=fake-model \
     RENDER_DIRECTOR_LLM_PROVIDER=opencode-go \
   && apply "$s/ops.env" "$(patch_of "$d")" \
   && [ "$(grep -c '^RENDER_DIRECTOR_' "$s/ops.env")" -eq 5 ] \
   && grep -q '^MODEL_RENDER_DIRECTOR=fake-model$' "$s/ops.env" \
   && out_clean; then
  ok "biến Đạo diễn dựng: writer chép đúng key"
else bad "biến Đạo diễn dựng"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
