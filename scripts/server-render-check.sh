#!/usr/bin/env bash
# Kiểm tra dựng video thật trên server: chạy trọn dây chuyền giọng → motion → dựng cho gói thử
# của T028, để Giám đốc xem video thật (T044 chữ, T046 âm thanh, T047 nhịp) mà không cần luồng
# Telegram. Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ
# .github/workflows/server-check.yml) chép file này vào file tạm trên server rồi chạy
# `bash <file> <content_id> <timeout_s> <keep>`, nên không cần deploy trước.
#
# Luồng:
#   1. Kiểm tra ops và video-factory đang chạy.
#   2. Ops tạo gói thử <content_id> từ templates/scene-script.render-check.yaml của bản đang chạy.
#   3. Một lượt `ops python3 -` dùng đúng bước dựng của Dispatcher (services/ops/dispatcher.py,
#      VideoFactoryRenderStep): start() ghi voice.request ghim digest script.yaml, rồi poll
#      status() mỗi 3 giây. Bước này tự gọi vai trò LLM `motion` bằng model/key của Ops; thiếu
#      key/model thì dùng preset (D4) nên video vẫn xong. Script này không tự gọi mạng.
#   4. In báo cáo Markdown (stdout) giữa hai dòng đánh dấu: trạng thái, thời gian, kích thước và
#      thời lượng video, report.json (kit, audio, cảnh, warnings), 40 dòng log video-factory;
#      xoá gói thử trừ khi keep=1.
# Không đọc settings.env hay file key, không in biến môi trường; không chép gì ra khỏi server
# ngoài báo cáo.
set -euo pipefail

CONTENT_ID="${1:?thiếu content_id}"
TIMEOUT_S="${2:-900}"
KEEP="${3:-0}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"

