#!/usr/bin/env bash
# Chuẩn bị Docker cho một lần deploy, chạy trong thư mục infra của release hiện tại.
#
#   scripts/deploy-docker.sh pull   đăng nhập Docker Hub (tùy chọn), kéo image còn thiếu và
#                                   image nền của các Dockerfile mà compose build dùng.
#   scripts/deploy-docker.sh up     docker compose up -d --build bằng docker driver mặc định;
#                                   lỗi mạng thì thử lại đúng một lần.
#
# Vì sao không dùng `docker compose pull --ignore-buildable`: lệnh đó kéo lại mọi image mỗi lần
# deploy. Ở đây image ghim tag nào đã có trên máy thì bỏ qua; tag mới (hoặc image bị xoá) mới kéo.
# Mỗi lần kéo thử tối đa 3 lượt, chờ 10 s rồi 30 s. Kéo hỏng nhưng image đúng tag đã có trên máy
# thì tiếp tục kèm cảnh báo; chỉ dừng khi image thật sự vắng mặt.
#
# REGISTRY_MIRROR (tùy chọn, ví dụ mirror.gcr.io): sau khi kéo Docker Hub thất bại, thử kéo
# <mirror>/<namespace>/<repo>:<tag> rồi `docker tag` về tên gốc. Image nền trong FROM cũng được
# kéo trước theo cùng đường để `compose up --build` dùng image đã có trong local store. Mọi FROM
# phải ghim tag cụ thể (không thiếu tag, không :latest, không dùng ARG) và Dockerfile phải đọc
# được, nếu không deploy dừng: `build.pull: false` sẽ đóng băng image cũ thay vì kéo bản mới.
#
# DOCKERHUB_USERNAME + DOCKERHUB_TOKEN (tùy chọn): đăng nhập trước lần kéo đầu tiên; token chỉ
# vào stdin của `docker login --password-stdin`, không vào argv và không được in ra. Docker dùng
# DOCKER_CONFIG tạm (0700) dưới DEPLOY_TMP_DIR và thư mục đó bị xoá khi script kết thúc, nên token
# không nằm lại trên host dùng chung.
#
# Biến cho test/ops: DEPLOY_PULL_DELAYS (mặc định "10 30"; đặt "0 0" khi test để không chờ),
# DEPLOY_BUILD_RETRY_DELAY (mặc định 10 giây), DEPLOY_BUILD_LOG (mặc định .deploy-build.log),
# DEPLOY_TMP_DIR (thư mục temp của deploy; mặc định tự tạo).
set -euo pipefail

PULL_DELAYS="${DEPLOY_PULL_DELAYS:-10 30}"
DELAYS=()
IFS=' ' read -r -a DELAYS <<<"$PULL_DELAYS"
BUILD_RETRY_DELAY="${DEPLOY_BUILD_RETRY_DELAY:-10}"
BUILD_LOG="${DEPLOY_BUILD_LOG:-.deploy-build.log}"
BUILD_NETWORK_ERRORS='TLS handshake timeout|failed to resolve source metadata|i/o timeout|Client\.Timeout|context deadline exceeded|connection reset|network is unreachable|temporary failure in name resolution|no such host|dial tcp'
REGISTRY_MIRROR="${REGISTRY_MIRROR:-}"
LOGGED_IN=0
DOCKER_CONFIG_TMP=""
OWN_TMP_DIR=""

warn() { echo "⚠ $*"; }
fail() { echo "❌ $*"; }

cleanup() {
  if [ -n "$DOCKER_CONFIG_TMP" ]; then
    rm -rf "$DOCKER_CONFIG_TMP"
    DOCKER_CONFIG_TMP=""
  fi
  if [ -n "$OWN_TMP_DIR" ]; then
    rm -rf "$OWN_TMP_DIR"
    OWN_TMP_DIR=""
  fi
}
trap cleanup EXIT

normalize_mirror() {
  [ -n "$REGISTRY_MIRROR" ] || return 0
  case "$REGISTRY_MIRROR" in
    *://*)
      warn "REGISTRY_MIRROR phải là tên host (ví dụ mirror.gcr.io), không kèm scheme; bỏ qua mirror."
      REGISTRY_MIRROR=""
      ;;
    *)
      REGISTRY_MIRROR="${REGISTRY_MIRROR%/}"
      ;;
  esac
}

