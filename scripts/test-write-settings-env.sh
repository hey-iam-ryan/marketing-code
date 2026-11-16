#!/usr/bin/env bash
# Kiểm thử scripts/write-settings-env.sh + scripts/merge-env-patch.sh (bước merge chạy trên server)
# với DEPLOY_DIR tạm và giá trị giả. Không dùng key thật, không gọi SSH.
# Dùng: bash scripts/test-write-settings-env.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WRITER="$ROOT/scripts/write-settings-env.sh"
MERGE="$ROOT/scripts/merge-env-patch.sh"
LIST="$ROOT/infra/settings.env.managed"
EXAMPLE="$ROOT/infra/settings.env.example"
DEPLOY_YML="$ROOT/.github/workflows/deploy.yml"
COMPOSE="$ROOT/infra/docker-compose.yml"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$TMP/out" 2>/dev/null || true; }
out_clean() { ! grep -q 'fake-' "$TMP/out"; }
perm() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
no_temps() { [ -z "$(find "$1" -type f -name '.*' 2>/dev/null)" ]; }
count_backups() {  # $1 = thư mục shared
  local n=0 f
  for f in "$1"/settings.env.bak-*; do
    if [ -e "$f" ]; then n=$((n + 1)); fi
  done
  printf '%s' "$n"
}

run() {  # $1 = DEPLOY_DIR; $2 = file allowlist; còn lại là KEY=VALUE
  local dir="$1" list="$2"; shift 2
  : >"$TMP/out"
  env -i PATH="$PATH" HOME="$TMP" DEPLOY_DIR="$dir" "$@" bash "$WRITER" "$list" >"$TMP/out" 2>&1
}
apply() {  # $1 = file đích (server), $2 = patch, còn lại là cờ của merge helper
  local target="$1" patch="$2"; shift 2
  bash "$MERGE" "$target" "$@" <"$patch" >>"$TMP/out" 2>&1
}
patch_of() { printf '%s/shared/settings.env.patch' "$1"; }

# 1. Không variable nào: không tạo patch, settings.env trên server giữ nguyên.
d="$TMP/c1"; mkdir -p "$TMP/s1/shared"; printf 'OLD=1\n' >"$TMP/s1/shared/settings.env"
if run "$d" "$LIST" && [ ! -f "$(patch_of "$d")" ] \
   && [ "$(cat "$TMP/s1/shared/settings.env")" = "OLD=1" ] && grep -q "giữ nguyên" "$TMP/out"; then
  ok "không variable: không tạo patch, giữ nguyên file server"; else bad "không variable"; fi

# 2. Một phần: merge, giữ HERMES_*/SECRETS_MODE/chú thích/key tự thêm của người vận hành.
d="$TMP/c2"; s="$TMP/s2/shared"; mkdir -p "$s"
printf 'SECRETS_MODE=file\nHERMES_INFERENCE_MODEL=anthropic/x\n# ghi chú\nMANUAL_KEY=owner-keeps-this\nAPPROVAL_ENABLED=\n' >"$s/settings.env"
if run "$d" "$LIST" APPROVAL_ENABLED=1 TELEGRAM_CHANNEL_CHAT_ID=fake-chat-id \
       'APPROVAL_TARGET_QUEUES=telegram-main=/data/ops.db' \
   && apply "$s/settings.env" "$(patch_of "$d")" --backup --no-secrets \
   && [ "$(cat "$s/settings.env")" = $'SECRETS_MODE=file\nHERMES_INFERENCE_MODEL=anthropic/x\n# ghi chú\nMANUAL_KEY=owner-keeps-this\nAPPROVAL_ENABLED=1\nTELEGRAM_CHANNEL_CHAT_ID=fake-chat-id\nAPPROVAL_TARGET_QUEUES=telegram-main=/data/ops.db' ] \
   && out_clean; then
  ok "một phần: merge, giữ HERMES_*/SECRETS_MODE/key tự thêm, giá trị có '=', không lộ giá trị"; else bad "một phần"; fi

