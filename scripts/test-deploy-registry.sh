#!/usr/bin/env bash
# Kiểm thử scripts/deploy-docker.sh (kéo image thiếu, thử lại, fallback mirror, đăng nhập Docker Hub
# vào DOCKER_CONFIG tạm, FROM phải ghim tag, build bằng docker driver mặc định), scripts/notify.sh
# (thử lại Telegram, không thử lại 4xx vĩnh viễn) và nhánh rollback tối thiểu của scripts/deploy.sh
# bằng docker/curl/bws giả trên PATH. Không gọi mạng, không dùng docker thật, không có token thật.
# Dùng: bash scripts/test-deploy-registry.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HELPER="$ROOT/scripts/deploy-docker.sh"
NOTIFY="$ROOT/scripts/notify.sh"
DEPLOY="$ROOT/scripts/deploy.sh"
COMPOSE="$ROOT/infra/docker-compose.yml"
DEPLOY_YML="$ROOT/.github/workflows/deploy.yml"
IMAGE_YML="$ROOT/.github/workflows/video-factory-image.yml"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

# Trên runner self-hosted, setup-python cần LD_LIBRARY_PATH/PYTHONHOME để python3 chạy dù env -i.
# Chuyển tiếp đúng các biến đó, không mở toang môi trường của job.
ENV_EXTRA=()
for v in LD_LIBRARY_PATH PYTHONHOME; do
  [ -z "${!v:-}" ] || ENV_EXTRA+=("$v=${!v}")
done

ok()  { PASS=$((PASS + 1)); echo "PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL: $1"; sed 's/^/    /' "$TMP/out" 2>/dev/null || true; }
count_in() { grep -cF "$2" "$1" 2>/dev/null || true; }
has() { grep -qF "$2" "$1"; }

HERMES="nousresearch/hermes-agent:v0.22.5"
OPS_BASE="python:3.12.8-slim"
NODE="node:22.20.0-bookworm-slim"
IMAGE_BASE="python:3.12.12-slim-bookworm"
FACTORY_IMAGE="marketing/image-factory:0.1.0"

BIN="$TMP/bin"
mkdir -p "$BIN"
cat >"$BIN/docker" <<'FAKE'
#!/usr/bin/env bash
set -u
dir="${FAKE_DOCKER_DIR:?}"
printf '%s\n' "$*" >>"$dir/log"

sanitize() { printf '%s' "$1" | tr '/:@' '___'; }
fail_count() {  # $1 = image; in "số lần hỏng|đánh dấu có image sau khi hỏng"
  local line
  [ -f "$dir/failures" ] || { printf '0|0'; return; }
  line="$(awk -F'|' -v i="$1" '$1 == i { print; exit }' "$dir/failures")"
  if [ -z "$line" ]; then printf '0|0'; else printf '%s|%s' "$(printf '%s' "$line" | cut -d'|' -f2)" "$(printf '%s' "$line" | cut -d'|' -f3)"; fi
}