ensure_login() {
  [ "$LOGGED_IN" = "1" ] && return 0
  LOGGED_IN=1
  local user="${DOCKERHUB_USERNAME:-}" token="${DOCKERHUB_TOKEN:-}" root
  if [ -z "$user" ] && [ -z "$token" ]; then
    return 0
  fi
  if [ -z "$user" ] || [ -z "$token" ]; then
    warn "Cần đủ DOCKERHUB_USERNAME và DOCKERHUB_TOKEN để đăng nhập Docker Hub; bỏ qua đăng nhập."
    return 0
  fi
  # Không ghi token vào ~/.docker của host dùng chung: tạo DOCKER_CONFIG riêng 0700 dưới thư mục
  # temp của deploy và xoá ở trap EXIT. Login hỏng cũng không chặn bước kéo.
  root="${DEPLOY_TMP_DIR:-}"
  if [ -z "$root" ]; then
    if ! root="$(mktemp -d)"; then
      warn "Không tạo được thư mục tạm cho DOCKER_CONFIG; bỏ qua đăng nhập Docker Hub."
      return 0
    fi
    OWN_TMP_DIR="$root"
  fi
  if ! DOCKER_CONFIG_TMP="$(mktemp -d "$root/deploy-docker-config.XXXXXX")"; then
    DOCKER_CONFIG_TMP=""
    warn "Không tạo được DOCKER_CONFIG tạm; bỏ qua đăng nhập Docker Hub."
    return 0
  fi
  chmod 700 "$DOCKER_CONFIG_TMP"
  export DOCKER_CONFIG="$DOCKER_CONFIG_TMP"
  # Token chỉ đi qua stdin; không echo, không đưa vào argv.
  if printf '%s' "$token" | docker login -u "$user" --password-stdin >/dev/null 2>&1; then
    echo "✅ Đăng nhập Docker Hub bằng $user (không in token)"
  else
    warn "Đăng nhập Docker Hub thất bại (không in token); tiếp tục kéo công khai hoặc qua mirror."
  fi
  return 0
}