# 3. Thay tại chỗ + thêm key mới ở cuối, đúng thứ tự dòng cũ.
d="$TMP/c3"; s="$TMP/s3/shared"; mkdir -p "$s"
printf 'HERMES_IMAGE=placeholder\nPACKAGES_ROOT=/old\n' >"$s/settings.env"
if run "$d" "$LIST" PACKAGES_ROOT=/packages PACKAGE_RETENTION_DAYS=14 \
   && apply "$s/settings.env" "$(patch_of "$d")" --backup --no-secrets \
   && [ "$(cat "$s/settings.env")" = $'HERMES_IMAGE=placeholder\nPACKAGES_ROOT=/packages\nPACKAGE_RETENTION_DAYS=14' ]; then
  ok "thay tại chỗ + thêm cuối"; else bad "thay tại chỗ + thêm cuối"; fi

# 4. Backup: đúng tên settings.env.bak-YYYYMMDD-HHMMSS, nội dung là bản trước khi sửa.
d="$TMP/c4"; s="$TMP/s4/shared"; mkdir -p "$s"
printf 'APPROVAL_ENABLED=\nKEEP=1\n' >"$s/settings.env"
if run "$d" "$LIST" APPROVAL_ENABLED=1 && apply "$s/settings.env" "$(patch_of "$d")" --backup --no-secrets; then
  bak="$(find "$s" -maxdepth 1 -type f -name 'settings.env.bak-*' | head -n 1)"
  if [ -n "$bak" ] && [[ "$(basename "$bak")" =~ ^settings\.env\.bak-[0-9]{8}-[0-9]{6}$ ]] \
     && [ "$(cat "$bak")" = $'APPROVAL_ENABLED=\nKEEP=1' ] \
     && [ "$(cat "$s/settings.env")" = $'APPROVAL_ENABLED=1\nKEEP=1' ]; then
    ok "backup trước khi sửa: $(basename "$bak")"; else bad "backup"; fi
else bad "backup: script lỗi"; fi

# 5. Backup không tạo thêm khi giá trị CI quản lý không đổi (không ghi lại file).
before="$(count_backups "$s")"
if run "$d" "$LIST" APPROVAL_ENABLED=1 && apply "$s/settings.env" "$(patch_of "$d")" --backup --no-secrets; then
  after="$(count_backups "$s")"
  if [ "$before" = "$after" ] && grep -q "không đổi" "$TMP/out"; then
    ok "không đổi: không ghi file, không tạo backup thừa"; else bad "không đổi"; fi
else bad "không đổi: script lỗi"; fi

# 6. Key trùng trong file server: còn đúng một dòng.
d="$TMP/c6"; s="$TMP/s6/shared"; mkdir -p "$s"
printf 'PACKAGES_ROOT=/a\nKEEP=1\nPACKAGES_ROOT=/b\n' >"$s/settings.env"
if run "$d" "$LIST" PACKAGES_ROOT=/packages && apply "$s/settings.env" "$(patch_of "$d")" --no-secrets \
   && [ "$(cat "$s/settings.env")" = $'PACKAGES_ROOT=/packages\nKEEP=1' ] \
   && [ "$(grep -c '^PACKAGES_ROOT=' "$s/settings.env")" -eq 1 ]; then
  ok "key trùng: gộp còn một dòng"; else bad "key trùng"; fi

# 7. Giá trị nhiều dòng: từ chối, không tạo patch.
d="$TMP/c7"
if ! run "$d" "$LIST" $'REPORT_TIMEZONE=Asia/Saigon\nEurope/Berlin' && [ ! -f "$(patch_of "$d")" ] \
   && grep -q REPORT_TIMEZONE "$TMP/out" && out_clean; then
  ok "giá trị nhiều dòng: từ chối, không tạo patch"; else bad "giá trị nhiều dòng"; fi

# 8. Allowlist chứa tên giống bí mật: từ chối, chỉ in tên key.
printf 'PACKAGES_ROOT\nFAKE_TOKEN\n' >"$TMP/list-secret"
d="$TMP/c8"
if ! run "$d" "$TMP/list-secret" FAKE_TOKEN=x && [ ! -f "$(patch_of "$d")" ] \
   && grep -q FAKE_TOKEN "$TMP/out" && ! grep -q '=x' "$TMP/out"; then
  ok "allowlist có tên giống bí mật: từ chối"; else bad "allowlist có tên giống bí mật"; fi

