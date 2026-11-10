#!/usr/bin/env bash
# Kiểm thử scripts/verify-hermes.sh bằng stub docker và DEPLOY_DIR tạm.
# Không cần Docker thật, không đụng máy thật, không dùng key thật.
# Dùng: bash scripts/test-verify-hermes.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0
OUT="$TMP/out"

[ -f "$ROOT/scripts/verify-hermes.sh" ] || { echo "FAIL: thiếu scripts/verify-hermes.sh"; exit 1; }

# Stub docker: trả lời ps/inspect theo biến môi trường của từng ca.
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "ps" ]; then
  if [ "${3:-}" = "--status" ]; then
    printf '%s\n' "${STUB_RUNNING_SERVICES-hermes}"
    exit 0
  fi
  if [ "${3:-}" = "-q" ]; then
    printf '%s\n' "${STUB_CONTAINER_ID-cid123}"
    exit 0
  fi
fi
if [ "${1:-}" = "inspect" ]; then
  printf '%s\n' "${STUB_MOUNTS_JSON:-[]}"
  exit 0
fi
exit 1
STUB
chmod +x "$STUB_BIN/docker"

# Dựng DEPLOY_DIR tạm. $1 = thư mục, $2 = file|bitwarden.
make_fixture() {
  local dir="$1" mode="${2:-file}"
  mkdir -p "$dir/current/infra/hermes" "$dir/shared"
  cp "$ROOT/infra/hermes/config.example.yaml" "$dir/current/infra/hermes/config.example.yaml"
  if [ "$mode" = "bitwarden" ]; then
    printf '%s\n' \
      'SECRETS_MODE=bitwarden' \
      'HERMES_INFERENCE_MODEL=openrouter/auto' \
      >"$dir/shared/settings.env"
  else
    mkdir -p "$dir/shared/secrets"
    printf '%s\n' \
      'SECRETS_MODE=file' \
      'HERMES_INFERENCE_MODEL=openrouter/auto' \
      >"$dir/shared/settings.env"
    printf '%s\n' \
      'TELEGRAM_BOT_TOKEN=FAKE_BOT_TOKEN_VALUE' \
      'TELEGRAM_OWNER_ID=12345' \
      'TELEGRAM_ALLOWED_USERS=12345' \
      'OPENROUTER_API_KEY=FAKE_OPENROUTER_KEY_VALUE' \
      'GITHUB_TOKEN=FAKE_GITHUB_TOKEN_VALUE' \
      >"$dir/shared/secrets/hermes.env"
    chmod 700 "$dir/shared/secrets"
    chmod 600 "$dir/shared/secrets/hermes.env"
  fi
}

ok() { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; sed 's/^/       | /' "$OUT"; }

# run_case <tên> <mã thoát> <chuỗi cần thấy> <fixture> [BIẾN_STUB=giá trị ...]
run_case() {
  local name="$1" want="$2" needle="$3" dir="$4" rc
  shift 4
  set +e
  env DEPLOY_DIR="$dir" PATH="$STUB_BIN:$PATH" "$@" bash "$ROOT/scripts/verify-hermes.sh" >"$OUT" 2>&1
  rc=$?
  set -e
  if [ "$rc" -ne "$want" ]; then
    bad "$name (mã thoát $rc, cần $want)"
  elif ! grep -qF -- "$needle" "$OUT"; then
    bad "$name (thiếu: $needle)"
  elif grep -qF -- 'FAKE_' "$OUT"; then
    bad "$name (in lộ giá trị key giả)"
  else
    ok "$name"
  fi
}

MOUNTS_OK='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_SKILL_RW='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":true},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_CONFIG_RW='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":true},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_SOUL_RW='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":true},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true}
]'
MOUNTS_SOCK='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"volume","Source":"/var/lib/docker/volumes/marketing_hermes-home/_data","Destination":"/opt/data","RW":true},
  {"Type":"bind","Source":"/var/run/docker.sock","Destination":"/var/run/docker.sock","RW":true}
]'
MOUNTS_SOCK_RUN='[
  {"Type":"bind","Source":"../skills/truong-phong","Destination":"/opt/skills/truong-phong","RW":false},
  {"Type":"bind","Source":"./hermes/config.example.yaml","Destination":"/opt/data/config.yaml","RW":false},
  {"Type":"bind","Source":"./hermes/SOUL.md","Destination":"/opt/data/SOUL.md","RW":false},
  {"Type":"bind","Source":"/run/docker.sock","Destination":"/var/run/docker.sock","RW":true}
]'