case "${1:-}" in
  login)
    cat >"$dir/login-stdin"
    # Docker phải dùng DOCKER_CONFIG tạm (0700) do deploy tạo, không ghi token vào ~/.docker.
    if [ -z "${DOCKER_CONFIG:-}" ] || [ ! -d "$DOCKER_CONFIG" ]; then
      echo "login: thiếu DOCKER_CONFIG tạm" >&2
      exit 91
    fi
    printf '%s' "$DOCKER_CONFIG" >"$dir/login-config-path"
    case "$(uname -s)" in
      Darwin) stat -f %Lp "$DOCKER_CONFIG" >"$dir/login-config-mode" ;;
      *) stat -c %a "$DOCKER_CONFIG" >"$dir/login-config-mode" ;;
    esac
    printf '%s' "${HOME:-}" >"$dir/login-home"
    user=""
    shift
    while [ "$#" -gt 0 ]; do
      case "$1" in
        -u|--username) user="${2:-}"; shift 2 ;;
        *) shift ;;
      esac
    done
    printf '%s' "$user" >"$dir/login-user"
    [ "${FAKE_LOGIN_FAIL:-0}" = "1" ] && exit 1
    exit 0
    ;;
  image)
    [ "${2:-}" = "inspect" ] || exit 90
    image="${3:-}"
    [ -e "$dir/present-$(sanitize "$image")" ] && exit 0
    exit 1
    ;;
  pull)
    image="${2:-}"
    san="$(sanitize "$image")"
    n=0
    [ -f "$dir/attempt-$san" ] && n="$(cat "$dir/attempt-$san")"
    n=$((n + 1))
    printf '%s' "$n" >"$dir/attempt-$san"
    policy="$(fail_count "$image")"
    failures="${policy%%|*}"
    present_after="${policy##*|}"
    if [ "$n" -le "$failures" ]; then
      echo "Error response from daemon: Get https://registry-1.docker.io/v2/: net/http: TLS handshake timeout" >&2
      if [ "$present_after" = "1" ] && [ "$n" -ge "$failures" ]; then
        : >"$dir/present-$san"
      fi
      exit 1
    fi
    : >"$dir/present-$san"
    exit 0
    ;;
  tag)
    source="${2:-}"
    target="${3:-}"
    [ -e "$dir/present-$(sanitize "$source")" ] || { echo "tag: thiếu image nguồn" >&2; exit 1; }
    : >"$dir/present-$(sanitize "$target")"
    exit 0
    ;;
  compose)
    shift
    while [ "$#" -gt 0 ]; do
      case "$1" in
        -f) shift 2 ;;
        *) break ;;
      esac
    done
    if [ "${1:-}" = "config" ]; then
      if [ "${2:-}" = "--format" ] && [ "${3:-}" = "json" ]; then
        cat "$dir/compose.json"
        exit 0
      fi
      if [ "${2:-}" = "-q" ]; then
        exit 0
      fi
      exit 90
    fi
    if [ "${1:-}" = "up" ]; then
      printf 'compose-up BUILDX_BUILDER=%s\n' "${BUILDX_BUILDER:-}" >>"$dir/log"
      n=0
      [ -f "$dir/up-count" ] && n="$(cat "$dir/up-count")"
      n=$((n + 1))
      printf '%s' "$n" >"$dir/up-count"
      if [ "$n" -le "${FAKE_UP_FAILS:-0}" ]; then
        if [ "${FAKE_UP_NETWORK:-0}" = "1" ]; then
          echo "failed to do request: Head https://registry-1.docker.io/v2/: net/http: TLS handshake timeout" >&2
        else
          echo "Error: failed to solve: Dockerfile lỗi cú pháp" >&2
        fi
        exit 1
      fi
      exit 0
    fi
    exit 90
    ;;
  *) exit 90 ;;
esac
FAKE

cat >"$BIN/curl" <<'FAKE'
#!/usr/bin/env bash
set -u
dir="${FAKE_CURL_DIR:?}"
n=0
[ -f "$dir/count" ] && n="$(cat "$dir/count")"
n=$((n + 1))
printf '%s' "$n" >"$dir/count"
printf '%s\n' "$*" >>"$dir/log"
[ "$n" -le "${FAKE_CURL_FAILS:-0}" ] && exit 7
printf '%s' "${FAKE_CURL_CODE:-200}"
exit 0
FAKE

cat >"$BIN/bws" <<'FAKE'
#!/usr/bin/env bash
set -u
[ "${1:-}" = "run" ] || exit 90
shift
script=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --shell)
      shift
      [ "$#" -gt 0 ] && shift
      ;;
    --)
      shift
      script="${1:-}"
      break
      ;;
    *)
      script="$1"
      break
      ;;
  esac