# Ảnh Docker Hub -> ảnh trên mirror. Ảnh không thuộc Docker Hub thì không có fallback.
mirror_ref() {
  local image="$1" rest first
  [ -n "$REGISTRY_MIRROR" ] || return 1
  case "$image" in
    docker.io/*) rest="${image#docker.io/}" ;;
    */*)
      first="${image%%/*}"
      case "$first" in
        *.*|*:*|localhost) return 1 ;;
      esac
      rest="$image"
      ;;
    *) rest="library/$image" ;;
  esac
  case "$rest" in
    */*) ;;
    *) rest="library/$rest" ;;
  esac
  printf '%s/%s\n' "$REGISTRY_MIRROR" "$rest"
}

list_images() {
  # Dùng python3 (deploy.sh đã cần) để đọc JSON Compose: image dịch vụ không build, và image nền
  # trong FROM của mọi Dockerfile mà dịch vụ build dùng. Bỏ qua alias stage và `scratch`.
  # Dockerfile không đọc được hoặc FROM không ghim tag là lỗi: compose khai báo `build.pull: false`
  # nên image cũ trong local store sẽ bị đóng băng thay vì kéo bản mới.
  python3 -c '
import json
import os
import re
import sys

root = os.path.abspath(sys.argv[1])
data = json.load(sys.stdin)
services = data.get("services") or {}
service_images = []
dockerfiles = []

for svc in services.values():
    build = svc.get("build")
    if not build:
        image = svc.get("image")
        if image and image not in service_images:
            service_images.append(image)
        continue
    if isinstance(build, dict):
        context = build.get("context") or "."
        dockerfile = build.get("dockerfile") or "Dockerfile"
    else:
        context = str(build)
        dockerfile = "Dockerfile"
    ctx = context if os.path.isabs(context) else os.path.join(root, context)
    path = dockerfile if os.path.isabs(dockerfile) else os.path.join(ctx, dockerfile)
    path = os.path.normpath(path)
    if path not in dockerfiles:
        dockerfiles.append(path)

def pinned(ref):
    # Có digest là ghim tuyệt đối; ngược lại tag phải có và khác latest.
    if "@sha256:" in ref:
        return True
    last = ref.rsplit("/", 1)[-1]
    if ":" not in last:
        return False
    tag = last.rsplit(":", 1)[1]
    return bool(tag) and tag.lower() != "latest"

base_images = []
errors = []
for path in dockerfiles:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError as exc:
        errors.append("Không đọc được Dockerfile %s: %s" % (path, exc))
        continue
    aliases = set()
    for line in lines:
        match = re.match(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*$", line, re.IGNORECASE)
        if not match:
            continue
        ref = match.group(1)
        alias = match.group(2)
        if ref.lower() == "scratch":
            if alias:
                aliases.add(alias.lower())
            continue
        if ref.lower() in aliases:
            if alias:
                aliases.add(alias.lower())
            continue
        if "$" in ref:
            errors.append("Dockerfile %s: FROM %r không ghim tag (dùng ARG); dùng tag cụ thể để deploy không đóng băng image cũ" % (path, ref))
            continue
        if not pinned(ref):
            errors.append("Dockerfile %s: FROM %r không ghim tag (thiếu tag hoặc :latest); dùng tag cụ thể để deploy không đóng băng image cũ" % (path, ref))
            continue
        if ref not in base_images:
            base_images.append(ref)
        if alias:
            aliases.add(alias.lower())

if errors:
    for message in errors:
        print("❌ " + message, file=sys.stderr)
    sys.exit(1)

for image in service_images:
    print("service\t" + image)
for image in base_images:
    print("base\t" + image)
' "$PWD"
}

pull_with_retry() {  # $1 = image; 0 nếu kéo được (hoặc thử hết nhưng không cần biết)
  local image="$1" attempt=1 index
  ensure_login
  while :; do
    if docker pull "$image"; then
      echo "✅ Đã kéo $image"
      return 0
    fi
    if [ "$attempt" -gt "${#DELAYS[@]}" ]; then
      break
    fi
    index=$((attempt - 1))
    echo "⚠ Kéo $image lỗi (lượt $attempt/$(( ${#DELAYS[@]} + 1 ))); thử lại sau ${DELAYS[$index]} s"
    sleep "${DELAYS[$index]}"
    attempt=$((attempt + 1))
  done
  return 1
}

pull_if_missing() {  # $1 = image
  local image="$1" mirror
  if docker image inspect "$image" >/dev/null 2>&1; then
    echo "✅ $image đã có trên máy; bỏ qua kéo."
    return 0
  fi
  if pull_with_retry "$image"; then
    return 0
  fi
  if docker image inspect "$image" >/dev/null 2>&1; then
    echo "⚠ Không kéo được $image nhưng image đúng tag đã có trên máy; tiếp tục."
    return 0
  fi
  if mirror="$(mirror_ref "$image")"; then
    echo "↪ Thử mirror $mirror cho $image"
    if pull_with_retry "$mirror" && docker tag "$mirror" "$image"; then
      echo "✅ Dùng $mirror từ mirror cho $image"
      return 0
    fi
    if docker image inspect "$image" >/dev/null 2>&1; then
      echo "⚠ Không kéo được $image từ mirror nhưng image đúng tag đã có trên máy; tiếp tục."
      return 0
    fi
  fi
  fail "Không có image $image trên máy và không kéo được."
  return 1
}

cmd_pull() {
  local compose_json listing kind image
  compose_json="$(docker compose config --format json)" \
    || { fail "Không đọc được cấu hình Compose để lấy danh sách image."; return 1; }
  listing="$(printf '%s' "$compose_json" | list_images)" \
    || { fail "Không phân tích được danh sách image của Compose."; return 1; }
  while IFS=$'\t' read -r kind image; do
    [ -n "$image" ] || continue
    case "$kind" in
      service|base) ;;
      *) continue ;;
    esac
    pull_if_missing "$image" || return 1
  done <<<"$listing"
  return 0
}

compose_up() {
  BUILDX_BUILDER=default docker compose up -d --build --force-recreate --remove-orphans 2>&1 \
    | tee "$BUILD_LOG"
}

cmd_up() {
  # docker driver mặc định dùng chung local image store với host, nên base image đã có không cần
  # registry. Builder docker-container (ví dụ video-factory-ci của CI) có store riêng và luôn phải
  # hỏi registry, nên deploy không bao giờ chọn builder đó.
  if compose_up; then
    return 0
  fi
  if grep -Eqi "$BUILD_NETWORK_ERRORS" "$BUILD_LOG"; then
    echo "⚠ Build gặp lỗi mạng; thử lại một lần sau $BUILD_RETRY_DELAY s"
    sleep "$BUILD_RETRY_DELAY"
    compose_up && return 0
  fi
  return 1
}

case "${1:-}" in
  pull)
    command -v docker >/dev/null 2>&1 || { fail "Thiếu lệnh docker"; exit 1; }
    command -v python3 >/dev/null 2>&1 \
      || { fail "Thiếu lệnh python3 để đọc danh sách image từ Compose/Dockerfile. Cài python3 rồi deploy lại; rollback không cần bước này."; exit 1; }
    normalize_mirror
    cmd_pull
    ;;
  up)
    command -v docker >/dev/null 2>&1 || { fail "Thiếu lệnh docker"; exit 1; }
    cmd_up
    ;;
  *)
    fail "Dùng: scripts/deploy-docker.sh pull|up"
    exit 2
    ;;
esac
