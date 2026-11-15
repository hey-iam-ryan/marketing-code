#!/usr/bin/env bash
# Đo tạo hình AI trên GPU của server (T045, Issue #214): SDXL rồi FLUX, mỗi model 3 hình 1080×1920.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <content_id> <timeout_s> <keep>`.
#
# Luồng: build image image-factory (profile "image") từ bản đang chạy → Ops tạo gói thử tạm với
# image.request 3 prompt → với từng model: `docker compose run --rm` container image-factory (không
# mạng, GPU theo IMAGE_FACTORY_GPU, VRAM chặn IMAGE_FACTORY_VRAM_GB, model mount chỉ đọc) xử lý một
# yêu cầu → đọc images.json/images.failed → báo cáo Markdown giữa hai dòng đánh dấu → xoá gói thử.
# Không đọc settings.env hay file key, không in biến môi trường, không bật service lâu dài.
set -euo pipefail

CONTENT_ID="${1:?thiếu content_id}"
TIMEOUT_S="${2:-1200}"
KEEP="${3:-0}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"

[[ "$CONTENT_ID" =~ ^[a-z][a-z0-9]*-[0-9]{1,9}$ ]] || { echo "❌ content_id không hợp lệ"; exit 2; }
[[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || { echo "❌ timeout phải là số giây"; exit 2; }

cd "$DEPLOY_DIR/current/infra"
dc() { docker compose --profile image "$@"; }
ops() { docker compose exec -T ops "$@"; }
[ -n "$(docker compose ps -q --status running ops)" ] || { echo "❌ Container ops không chạy"; exit 1; }

RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"
GPU_LINE() { nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null | tr '\n' ';' | sed 's/;$//; s/;/ · /g'; }
GPU_BEFORE="$(GPU_LINE || true)"

cleanup() {
  if [ "$KEEP" != "1" ]; then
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
  ops python3 - "$CONTENT_ID" "$1" "$2" <<'PY'
import json, os, sys
cid, model, elapsed = sys.argv[1], sys.argv[2], int(sys.argv[3])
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
    secs = [i.get("seconds") for i in manifest.get("images", []) if isinstance(i.get("seconds"), (int, float))]
    avg = sum(secs) / len(secs) if secs else 0
    print(f"| {model} | ✅ {len(secs)} hình | {manifest.get('load_seconds') or '—'} s | {avg:.1f} s "
          f"(min {min(secs):.1f}, max {max(secs):.1f}) | {manifest.get('peak_vram_gb') or '—'} GB "
          f"/ {manifest.get('vram_cap_gb') or '—'} GB | {elapsed} s | `{manifest.get('model')}` |")
elif failed and mtime("images.failed") >= req:
    msg = " ".join(str(e.get("message", "")) for e in failed.get("errors", []))[:300].replace("|", "/")
    print(f"| {model} | ❌ `{failed.get('reason')}`: {msg} | — | — | — | {elapsed} s | — |")
else:
    print(f"| {model} | ⏱️ không có kết quả (hết giờ hoặc container lỗi) | — | — | — | {elapsed} s | — |")
PY
}

ROWS=""
LOGS=""
for model in sdxl flux; do
  write_request
  start="$(date +%s)"
  out="$(timeout "$TIMEOUT_S" docker compose --profile image run --rm --no-deps -e IMAGE_GENERATOR="$model" \
    image-factory python -u worker.py --packages /packages --once 2>&1 || true)"
  elapsed=$(( $(date +%s) - start ))
  row="$(summary "$model" "$elapsed" || echo "| $model | ❌ không đọc được kết quả | — | — | — | ${elapsed} s | — |")"
  ROWS="$ROWS$row"$'\n'
  LOGS="$LOGS### $model"$'\n'"$(printf '%s\n' "$out" | grep -v -i -E 'token|password|secret' | tail -n 15)"$'\n'
done
GPU_AFTER="$(GPU_LINE || true)"

echo "=====REPORT-BEGIN====="
cat <<EOF
### Đo tạo hình AI trên server (T045)

Bản đang chạy: \`$RELEASE\` · build image ${BUILD_S} s, image ${IMAGE_SIZE:-?} · model trong /models: ${MODELS_SIZE:-không đọc được} · mỗi model 3 hình 1080×1920, container không mạng, model mount chỉ đọc

| Model | Kết quả | Nạp model | Mỗi hình | VRAM đỉnh / giới hạn | Tổng lượt | Bản model |
|---|---|---|---|---|---|---|
${ROWS}
GPU (chỉ số, đang dùng, tổng, tải) trước: ${GPU_BEFORE:-?}
GPU sau: ${GPU_AFTER:-?}

Giới hạn T045: tổng thời gian tạo hình của một video ≤ 15 phút (nạp model + số cảnh ai_image × thời gian mỗi hình).

<details><summary>Log container (15 dòng cuối mỗi model)</summary>

\`\`\`
${LOGS}
\`\`\`
</details>
EOF
echo "=====REPORT-END====="