done
export TELEGRAM_BOT_TOKEN="fake-bw-token" TELEGRAM_OWNER_ID="222"
bash -c "$script"
FAKE
chmod +x "$BIN"/*

new_case() {  # $1 = tên; đặt C = thư mục ca, tạo compose + Dockerfile giả
  C="$TMP/$1"
  mkdir -p "$C/repo/infra" "$C/repo/services/ops" "$C/repo/services/video-factory" \
    "$C/repo/services/image-factory" "$C/state/deploy-tmp"
  printf 'FROM python:3.12.8-slim\n' >"$C/repo/services/ops/Dockerfile"
  printf 'FROM node:22.20.0-bookworm-slim AS base\nFROM base AS build\n' \
    >"$C/repo/services/video-factory/Dockerfile"
  printf 'FROM --platform=$BUILDPLATFORM python:3.12.12-slim-bookworm\n' \
    >"$C/repo/services/image-factory/Dockerfile"
  cat >"$C/state/compose.json" <<'JSON'
{"services":{"hermes":{"image":"nousresearch/hermes-agent:v0.22.5"},"ops":{"build":{"context":"..","dockerfile":"services/ops/Dockerfile"}},"video":{"build":{"context":"..","dockerfile":"services/video-factory/Dockerfile"}},"factory":{"image":"marketing/image-factory:0.1.0","build":{"context":"..","dockerfile":"services/image-factory/Dockerfile"}}}}
JSON
}

mark_present() {  # $1 = thư mục ca, $2 = image
  : >"$1/state/present-$(printf '%s' "$2" | tr '/:@' '___')"
}

set_failures() {  # $1 = thư mục ca, $2 = image, $3 = số lần hỏng, $4 = 1 nếu image xuất hiện sau khi hỏng
  printf '%s|%s|%s\n' "$2" "$3" "${4:-0}" >>"$1/state/failures"
}

run_helper() {  # $1 = thư mục ca; còn lại là KEY=VALUE
  local c
  c="$1"
  shift
  : >"$TMP/out"
  ( cd "$c/repo/infra" && env -i PATH="$BIN:$PATH" HOME="$TMP" FAKE_DOCKER_DIR="$c/state" \
      DEPLOY_TMP_DIR="$c/state/deploy-tmp" \
      ${ENV_EXTRA[@]+"${ENV_EXTRA[@]}"} \
      DEPLOY_PULL_DELAYS="0 0" "$@" bash "$HELPER" pull ) >"$TMP/out" 2>&1
}

run_up() {  # $1 = thư mục ca; còn lại là KEY=VALUE
  local c
  c="$1"
  shift
  : >"$TMP/out"
  ( cd "$c/repo/infra" && env -i PATH="$BIN:$PATH" HOME="$TMP" FAKE_DOCKER_DIR="$c/state" \
      DEPLOY_BUILD_LOG="$c/state/build.log" DEPLOY_BUILD_RETRY_DELAY=0 \
      ${ENV_EXTRA[@]+"${ENV_EXTRA[@]}"} "$@" \
      bash "$HELPER" up ) >"$TMP/out" 2>&1
}

# 1. Image đã có đủ (kể cả base image): không kéo gì; image của dịch vụ build không bị kéo.
new_case all-present
for image in "$HERMES" "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
if run_helper "$C" && [ "$(count_in "$C/state/log" 'pull ')" = "0" ] \
   && [ "$(count_in "$TMP/out" 'bỏ qua kéo')" = "4" ]; then
  ok "đủ image: không kéo, bỏ qua cả base image"; else bad "đủ image"; fi

# 2. Thiếu một image dịch vụ: kéo đúng image đó, không kéo image build cục bộ.
new_case missing-service
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
if run_helper "$C" && [ "$(count_in "$C/state/log" "pull $HERMES")" = "1" ] \
   && ! has "$C/state/log" "pull $FACTORY_IMAGE"; then
  ok "image thiếu: kéo một lần, không kéo image build"; else bad "image thiếu"; fi

# 3. Kéo hỏng 2 lần rồi được: đúng 3 lượt, có 2 lần chờ.
new_case retry
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
set_failures "$C" "$HERMES" 2 0
if run_helper "$C" && [ "$(count_in "$C/state/log" "pull $HERMES")" = "3" ] \
   && [ "$(count_in "$TMP/out" 'thử lại sau 0 s')" = "2" ]; then
  ok "kéo lỗi 2 lần: thử lại, tổng 3 lượt"; else bad "thử lại"; fi

# 4. Kéo hỏng hết nhưng image đúng tag đã có trên máy: cảnh báo, tiếp tục.
new_case present-after-fail
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
set_failures "$C" "$HERMES" 3 1
if run_helper "$C" && [ "$(count_in "$C/state/log" "pull $HERMES")" = "3" ] \
   && has "$TMP/out" 'tiếp tục'; then
  ok "kéo hỏng nhưng image đã có: tiếp tục kèm cảnh báo"; else bad "kéo hỏng nhưng image đã có"; fi

# 5. Kéo hỏng, không có image, không mirror: dừng deploy và nêu tên image.
new_case absent
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
set_failures "$C" "$HERMES" 3 0
if ! run_helper "$C" && [ "$(count_in "$C/state/log" "pull $HERMES")" = "3" ] \
   && has "$TMP/out" "Không có image $HERMES"; then
  ok "kéo hỏng, image vắng mặt: dừng deploy"; else bad "image vắng mặt"; fi

# 6. Kéo Docker Hub hỏng, có REGISTRY_MIRROR: kéo mirror, tag về tên gốc, tiếp tục.
new_case mirror
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
set_failures "$C" "$HERMES" 3 0
if run_helper "$C" REGISTRY_MIRROR=mirror.example \
   && has "$C/state/log" "pull mirror.example/nousresearch/hermes-agent:v0.22.5" \
   && has "$C/state/log" "tag mirror.example/nousresearch/hermes-agent:v0.22.5 $HERMES" \
   && has "$TMP/out" 'Dùng mirror.example/nousresearch/hermes-agent:v0.22.5'; then
  ok "mirror: image namespace có sẵn, tag về tên gốc"; else bad "mirror image dịch vụ"; fi

# 7. Base image kiểu library (node) cũng đi qua mirror với tiền tố library/.
new_case mirror-library
for image in "$HERMES" "$OPS_BASE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
set_failures "$C" "$NODE" 3 0
if run_helper "$C" REGISTRY_MIRROR=mirror.example \
   && has "$C/state/log" "pull mirror.example/library/node:22.20.0-bookworm-slim" \
   && has "$C/state/log" "tag mirror.example/library/node:22.20.0-bookworm-slim $NODE"; then
  ok "mirror: base image library/ được kéo trước build"; else bad "mirror base image"; fi

# 8. Chuẩn hoá tên: docker.io/<ns>/..., docker.io/library/..., và ảnh không thuộc Docker Hub.
new_case normalize
cat >"$C/state/compose.json" <<'JSON'
{"services":{"redis":{"image":"docker.io/bitnami/redis:7"},"node":{"image":"docker.io/library/node:22"}}}
JSON
set_failures "$C" "docker.io/bitnami/redis:7" 3 0
set_failures "$C" "docker.io/library/node:22" 3 0
if run_helper "$C" REGISTRY_MIRROR=mirror.example \
   && has "$C/state/log" "pull mirror.example/bitnami/redis:7" \
   && has "$C/state/log" "tag mirror.example/bitnami/redis:7 docker.io/bitnami/redis:7" \
   && has "$C/state/log" "pull mirror.example/library/node:22" \
   && has "$C/state/log" "tag mirror.example/library/node:22 docker.io/library/node:22"; then
  ok "mirror: chuẩn hoá docker.io namespace và library"; else bad "chuẩn hoá tên mirror"; fi

new_case non-hub
cat >"$C/state/compose.json" <<'JSON'
{"services":{"app":{"image":"ghcr.io/example/app:1"}}}
JSON
set_failures "$C" "ghcr.io/example/app:1" 3 0
if ! run_helper "$C" REGISTRY_MIRROR=mirror.example \
   && ! has "$C/state/log" "pull mirror.example/" \
   && has "$TMP/out" "Không có image ghcr.io/example/app:1"; then
  ok "mirror: không fallback cho image ngoài Docker Hub"; else bad "image ngoài Docker Hub"; fi

# 9. Đăng nhập Docker Hub: chỉ khi thiếu image, token chỉ vào stdin, DOCKER_CONFIG tạm (0700) dưới
#    thư mục temp của deploy và bị xoá sau khi kéo xong; token không lộ ra argv/log/output.
new_case login
for image in "$HERMES" "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do
  [ "$image" = "$HERMES" ] || mark_present "$C" "$image"
done
if run_helper "$C" DOCKERHUB_USERNAME=fake-user DOCKERHUB_TOKEN=fake-token-123 \
   && [ "$(cat "$C/state/login-user")" = "fake-user" ] \
   && [ "$(cat "$C/state/login-stdin")" = "fake-token-123" ] \
   && [ "$(cat "$C/state/login-config-mode")" = "700" ] \
   && case "$(cat "$C/state/login-config-path")" in "$C/state/deploy-tmp"/deploy-docker-config.*) true ;; *) false ;; esac \
   && [ ! -e "$(cat "$C/state/login-config-path")" ] \
   && ! has "$TMP/out" "fake-token-123" && ! has "$C/state/log" "fake-token-123"; then
  ok "login: token qua stdin, DOCKER_CONFIG tạm 0700 dưới temp deploy, xoá sau khi kéo"; else bad "login"; fi

new_case login-skip
for image in "$HERMES" "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
if run_helper "$C" DOCKERHUB_USERNAME=fake-user DOCKERHUB_TOKEN=fake-token-123 \
   && ! has "$C/state/log" "login "; then
  ok "login: không gọi khi mọi image đã có"; else bad "login thừa"; fi

new_case login-partial
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
if run_helper "$C" DOCKERHUB_USERNAME=only-user \
   && ! has "$C/state/log" "login " && has "$TMP/out" 'Cần đủ DOCKERHUB_USERNAME'; then
  ok "login: thiếu một biến thì bỏ qua, cảnh báo"; else bad "login thiếu biến"; fi

new_case login-fail
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
if run_helper "$C" DOCKERHUB_USERNAME=fake-user DOCKERHUB_TOKEN=fake-token-123 FAKE_LOGIN_FAIL=1 \
   && has "$TMP/out" 'Đăng nhập Docker Hub thất bại' \
   && ! has "$TMP/out" "fake-token-123" && ! has "$C/state/log" "fake-token-123"; then
  ok "login hỏng: cảnh báo, vẫn kéo tiếp, không lộ token"; else bad "login hỏng"; fi

# 9b. Kéo hỏng hẳn: DOCKER_CONFIG tạm vẫn bị xoá (trap EXIT), không để token nằm lại trên host.
new_case login-cleanup-fail
for image in "$OPS_BASE" "$NODE" "$IMAGE_BASE"; do mark_present "$C" "$image"; done
set_failures "$C" "$HERMES" 3 0
if ! run_helper "$C" DOCKERHUB_USERNAME=fake-user DOCKERHUB_TOKEN=fake-token-123 \
   && [ -s "$C/state/login-config-path" ] \
   && [ ! -e "$(cat "$C/state/login-config-path")" ] \
   && ! has "$TMP/out" "fake-token-123" && ! has "$C/state/log" "fake-token-123"; then
  ok "login: DOCKER_CONFIG tạm vẫn bị xoá khi kéo thất bại, không lộ token"; else bad "login cleanup khi lỗi"; fi

# 9c. FROM không ghim tag (thiếu tag, :latest, hoặc ARG) làm deploy dừng thay vì đóng băng image cũ.
for unpinned in 'FROM python' 'FROM node:latest' 'FROM ${BASE_IMAGE}'; do
  name="unpinned-$(printf '%s' "$unpinned" | tr -c 'a-z0-9' '-')"
  new_case "$name"
  printf '%s\n' "$unpinned" >"$C/repo/services/ops/Dockerfile"
  if ! run_helper "$C" && has "$TMP/out" 'không ghim'; then
    ok "FROM không ghim: dừng deploy ($unpinned)"; else bad "FROM không ghim: $unpinned"; fi
done

# 9d. Dockerfile không đọc được: báo rõ và dừng, không bỏ qua im lặng.
new_case unreadable
cat >"$C/state/compose.json" <<'JSON'
{"services":{"ops":{"build":{"context":"..","dockerfile":"services/ops/Missing.Dockerfile"}}}}
JSON
if ! run_helper "$C" && has "$TMP/out" 'Không đọc được Dockerfile' \
   && has "$TMP/out" 'Missing.Dockerfile'; then
  ok "Dockerfile không đọc được: báo rõ và dừng"; else bad "Dockerfile không đọc được"; fi

# 10. Build dùng docker driver mặc định; lỗi mạng thử lại đúng một lần.
new_case build-retry
printf 'FROM python:3.12.8-slim\n' >"$C/repo/services/ops/Dockerfile"
if run_up "$C" FAKE_UP_FAILS=1 FAKE_UP_NETWORK=1 \
   && [ "$(cat "$C/state/up-count")" = "2" ] \
   && has "$C/state/log" 'compose-up BUILDX_BUILDER=default' \
   && has "$TMP/out" 'thử lại một lần'; then
  ok "build: lỗi mạng thử lại một lần, dùng builder default"; else bad "build retry"; fi

new_case build-retry-twice
if ! run_up "$C" FAKE_UP_FAILS=2 FAKE_UP_NETWORK=1 \
   && [ "$(cat "$C/state/up-count")" = "2" ]; then
  ok "build: chỉ thử lại một lần"; else bad "build thử lại hai lần"; fi

new_case build-hard-fail
if ! run_up "$C" FAKE_UP_FAILS=1 FAKE_UP_NETWORK=0 \
   && [ "$(cat "$C/state/up-count")" = "1" ] && ! has "$TMP/out" 'thử lại một lần'; then
  ok "build: lỗi không phải mạng thì không thử lại"; else bad "build lỗi khác"; fi

# 11. Telegram: lỗi mạng thử lại 2 lần; chỉ in mã HTTP, không in token; không làm deploy lỗi.
NOTIFY_DIR="$TMP/notify"
mkdir -p "$NOTIFY_DIR/shared/secrets"
printf 'TELEGRAM_BOT_TOKEN=fake-tg-token\nTELEGRAM_OWNER_ID=111\n' \
  >"$NOTIFY_DIR/shared/secrets/hermes.env"
CURL_STATE="$TMP/curl"
mkdir -p "$CURL_STATE"
run_notify() {  # còn lại là KEY=VALUE
  : >"$CURL_STATE/count"
  : >"$CURL_STATE/log"
  : >"$TMP/out"
  env -i PATH="$BIN:$PATH" HOME="$TMP" DEPLOY_DIR="$NOTIFY_DIR" SECRETS_MODE=file \
    NOTIFY_RETRY_DELAYS="0 0" FAKE_CURL_DIR="$CURL_STATE" "$@" \
    bash "$NOTIFY" "nội dung thử" >"$TMP/out" 2>&1
}

if run_notify && [ "$(cat "$CURL_STATE/count")" = "1" ] \
   && has "$TMP/out" 'HTTP 200' && ! has "$TMP/out" 'fake-tg-token'; then
  ok "Telegram: gửi được ngay, chỉ in mã HTTP"; else bad "Telegram gửi ngay"; fi

if run_notify FAKE_CURL_FAILS=1 && [ "$(cat "$CURL_STATE/count")" = "2" ] \
   && has "$TMP/out" 'thử lại sau 0 s' && has "$TMP/out" 'HTTP 200'; then
  ok "Telegram: lỗi một lần rồi gửi lại được"; else bad "Telegram thử lại"; fi

if run_notify FAKE_CURL_FAILS=3 && [ "$(cat "$CURL_STATE/count")" = "3" ] \
   && has "$TMP/out" 'Gửi Telegram không thành công (HTTP 000, bỏ qua)' \
   && ! has "$TMP/out" 'fake-tg-token'; then
  ok "Telegram: bỏ cuộc sau 3 lượt, deploy vẫn thành công"; else bad "Telegram bỏ cuộc"; fi

# 11b. 4xx vĩnh viễn (400/401/403/404) không thử lại; 429 vẫn thử lại vì là giới hạn tạm thời.
for permanent in 400 403; do
  if run_notify FAKE_CURL_CODE="$permanent" && [ "$(cat "$CURL_STATE/count")" = "1" ] \
     && has "$TMP/out" "HTTP $permanent" && ! has "$TMP/out" 'thử lại sau'; then
    ok "Telegram: HTTP $permanent không thử lại"; else bad "Telegram HTTP $permanent thử lại"; fi
done
if run_notify FAKE_CURL_CODE=429 && [ "$(cat "$CURL_STATE/count")" = "3" ] \
   && has "$TMP/out" 'thử lại sau 0 s'; then
  ok "Telegram: HTTP 429 vẫn thử lại"; else bad "Telegram HTTP 429"; fi


printf 'BWS_ACCESS_TOKEN=fake\n' >"$NOTIFY_DIR/shared/deploy-bootstrap.env"
if run_notify SECRETS_MODE=bitwarden && [ "$(cat "$CURL_STATE/count")" = "1" ] \
   && has "$TMP/out" 'HTTP 200' && ! has "$TMP/out" 'fake-bw-token'; then
  ok "Telegram bitwarden: gửi qua bws, không in token"; else bad "Telegram bitwarden"; fi
rm -f "$NOTIFY_DIR/shared/deploy-bootstrap.env"

# 11c. Rollback của deploy.sh chỉ chạy compose up tối thiểu: không đọc Compose JSON, không kéo image,
#      nên rollback vẫn chạy dù python3/compose json hỏng. Dựng repo tối thiểu + docker giả.
DEPLOY2="$TMP/deploy-rollback"
mkdir -p "$DEPLOY2/repo/scripts" "$DEPLOY2/repo/infra/secrets" "$DEPLOY2/dep/shared/secrets" \
  "$DEPLOY2/dep/releases/old/infra" "$DEPLOY2/state"
cp "$DEPLOY" "$DEPLOY2/repo/scripts/deploy.sh"
cp "$HELPER" "$DEPLOY2/repo/scripts/deploy-docker.sh"
cp "$ROOT/scripts/dashboard_config.py" "$DEPLOY2/repo/scripts/dashboard_config.py"
printf '#!/usr/bin/env bash\nexit 0\n' >"$DEPLOY2/repo/scripts/notify.sh"
printf 'services: {}\n' >"$DEPLOY2/repo/infra/docker-compose.yml"
printf '#!/usr/bin/env bash\nexit 1\n' >"$DEPLOY2/repo/infra/healthcheck.sh"
chmod +x "$DEPLOY2/repo/scripts/notify.sh" "$DEPLOY2/repo/infra/healthcheck.sh"
printf 'HERMES_INFERENCE_MODEL=fake\nSECRETS_MODE=file\n' >"$DEPLOY2/dep/shared/settings.env"
cat >"$DEPLOY2/dep/shared/secrets/hermes.env" <<'ENV'
TELEGRAM_BOT_TOKEN=fake-tg
TELEGRAM_OWNER_ID=111
TELEGRAM_ALLOWED_USERS=111
OPENROUTER_API_KEY=fake-or
GITHUB_TOKEN=fake-gh
ENV
chmod 700 "$DEPLOY2/dep/shared/secrets"
chmod 600 "$DEPLOY2/dep/shared/secrets/hermes.env"
ln -s "$DEPLOY2/dep/releases/old" "$DEPLOY2/dep/current"
printf 'không phải JSON\n' >"$DEPLOY2/state/compose.json"
: >"$TMP/out"
if ( cd "$DEPLOY2/repo" && env -i PATH="$BIN:$PATH" HOME="$TMP" FAKE_DOCKER_DIR="$DEPLOY2/state" \
       ${ENV_EXTRA[@]+"${ENV_EXTRA[@]}"} \
       GITHUB_SHA=deadbeefdeadbeefdeadbeefdeadbeefdeadbeef DEPLOY_DIR="$DEPLOY2/dep" \
       DEPLOY_PULL_DELAYS="0 0" DEPLOY_BUILD_RETRY_DELAY=0 \
       bash "$DEPLOY2/repo/scripts/deploy.sh" ) >"$TMP/out" 2>&1; then
  bad "rollback: deploy lỗi phải thoát khác 0"
elif ! has "$TMP/out" 'Rollback về' || ! has "$TMP/out" 'Deploy deadbee lỗi'; then
  bad "rollback: không báo rollback"
elif [ "$(count_in "$DEPLOY2/state/log" 'config --format json')" != "1" ] \
   || [ "$(count_in "$DEPLOY2/state/log" 'pull ')" != "0" ] \
   || [ "$(count_in "$DEPLOY2/state/log" 'compose-up ')" != "1" ]; then
  bad "rollback: còn gọi pull/listing (config=$(count_in "$DEPLOY2/state/log" 'config --format json'), pull=$(count_in "$DEPLOY2/state/log" 'pull '), up=$(count_in "$DEPLOY2/state/log" 'compose-up '))"
elif [ "$(readlink "$DEPLOY2/dep/current")" != "$DEPLOY2/dep/releases/old" ]; then
  bad "rollback: current chưa trỏ lại bản trước"
elif compgen -G "$DEPLOY2/dep/.deploy-tmp.*" >/dev/null; then
  bad "rollback: thư mục temp của deploy chưa được dọn"
else
  ok "rollback: chỉ compose up tối thiểu, không pull/listing, dọn temp"
fi

# 12. Hợp đồng tĩnh: deploy dùng helper + builder default; builder CI chỉ còn ở workflow CI.
if has "$DEPLOY" 'scripts/deploy-docker.sh' && has "$HELPER" 'BUILDX_BUILDER=default' \
   && ! has "$DEPLOY" 'BUILDX_BUILDER=video-factory-ci' \
   && ! has "$HELPER" 'BUILDX_BUILDER=video-factory-ci' \
   && has "$IMAGE_YML" 'name: video-factory-ci' \
   && [ "$(count_in "$COMPOSE" 'pull: false')" = "4" ] \
   && [ "$(count_in "$COMPOSE" 'pull_policy: missing')" = "3" ]; then
  ok "deploy dùng builder default; video-factory-ci chỉ ở CI; compose không pull cưỡng bức";
else
  bad "hợp đồng tĩnh deploy/CI/compose"
fi

if has "$DEPLOY_YML" 'secrets.DOCKERHUB_USERNAME' && has "$DEPLOY_YML" 'secrets.DOCKERHUB_TOKEN' \
   && has "$DEPLOY_YML" 'vars.REGISTRY_MIRROR' && has "$DEPLOY_YML" 'scripts/deploy-docker.sh'; then
  ok "deploy.yml truyền biến registry và theo dõi helper"; else bad "deploy.yml thiếu biến registry"; fi

echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
