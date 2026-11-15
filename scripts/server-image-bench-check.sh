#!/usr/bin/env bash
# Đo SDXL trên hai GPU của server (T045, Issue #214), mỗi lượt 3 hình 1080×1920.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <content_id> <timeout_s> <keep>`.
#
# Build image, tạo gói thử, chạy từng service/chế độ, lưu ảnh và báo cáo rồi dọn gói thử.
# Không đọc settings.env hay file key, không in biến môi trường, không bật service lâu dài.
set -euo pipefail

CONTENT_ID="${1:?thiếu content_id}"
TIMEOUT_S="${2:-1200}"
KEEP="${3:-0}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"

[[ "$CONTENT_ID" =~ ^[a-z][a-z0-9]*-[0-9]{1,9}$ ]] || { echo "❌ content_id không hợp lệ"; exit 2; }
[[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || { echo "❌ timeout phải là số giây"; exit 2; }

cd "$DEPLOY_DIR/current/infra"
dc() { docker compose --profile image --profile image-gpu1 "$@"; }
ops() { docker compose exec -T ops "$@"; }
for service in image-factory image-factory-gpu1; do
  running="$(docker compose ps --status running -q "$service")"
  if [ -n "$running" ]; then
    echo "❌ dừng profile image/image-gpu1 trước khi bench ($service đang chạy)"
    exit 1
  fi
done
[ -n "$(docker compose ps -q --status running ops)" ] || { echo "❌ Container ops không chạy"; exit 1; }

RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"
GPU_LINE() { nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null | tr '\n' ';' | sed 's/;$//; s/;/ · /g'; }
GPU_BEFORE="$(GPU_LINE || true)"

CREATED=0
cleanup() {
  if [ "$CREATED" = "1" ] && [ "$KEEP" != "1" ]; then
    ops sh -c 'rm -rf "$PACKAGES_ROOT/$1"' sh "$CONTENT_ID" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

BUILD_START="$(date +%s)"
if ! BUILD_LOG="$(dc build image-factory 2>&1)"; then
  echo "=====REPORT-BEGIN====="
  printf '### Đo tạo hình AI trên server (T045): ❌ build image lỗi\n\nBản đang chạy: `%s`\n\n```\n%s\n```\n' \
    "$RELEASE" "$(printf '%s\n' "$BUILD_LOG" | tail -n 40)"
  echo "=====REPORT-END====="
  exit 1
fi
BUILD_S=$(( $(date +%s) - BUILD_START ))
IMAGE_SIZE="$(docker image inspect --format '{{.Size}}' "$(dc config --images image-factory 2>/dev/null | head -n1)" 2>/dev/null \
  | awk '{ printf "%.1f GB", $1 / 1e9 }' || true)"
MODELS_SIZE="$(dc run --rm --no-deps --entrypoint du image-factory -sh /models 2>/dev/null | cut -f1 || true)"

ops sh -c 'test ! -e "$PACKAGES_ROOT/$1"' sh "$CONTENT_ID" \
  || { echo "❌ Gói $CONTENT_ID đã tồn tại"; KEEP=1; exit 1; }
ops sh -c 'umask 002 && mkdir -m 2775 "$PACKAGES_ROOT/$1"' sh "$CONTENT_ID"
CREATED=1

write_request() {
  ops python3 - "$CONTENT_ID" <<'PY'
import json, os, sys, time
cid = sys.argv[1]
d = os.path.join(os.environ.get("PACKAGES_ROOT", "/packages"), cid)
prompts = [
    "a clumsy bank robber with lemon juice smeared on his face, hiding behind a counter",
    "a small passenger plane gliding over a racetrack full of surprised spectators",
    "a confused salmon wearing a tiny detective hat inside an old English courtroom",
]
payload = {"version": 1, "content_id": cid, "script_hash": "sha256:bench",
           "images": [{"scene_id": f"s{i + 1}", "prompt": p, "seed": 1000 + i} for i, p in enumerate(prompts)]}
path = os.path.join(d, "image.request")
with open(path + ".tmp", "w", encoding="utf-8") as f:
    json.dump(payload, f)
os.replace(path + ".tmp", path)
os.chmod(path, 0o664)
t = time.time() + 1
os.utime(path, (t, t))
PY
}

summary() {
  ops python3 - "$CONTENT_ID" "$1" "$2" "$3" <<'PY'
import json, os, sys
cid, service, mode, elapsed = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
d = os.path.join(os.environ.get("PACKAGES_ROOT", "/packages"), cid)
def load(name):
    try:
        with open(os.path.join(d, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
manifest, failed, done = load("images.json"), load("images.failed"), load("images.done")
def mtime(name):
    try:
        return os.stat(os.path.join(d, name)).st_mtime
    except OSError:
        return 0
req = mtime("image.request")
if done and mtime("images.done") >= req and manifest:
    if manifest.get("settings", {}).get("accel") != mode or manifest.get("worker_id") != f"bench-{service}-{mode}":
        print(f"| {service} | {mode} | ❌ sai chế độ hoặc worker_id | — | — | — | {elapsed} s | — |")
        sys.exit(0)
    secs = [i.get("seconds") for i in manifest.get("images", []) if isinstance(i.get("seconds"), (int, float))]
    if not secs:
        print(f"| {service} | {mode} | ❌ manifest không có thời gian hình | — | — | — | {elapsed} s | — |")
        sys.exit(0)
    avg = sum(secs) / len(secs)
    print(f"| {service} | {mode} | ✅ {len(secs)} hình | {manifest.get('load_seconds') or '—'} s | {avg:.1f} s "
          f"(min {min(secs):.1f}, max {max(secs):.1f}) | {manifest.get('peak_vram_gb') or '—'} GB "
          f"/ {manifest.get('vram_cap_gb') or '—'} GB | {elapsed} s | `{manifest.get('model')}` |")
elif failed and mtime("images.failed") >= req:
    msg = " ".join(str(e.get("message", "")) for e in failed.get("errors", []))[:300].replace("|", "/")
    print(f"| {service} | {mode} | ❌ `{failed.get('reason')}`: {msg} | — | — | — | {elapsed} s | — |")
else:
    print(f"| {service} | {mode} | ⏱️ không có kết quả (hết giờ hoặc container lỗi) | — | — | — | {elapsed} s | — |")
PY
}

ROWS=""
LOGS=""
SAMPLES=""
SAMPLE_DIR="$DEPLOY_DIR/shared/bench/image/$CONTENT_ID"
# Chỉ GPU0 (quyết định 15/11: GPU1 dành cho việc khác). Muốn đo GPU1 thì thêm image-factory-gpu1:lightning.
for spec in image-factory:none image-factory:lightning image-factory:lcm; do
  service="${spec%%:*}"
  mode="${spec#*:}"
  write_request
  start="$(date +%s)"
  container="bench-${service}-${mode}-$(cat /proc/sys/kernel/random/uuid)"
  status=0
  out="$(timeout "$TIMEOUT_S" docker compose --profile image --profile image-gpu1 run --rm --no-deps \
    --name "$container" -e IMAGE_WORKER_ID="bench-${service}-${mode}" \
    -e IMAGE_GENERATOR=sdxl -e IMAGE_SDXL_ACCEL="$mode" "$service" \
    python -u worker.py --packages /packages --once 2>&1)" || status=$?
  if [ "$status" -eq 124 ]; then
    docker rm -f "$container" >/dev/null 2>&1 || true
  fi
  elapsed=$(( $(date +%s) - start ))
  row="$(summary "$service" "$mode" "$elapsed" || echo "| $service | $mode | ❌ không đọc được kết quả | — | — | — | ${elapsed} s | — |")"
  ROWS="$ROWS$row"$'\n'
  LOGS="$LOGS### $service / $mode"$'\n'"$(printf '%s\n' "$out" | grep -v -i -E 'token|password|secret' | tail -n 15)"$'\n'
  if [[ "$row" == *"✅"* ]]; then
    temp_dir="$(mktemp -d)"
    if ops sh -c 'cd "$PACKAGES_ROOT/$1/assets" && tar -cf - ai-s1.png ai-s2.png ai-s3.png' sh "$CONTENT_ID" \
        | tar -xf - -C "$temp_dir"; then
      mkdir -p "$SAMPLE_DIR"
      for scene in s1 s2 s3; do
        target="$SAMPLE_DIR/$service-$mode-$scene.png"
        mv "$temp_dir/ai-$scene.png" "$target"
        SAMPLES="$SAMPLES- \`$target\`"$'\n'
      done
    else
      SAMPLES="$SAMPLES- ❌ Không chép được ảnh $service / $mode"$'\n'
    fi
    rm -rf "$temp_dir"
  fi
done
GPU_AFTER="$(GPU_LINE || true)"

echo "=====REPORT-BEGIN====="
cat <<EOF
### Đo tạo hình AI trên server (T045)

Bản đang chạy: \`$RELEASE\` · build image ${BUILD_S} s, image ${IMAGE_SIZE:-?} · model trong /models: ${MODELS_SIZE:-không đọc được} · mỗi lượt 3 hình 1080×1920, container không mạng, model mount chỉ đọc

| Service / GPU | Chế độ | Kết quả | Nạp model | Mỗi hình | VRAM đỉnh / giới hạn | Tổng lượt | Bản model |
|---|---|---|---|---|---|---|---|
${ROWS}
Ảnh mẫu trên server:
${SAMPLES:-Không có ảnh mẫu.}
GPU (chỉ số, đang dùng, tổng, tải) trước: ${GPU_BEFORE:-?}
GPU sau: ${GPU_AFTER:-?}

Giới hạn T045: tổng thời gian tạo hình của một video ≤ 15 phút (nạp model + số cảnh ai_image × thời gian mỗi hình).

<details><summary>Log container (15 dòng cuối mỗi lượt)</summary>

\`\`\`
${LOGS}
\`\`\`
</details>
EOF
echo "=====REPORT-END====="