CASE="$TMP/case-ok"
make_fixture "$CASE"
run_case "tất cả đạt" 0 "Kết quả: 9 đạt, 0 lỗi" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-skill-rw"
make_fixture "$CASE"
run_case "skill mount đọc-ghi bị bắt" 1 "❌ Mount skill /opt/skills/truong-phong chỉ đọc" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SKILL_RW"

CASE="$TMP/case-config-rw"
make_fixture "$CASE"
run_case "config mount đọc-ghi bị bắt" 1 "❌ Mount config.yaml chỉ đọc" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_CONFIG_RW"

run_case "SOUL.md mount đọc-ghi bị bắt" 1 "❌ Mount SOUL.md chỉ đọc" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SOUL_RW"

CASE="$TMP/case-sock"
make_fixture "$CASE"
run_case "mount Docker socket bị bắt" 1 "❌ Không mount Docker socket" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SOCK"

CASE="$TMP/case-sock-run"
make_fixture "$CASE"
run_case "mount /run/docker.sock bị bắt" 1 "❌ Không mount Docker socket" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_SOCK_RUN"

CASE="$TMP/case-mode"
make_fixture "$CASE"
chmod 644 "$CASE/shared/secrets/hermes.env"
run_case "hermes.env quyền 644 bị bắt" 1 "❌ Quyền file key shared/secrets" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-dir-mode"
make_fixture "$CASE"
chmod 755 "$CASE/shared/secrets"
run_case "shared/secrets quyền 755 bị bắt" 1 "❌ Quyền file key shared/secrets" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-allow"
make_fixture "$CASE"
sed 's/^TELEGRAM_ALLOWED_USERS=.*/TELEGRAM_ALLOWED_USERS=54321/' "$CASE/shared/secrets/hermes.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/secrets/hermes.env"
chmod 600 "$CASE/shared/secrets/hermes.env"
run_case "allowlist khác owner bị bắt" 1 "❌ Allowlist Telegram" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-allow-multi"
make_fixture "$CASE"
sed 's/^TELEGRAM_ALLOWED_USERS=.*/TELEGRAM_ALLOWED_USERS=54321, 12345,99/' "$CASE/shared/secrets/hermes.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/secrets/hermes.env"
chmod 600 "$CASE/shared/secrets/hermes.env"
run_case "allowlist nhiều ID có owner thì đạt" 0 "Kết quả: 9 đạt, 0 lỗi" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-allow-star"
make_fixture "$CASE"
sed 's/^TELEGRAM_ALLOWED_USERS=.*/TELEGRAM_ALLOWED_USERS=12345,*/' "$CASE/shared/secrets/hermes.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/secrets/hermes.env"
chmod 600 "$CASE/shared/secrets/hermes.env"
run_case "allowlist có dấu * bị bắt" 1 "❌ Allowlist Telegram" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-model"
make_fixture "$CASE"
sed 's/^HERMES_INFERENCE_MODEL=.*/HERMES_INFERENCE_MODEL=/' "$CASE/shared/settings.env" >"$TMP/edit"
mv "$TMP/edit" "$CASE/shared/settings.env"
run_case "model rỗng bị bắt" 1 "❌ settings.env" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-settings-secret"
make_fixture "$CASE"
printf '%s\n' 'LEAKED_TOKEN=abc' >>"$CASE/shared/settings.env"
run_case "bí mật trong settings.env bị bắt" 1 "❌ settings.env" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-toolset"
make_fixture "$CASE"
sed 's/telegram: \[skills, todo, mcp-github\]/telegram: [skills, todo, mcp-github, terminal]/' \
  "$CASE/current/infra/hermes/config.example.yaml" >"$TMP/edit"
mv "$TMP/edit" "$CASE/current/infra/hermes/config.example.yaml"
run_case "toolset có terminal bị bắt" 1 "❌ Toolset Telegram" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-toolset-block"
make_fixture "$CASE"
awk '/^[[:space:]]*telegram: \[/ { print "  telegram:"; print "    - terminal"; next } { print }' \
  "$CASE/current/infra/hermes/config.example.yaml" >"$TMP/edit"
mv "$TMP/edit" "$CASE/current/infra/hermes/config.example.yaml"
run_case "toolset dạng nhiều dòng không bị đạt sai" 1 "phải là danh sách một dòng" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-not-running"
make_fixture "$CASE"
run_case "container không chạy bị bắt" 1 "❌ Container hermes đang chạy" "$CASE" \
  "STUB_RUNNING_SERVICES=" "STUB_MOUNTS_JSON=$MOUNTS_OK"

CASE="$TMP/case-bitwarden"
make_fixture "$CASE" bitwarden
run_case "bitwarden bỏ qua quyền key và allowlist" 0 "Kết quả: 7 đạt, 0 lỗi" "$CASE" "STUB_MOUNTS_JSON=$MOUNTS_OK"

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