# 9. Merge từ chối patch chứa bí mật (chặn ở biên, kể cả khi writer bị sửa sai).
s="$TMP/s9/shared"; mkdir -p "$s"; printf 'KEEP=1\n' >"$s/settings.env"; cp "$s/settings.env" "$TMP/before9"
printf 'FAKE_TOKEN=x\n' >"$TMP/secret.patch"
if ! apply "$s/settings.env" "$TMP/secret.patch" --no-secrets && cmp -s "$s/settings.env" "$TMP/before9" \
   && grep -q FAKE_TOKEN "$TMP/out"; then
  ok "merge --no-secrets: từ chối patch bí mật, file không đổi"; else bad "merge --no-secrets"; fi

# 10. Allowlist chứa HERMES_* hoặc SECRETS_MODE: từ chối.
printf 'HERMES_IMAGE\n' >"$TMP/list-hermes"; printf 'SECRETS_MODE\n' >"$TMP/list-mode"
if ! run "$TMP/c10" "$TMP/list-hermes" HERMES_IMAGE=x && ! run "$TMP/c10" "$TMP/list-mode" SECRETS_MODE=file; then
  ok "allowlist có HERMES_*/SECRETS_MODE: từ chối"; else bad "allowlist có HERMES_*/SECRETS_MODE"; fi

# 11. Allowlist có key không tồn tại trong settings.env.example: từ chối (chống lệch tài liệu).
printf 'KHONG_CO_TRONG_MAU\n' >"$TMP/list-unknown"
if ! run "$TMP/c11" "$TMP/list-unknown" KHONG_CO_TRONG_MAU=x && grep -q KHONG_CO_TRONG_MAU "$TMP/out"; then
  ok "allowlist lệch settings.env.example: từ chối"; else bad "allowlist lệch settings.env.example"; fi

# 12. Quyền: settings.env 600, patch trên runner 600, không còn file tạm.
d="$TMP/c12"; s="$TMP/s12/shared"
if run "$d" "$LIST" APPROVAL_ENABLED=1 && apply "$s/settings.env" "$(patch_of "$d")" --backup --no-secrets \
   && [ "$(perm "$s/settings.env")" = "600" ] && [ "$(perm "$(patch_of "$d")")" = "600" ] \
   && no_temps "$s" && no_temps "$d/shared"; then
  ok "quyền 600 và không còn file tạm"; else bad "quyền/temp"; fi

# 13. Allowlist thật (infra/settings.env.managed) không chứa bí mật/HERMES_*/SECRETS_MODE,
#     mọi key có trong settings.env.example, được deploy.yml truyền bằng vars.<KEY>,
#     và được Compose dùng; ngoại lệ tường minh bên dưới do Compose tự đọc từ env file.
badnames="$(grep -Ev '^[[:space:]]*(#|$)' "$LIST" | grep -E '(TOKEN|_KEY|SECRET|PASSWORD|^HERMES_)' || true)"
missing=""
while IFS= read -r k; do
  case "$k" in ''|\#*) continue ;; esac
  grep -q "^$k=" "$EXAMPLE" || missing="$missing $k(example)"
  if ! awk -v key="$k" '$1 == key ":" { if (index($0, "vars." key " ")) found = 1 } END { exit(found ? 0 : 1) }' "$DEPLOY_YML"; then
    missing="$missing $k(deploy.yml)"
  fi
  case "$k" in
    # Compose tự đọc COMPOSE_PROFILES từ env file để chọn profile.
    COMPOSE_PROFILES) ;;
    *) grep -q "\${$k:-" "$COMPOSE" || missing="$missing $k(docker-compose.yml)" ;;
  esac
done <"$LIST"
if [ -z "$badnames" ] && [ -z "$missing" ]; then
  ok "allowlist thật: $(grep -cE '^[A-Z]' "$LIST") key, khớp example + deploy.yml vars + compose env"
else bad "allowlist thật (tên xấu: $badnames; thiếu: $missing)"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