[[ "$CONTENT_ID" =~ ^[a-z][a-z0-9]*-[0-9]{1,9}$ ]] || { echo "❌ content_id không hợp lệ"; exit 2; }
[[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || { echo "❌ timeout phải là số giây"; exit 2; }

cd "$DEPLOY_DIR/current/infra"
TEMPLATE="$DEPLOY_DIR/current/templates/scene-script.render-check.yaml"
[ -f "$TEMPLATE" ] || { echo "❌ Bản đang chạy không có templates/scene-script.render-check.yaml"; exit 1; }

dc() { docker compose --profile video "$@"; }
ops() { dc exec -T ops "$@"; }

OPS_ID="$(dc ps -q --status running ops)"
VF_ID="$(dc ps -q --status running video-factory)"
[ -n "$OPS_ID" ] || { echo "❌ Container ops không chạy"; exit 1; }
[ -n "$VF_ID" ] || { echo "❌ Container video-factory không chạy (cần profile video trong COMPOSE_PROFILES)"; exit 1; }

cleanup() {
  # Hết giờ mà worker còn dựng: không xoá (tránh đua với worker); báo cáo nói rõ gói còn lại.
  if [ "${STATE:-}" = "timeout" ]; then
    KEEP=1
  fi
  if [ "$KEEP" != "1" ]; then
    # File trong gói do user của worker sở hữu: xoá từ container video-factory.
    dc exec -T video-factory sh -c 'rm -rf "/packages/$1"' sh "$CONTENT_ID" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

ops sh -c 'test ! -e "$PACKAGES_ROOT/$1"' sh "$CONTENT_ID" \
  || { echo "❌ Gói $CONTENT_ID đã tồn tại; chọn content_id khác"; KEEP=1; exit 1; }

START_ISO="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# Thư mục gói dùng chung: group content ghi được + setgid, như Ops tạo gói thật.
ops sh -c 'umask 002 && d="$PACKAGES_ROOT/$1" && mkdir -m 2775 "$d" && cat > "$d/script.yaml"' \
  sh "$CONTENT_ID" <"$TEMPLATE"

# Bước dựng của Dispatcher chạy trong container ops: nó giữ nguyên thứ tự voice.request →
# (voice.done) composition.html + render.request → (render.done) video.mp4, nên kết quả ở đây
# đúng bằng video thật của dây chuyền, không phải bản mô phỏng.
OUT="$(ops python3 - "$CONTENT_ID" "$TIMEOUT_S" <<'PY'
import json, os, sys, time, traceback

CONTENT_ID, TIMEOUT_S = sys.argv[1], int(sys.argv[2])
POLL_S, MARKER = 3, "<!--state="
ROOT = os.environ.get("PACKAGES_ROOT") or "/packages"
VF_DIR = os.environ.get("VIDEO_FACTORY_DIR") or "/app/video-factory"
PACKAGE = os.path.join(ROOT, CONTENT_ID)
for base in (os.getcwd(), "/app"):  # /app là WORKDIR của image ops; giữ cả cwd để chạy được ngoài container
    if base not in sys.path:
        sys.path.insert(0, base)


def progress(text):
    print(text, file=sys.stderr, flush=True)


def finish(state, elapsed, lines):
    for line in lines:
        print(line)
    print(f"{MARKER}{state} elapsed={int(elapsed)}-->")


def fail(message, elapsed=0):
    finish("failed", elapsed, [f"- ❌ {message}"])
    sys.exit(0)


def load(name):
    try:
        with open(os.path.join(PACKAGE, name), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def report_lines():
    """Chi tiết lấy từ report.json của worker (không có key, không có biến môi trường)."""
    report = load("report.json")
    if not isinstance(report, dict):
        return ["- Chưa có `report.json` hợp lệ trong gói"]
    lines = []
    scenes = report.get("scenes") or []
    durations = report.get("durations") or {}
    if scenes:
        each = ", ".join(
            f"{item.get('id')} {float(item.get('duration_s') or 0):.1f} s" for item in scenes
        )
        lines.append(f"- Số cảnh: {len(scenes)} · thời lượng từng cảnh (giây): {each}")
    total = float(durations.get("total_s") or 0)
    planned = float(durations.get("planned_total_s") or 0)
    drift = float(durations.get("max_drift_s") or 0)
    tolerance = float(durations.get("tolerance_s") or 0)
    lines.append(
        f"- Tổng thời lượng theo report: {total:.1f} s"
        f" (kế hoạch {planned:.1f} s, lệch tối đa {drift:.1f} s, dung sai {tolerance:.1f} s)"
    )
    tts = report.get("tts") or {}
    if tts:
        lines.append(
            f"- Giọng: engine `{tts.get('engine')}`, `{tts.get('voice')}`,"
            f" lời đọc {float(tts.get('narration_s') or 0):.1f} s"
        )
    motion = report.get("motion") or {}
    if motion:
        model = str(motion.get("model") or "").strip()
        used = "preset (không gọi model)" if not model else f"`{model}`"
        preset_scenes = [str(item) for item in report.get("preset_scenes") or []]
        line = f"- Model motion: {used} · {int(motion.get('requests') or 0)} request"
        if preset_scenes:
            line += f" · cảnh dùng preset: {', '.join(preset_scenes)}"
        lines.append(line)
    assets = report.get("kit_assets") or []
    if assets:
        parts = []
        for item in assets[:12]:
            path = str(item.get("path") or "?")
            digest = str(item.get("shipped_sha256") or item.get("source_sha256") or "")
            license_name = str(item.get("license") or "")
            part = f"`{path}`"
            if digest:
                part += f" sha256:{digest.split(':', 1)[-1][:10]}"
            if license_name:
                part += f" ({license_name})"
            parts.append(part)
        more = "" if len(assets) <= 12 else f" · … ({len(assets)} tài nguyên)"
        lines.append("- Kit assets: " + " · ".join(parts) + more)
    else:
        lines.append("- Kit assets: không dùng tài nguyên kit nào")
    audio = report.get("audio") or {}
    files = audio.get("files") or []
    mixed = "đã trộn vào video" if audio.get("mixed") else "chưa trộn (dùng tiếng gốc)"
    if files:
        parts = []
        for item in files[:8]:
            kind = str(item.get("kind") or "?")
            name = str(item.get("file") or "?")
            license_name = str(item.get("license") or "")
            part = f"{kind} `{name}`"
            if license_name:
                part += f" ({license_name})"
            parts.append(part)
        more = "" if len(files) <= 8 else f" · … ({len(files)} file)"
        lines.append(f"- Audio: {mixed} · " + " · ".join(parts) + more)
    else:
        lines.append(f"- Audio: {mixed} · không có nhạc/hiệu ứng nào trong report")
    warnings = []
    for item in (report.get("gate") or {}).get("warnings") or []:
        text = str(item.get("message") or item.get("code") or item)
        warnings.append("gate: " + text[:200])
    for item in audio.get("warnings") or []:
        warnings.append("audio: " + str(item)[:200])
    static = report.get("static_check") or {}
    if static and not static.get("passed"):
        codes = [str(item.get("code") or "?") for item in static.get("findings") or []]
        warnings.append("static_check: " + ", ".join(codes[:5]))
    if warnings:
        lines.append("- Warnings: " + " · ".join(warnings[:6]))
    else:
        lines.append("- Warnings: không có")
    return lines


try:
    import package
    from dispatcher import VideoFactoryRenderStep
except Exception as exc:  # Ops thiếu module: báo rõ thay vì traceback
    fail(f"Ops không nạp được bước dựng ({type(exc).__name__}: {exc})")

try:
    script_hash = package.collect_file_hashes(ROOT, CONTENT_ID, ["script.yaml"])["script.yaml"]
except Exception as exc:
    fail(f"không tính được digest script.yaml ({type(exc).__name__})")
progress(f"digest script.yaml {script_hash[:19]}…")

step = VideoFactoryRenderStep(ROOT, video_factory_dir=VF_DIR, environ=os.environ)
started = time.monotonic()
try:
    token = step.start(CONTENT_ID, script_hash, time.time())
except Exception as exc:
    fail(f"không ghi được voice.request ({type(exc).__name__}: {exc})")
progress(f"đã ghi voice.request cho {CONTENT_ID}, token {token[:12]}…")

state, detail, reason = "pending", None, None
while True:
    try:
        status = step.status(CONTENT_ID, token)
    except Exception:  # status() đã bắt lỗi; đây chỉ là lưới an toàn
        progress(traceback.format_exc())
        fail("bước dựng lỗi khi đọc trạng thái")
    state, detail, reason = status.state, status.detail, status.reason
    progress(f"{int(time.monotonic() - started):4d} s  {state}" + (f" — {detail}" if detail else ""))
    if state in ("done", "failed"):
        break
    remaining = TIMEOUT_S - (time.monotonic() - started)
    if remaining <= 0:
        break
    time.sleep(min(POLL_S, remaining))
elapsed = time.monotonic() - started
if state not in ("done", "failed"):
    state = "timeout"

head = {
    "done": "✅ Dựng xong",
    "failed": "❌ Bước dựng báo lỗi",
    "timeout": f"⏱️ Hết {TIMEOUT_S} s mà chưa có render.done",
}[state]
lines = [f"- Trạng thái: {head}"]
if detail:
    lines.append(f"- Chi tiết: `{detail}`")
if reason:
    lines.append(f"- Mã lý do: `{reason}`")
video = os.path.join(PACKAGE, "video.mp4")
if os.path.isfile(video):
    lines.append(f"- Video trong container ops: `{video}` · {os.stat(video).st_size / 1048576:.1f} MiB")
else:
    lines.append(f"- Video trong container ops: chưa có `{video}`")
if state == "done":
    try:
        lines.extend(report_lines())
    except Exception as exc:  # report.json lạ không được biến video đã xong thành lỗi
        lines.append(f"- ⚠️ Không đọc được chi tiết report.json ({type(exc).__name__})")
finish(state, elapsed, lines)
PY
)" || OUT=""

STATE="$(printf '%s\n' "$OUT" | sed -n 's/.*<!--state=\([a-z]*\).*/\1/p' | tail -n 1)"
ELAPSED="$(printf '%s\n' "$OUT" | sed -n 's/.*<!--state=[a-z]* elapsed=\([0-9]*\)-->.*/\1/p' | tail -n 1)"
DETAILS="$(printf '%s\n' "$OUT" | sed '/^<!--state=/d')"
[ -n "$STATE" ] || STATE="failed"
[ -n "$ELAPSED" ] || ELAPSED="0"
[ -n "$DETAILS" ] || DETAILS="- ❌ Không đọc được kết quả từ container ops"

# Thời lượng video đo trong container video-factory (image có ffmpeg); thiếu ffprobe thì nói rõ.
DURATION="chưa có video.mp4 trong gói"
if dc exec -T video-factory sh -c 'test -f "/packages/$1/video.mp4"' sh "$CONTENT_ID" >/dev/null 2>&1; then
  if dc exec -T video-factory sh -c 'command -v ffprobe >/dev/null 2>&1'; then
    if raw="$(dc exec -T video-factory ffprobe -v error -show_entries format=duration \
      -of default=noprint_wrappers=1:nokey=1 "/packages/$CONTENT_ID/video.mp4" 2>&1)"; then
      DURATION="$(printf '%s' "$raw" | awk 'NR == 1 && $1 ~ /^[0-9.]+$/ { printf "%.1f s", $1 }')"
      [ -n "$DURATION" ] || DURATION="không đọc được số từ ffprobe"
    else
      DURATION="không đo được ($(printf '%s' "$raw" | tr '\n' ' ' | cut -c1-200))"
    fi
  else
    DURATION="không đo được (container video-factory không có ffprobe)"
  fi
fi

LOGS="$(dc logs --no-color --since "$START_ISO" video-factory 2>&1 | tail -n 40 || true)"

# Chẩn đoán mount của ops (chỉ tên thư mục bản phát hành, không in đường dẫn host đầy đủ):
# container cũ có thể còn mount thư mục kit của bản đã bị dọn.
MOUNT_REL="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/video-factory/kit"}}{{.Source}}{{end}}{{end}}' "$OPS_ID" 2>/dev/null \
  | sed -n 's#.*/releases/\([^/]*\)/.*#\1#p' | cut -c1-7)"
MOUNT_DESTS="$(docker inspect -f '{{range .Mounts}}{{.Destination}} {{end}}' "$OPS_ID" 2>/dev/null | tr ' ' '\n' | grep -E '^/app/' | tr '\n' ' ' || true)"
STARTED="$(docker inspect -f '{{.State.StartedAt}}' "$OPS_ID" 2>/dev/null | cut -c1-19 || true)"
CFG_KIT="$(dc config 2>/dev/null | grep -c 'video-factory/kit' || true)"
KIT_LS="$(ops sh -c 'ls /app/video-factory/kit/presets 2>&1 | head -n 8' || true)"
DIAG="- Mount kit của ops trỏ tới bản \`${MOUNT_REL:-không rõ}\`; bản đang chạy \`$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)\`
- Điểm mount /app/* của ops: ${MOUNT_DESTS:-không rõ}; ops khởi động lúc ${STARTED:-không rõ}; compose config có ${CFG_KIT} dòng chứa video-factory/kit
- \`ls /app/video-factory/kit/presets\` trong ops: $(printf '%s' "$KIT_LS" | tr '\n' ' ')"

case "$STATE" in
  done) HEAD="✅ Video thật dựng xong" ;;
  failed) HEAD="❌ Dựng video lỗi" ;;
  *) HEAD="⏱️ Hết ${TIMEOUT_S} s mà worker chưa ghi render.done" ;;
esac

if [ "$KEEP" = "1" ]; then
  KEPT="giữ lại trên server (chọn \`keep_package\`)"
  FETCH="Gói thử còn nguyên trong volume \`content-data\` trên server. Giám đốc tải video bằng
\`docker cp \"\$(docker compose --profile video ps -q video-factory):/packages/$CONTENT_ID/video.mp4\" .\`
(chạy trong thư mục \`infra\` của bản đang chạy trên server), hoặc
\`docker compose --profile video exec -T video-factory cat /packages/$CONTENT_ID/video.mp4 > video.mp4\`.
Chưa có bước upload tự động; xoá gói bằng
\`docker compose --profile video exec -T video-factory rm -rf /packages/$CONTENT_ID\`."
else
  if [ "$STATE" = "timeout" ]; then
    KEPT="**còn trên server** vì hết giờ khi worker có thể còn dựng; xoá tay khi xong"
  else
    KEPT="đã xoá khỏi server (chọn \`keep_package\` để giữ lại)"
  fi
  FETCH="Chọn \`keep_package\` ở lần chạy sau để giữ gói thử trên server và tải \`video.mp4\` về xem."
fi

echo "=====REPORT-BEGIN====="
cat <<EOF
### Kiểm tra dựng video thật trên server: $HEAD

- Bản đang chạy: \`$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)\` · gói thử \`$CONTENT_ID\` (kịch bản \`templates/scene-script.render-check.yaml\`)
- Video trên server: \`/packages/$CONTENT_ID/video.mp4\` trong container \`video-factory\`
- Thời gian từ lúc ghi \`voice.request\` đến lúc có kết quả: ${ELAPSED} s
- Thời lượng video (ffprobe): ${DURATION}

$DETAILS

- Gói thử: $KEPT
$DIAG
- Lấy video: $FETCH

<details><summary>Log worker (40 dòng cuối)</summary>

\`\`\`
$LOGS
\`\`\`
</details>
EOF
echo "=====REPORT-END====="

[ "$STATE" = "done" ]
