#!/usr/bin/env bash
# Kiểm tra giọng thật (VieNeu) trên server: một lượt giọng trên gói thử, đo thời gian và RAM.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <content_id> <timeout_s> <keep>`,
# nên không cần deploy trước.
#
# Luồng:
#   1. Kiểm tra ops và video-factory đang chạy, model mount chỉ đọc (không in đường dẫn host).
#   2. Ops tạo gói thử <content_id> từ templates/scene-script.example.yaml của bản đang chạy,
#      rồi ghi voice.request; worker đang chạy tự nhận (cùng đường với Dispatcher, không render).
#   3. Chờ voice.done/voice.failed, lấy mẫu RAM của container video-factory mỗi 2 giây.
#   4. In báo cáo Markdown (stdout) giữa hai dòng đánh dấu; xoá gói thử trừ khi keep=1.
# Không đọc settings.env hay file key, không in biến môi trường.
set -euo pipefail

CONTENT_ID="${1:?thiếu content_id}"
TIMEOUT_S="${2:-900}"
KEEP="${3:-0}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
MODEL_DIR_IN_CONTAINER="/opt/video-factory/models/vieneu"

[[ "$CONTENT_ID" =~ ^[a-z][a-z0-9]*-[0-9]{1,9}$ ]] || { echo "❌ content_id không hợp lệ"; exit 2; }
[[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || { echo "❌ timeout phải là số giây"; exit 2; }

cd "$DEPLOY_DIR/current/infra"
TEMPLATE="$DEPLOY_DIR/current/templates/scene-script.example.yaml"
[ -f "$TEMPLATE" ] || { echo "❌ Bản đang chạy không có templates/scene-script.example.yaml"; exit 1; }

dc() { docker compose --profile video "$@"; }
ops() { dc exec -T ops "$@"; }

OPS_ID="$(dc ps -q --status running ops)"
VF_ID="$(dc ps -q --status running video-factory)"
[ -n "$OPS_ID" ] || { echo "❌ Container ops không chạy"; exit 1; }
[ -n "$VF_ID" ] || { echo "❌ Container video-factory không chạy (cần profile video trong COMPOSE_PROFILES)"; exit 1; }

# Mount model: nguồn trên host chỉ dùng nội bộ, không in ra.
MODEL_SRC=""
MODEL_RW=""
read -r MODEL_SRC MODEL_RW < <(docker inspect -f \
  "{{range .Mounts}}{{if eq .Destination \"$MODEL_DIR_IN_CONTAINER\"}}{{.Source}} {{.RW}}{{end}}{{end}}" "$VF_ID") || true
if [ -z "$MODEL_SRC" ]; then
  MODEL_LINE="❌ không thấy mount tại \`$MODEL_DIR_IN_CONTAINER\`"
else
  size="$(du -sh "$MODEL_SRC" 2>/dev/null | cut -f1 || true)"
  [ "$MODEL_RW" = "false" ] && ro="chỉ đọc" || ro="**GHI ĐƯỢC** (sai cấu hình)"
  MODEL_LINE="mount \`$MODEL_DIR_IN_CONTAINER\`: $ro, dung lượng ${size:-không đọc được}"
fi

# Đơn vị của docker stats (MiB, GiB...) → MiB.
to_mib() {
  awk '{ v = $1; u = $1; gsub(/[0-9.]/, "", u); gsub(/[A-Za-z]/, "", v)
         m = 1; if (u == "B") m = 1 / 1048576; else if (u == "kB" || u == "KiB") m = 1 / 1024
         else if (u == "GiB" || u == "GB") m = 1024
         printf "%.0f", v * m }'
}
mem_mib() { docker stats --no-stream --format '{{.MemUsage}}' "$VF_ID" | to_mib; }

MARKER="$(mktemp)"
cleanup() {
  rm -f "$MARKER"
  if [ "$KEEP" != "1" ]; then
    # File giọng do user của worker sở hữu: xoá từ container video-factory.
    dc exec -T video-factory sh -c 'rm -rf "/packages/$1"' sh "$CONTENT_ID" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

ops sh -c 'test ! -e "$PACKAGES_ROOT/$1"' sh "$CONTENT_ID" \
  || { echo "❌ Gói $CONTENT_ID đã tồn tại; chọn content_id khác"; KEEP=1; exit 1; }

IDLE_MIB="$(mem_mib || echo 0)"
START_ISO="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
START="$(date +%s)"

# Thư mục gói dùng chung: group content ghi được + setgid, như Ops tạo gói thật.
ops sh -c 'umask 002 && d="$PACKAGES_ROOT/$1" && mkdir -m 2775 "$d" && cat > "$d/script.yaml"' \
  sh "$CONTENT_ID" <"$TEMPLATE"
ops sh -c 'umask 002 && printf "%s\n" "{\"version\": 1}" > "$PACKAGES_ROOT/$1/voice.request"' sh "$CONTENT_ID"

PEAK_MIB="$IDLE_MIB"
STATE="timeout"
while [ $(( $(date +%s) - START )) -lt "$TIMEOUT_S" ]; do
  now="$(mem_mib || echo 0)"
  [ "${now:-0}" -gt "$PEAK_MIB" ] && PEAK_MIB="$now"
  STATE="$(ops sh -c 'd="$PACKAGES_ROOT/$1"; if [ -e "$d/voice.done" ]; then echo done;
    elif [ -e "$d/voice.failed" ]; then echo failed; else echo pending; fi' sh "$CONTENT_ID")"
  [ "$STATE" = "pending" ] || break
  sleep 2
done
[ "$STATE" = "pending" ] && STATE="timeout"
ELAPSED=$(( $(date +%s) - START ))

WRITES="không kiểm tra được"
if [ -n "$MODEL_SRC" ] && [ -r "$MODEL_SRC" ] && [ -x "$MODEL_SRC" ]; then
  n="$(find "$MODEL_SRC" -newer "$MARKER" 2>/dev/null | wc -l || true)"
  [ "$n" = "0" ] && WRITES="không có file nào bị ghi" || WRITES="**$n mục mới hoặc bị sửa**"
fi

# Tóm tắt voice.json / voice.failed bằng Python của container ops.
DETAILS="$(ops python3 - "$CONTENT_ID" "$ELAPSED" <<'PY'
import json, os, sys
cid, elapsed = sys.argv[1], int(sys.argv[2])
d = os.path.join(os.environ.get("PACKAGES_ROOT", "/packages"), cid)
def load(name):
    try:
        with open(os.path.join(d, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
voice, failed = load("voice.json"), load("voice.failed")
if voice:
    n = len(voice.get("sentences") or [])
    total = float(voice.get("total_s") or 0)
    print(f"- Engine: `{voice.get('engine')}`, giọng: `{voice.get('voice')}`")
    print(f"- Số câu: {n}; tổng thời lượng giọng: {total:.1f} s")
    if n:
        print(f"- Thời gian tạo trung bình mỗi câu: {elapsed / n:.1f} s (gồm nạp model lần đầu nếu có)")
    if total:
        print(f"- Hệ số thời gian thực (thời gian tạo / thời lượng giọng): {elapsed / total:.2f}")
    print("- Thời lượng từng cảnh (giây): " + ", ".join(
        f"{k} {v}" for k, v in (voice.get("scene_durations") or {}).items()))
elif failed:
    print(f"- Lý do lỗi: `{failed.get('reason')}`")
    for item in (failed.get("errors") or [])[:5]:
        print(f"  - {str(item.get('message', item))[:300]}")
else:
    print("- Chưa có voice.json hay voice.failed")
PY
)" || DETAILS="- Không đọc được kết quả trong gói"

LOGS="$(dc logs --no-color --since "$START_ISO" video-factory 2>&1 | tail -n 40 || true)"

case "$STATE" in
  done) HEAD="✅ Lượt giọng xong" ;;
  failed) HEAD="❌ Lượt giọng lỗi" ;;
  *) HEAD="⏱️ Hết ${TIMEOUT_S} s mà worker chưa xong" ;;
esac

echo "=====REPORT-BEGIN====="
cat <<EOF
### Kiểm tra giọng VieNeu trên server: $HEAD

Bản đang chạy: \`$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)\` · gói thử \`$CONTENT_ID\` (kịch bản \`templates/scene-script.example.yaml\`)

- Model: $MODEL_LINE
- Ghi vào thư mục model trong lúc chạy: $WRITES
- Thời gian từ lúc ghi \`voice.request\` đến khi xong: ${ELAPSED} s
- RAM container video-factory: lúc chờ ${IDLE_MIB} MiB, đỉnh ${PEAK_MIB} MiB (lấy mẫu mỗi 2 s)
$DETAILS

<details><summary>Log worker (40 dòng cuối)</summary>

\`\`\`
$LOGS
\`\`\`
</details>
EOF
echo "=====REPORT-END====="

[ "$STATE" = "done" ]
