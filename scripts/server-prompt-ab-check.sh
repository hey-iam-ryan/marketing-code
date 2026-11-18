#!/usr/bin/env bash
# So sánh mù prompt writer của bản đang chạy (OLD) với prompt của mã nguồn lần chạy workflow
# (NEW) trên các brief nội dung thật (Issue #374).
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Cô lập (bắt buộc): KHÔNG chạy mã của bản checkout trong container `ops` đang phục vụ production.
# Script lấy image của container ops đang chạy rồi chạy CẢ OLD và NEW trong MỘT container dùng một
# lần (`docker run --rm`, không `exec`), dưới đúng uid/gid của người chạy để thư mục tạm vẫn dọn
# được. Container chỉ thấy:
#   - thư mục dữ liệu của lượt chạy, mount tại /work: brief, mã `services/ops/content/*.py` (bỏ
#     test_*.py) của bản checkout, bản sao Channel Bible của ref (nếu có) và thư mục `--out`;
#     không có env-file hay bản dump env;
#   - ba tệp CHỈ ĐỌC mà `run_text` cần từ /app, lấy từ release đang chạy vì chúng nằm ngoài build
#     context của image: `scripts/scene_script.py`, `scripts/brand_guard.py`,
#     `templates/channel-bible.vn.md` (bible của OLD, và của cả NEW khi ref không có tệp này).
# Không mount /packages, /data hay bất kỳ volume production nào. Môi trường chỉ gồm
# TEXT_LLM_PROVIDER, MODEL_WRITER_VN, MODEL_REVIEWER, TEXT_LLM_MAX_REQUESTS (nếu có) và đúng key
# của provider mà `services/ops/content/llm.py` dùng (OPENROUTER_API_KEY hoặc OPENCODE_API_KEY).
# Giá trị đọc từ env của container ops, không in ra; chỉ ghi vào env-file quyền 600 trong thư mục
# tạm, và bản dump env thô bị xoá trước khi container chạy. Không có token GitHub, YouTube,
# Telegram hay Facebook.
#
# NEW==OLD: nếu mọi .py production trong `services/ops/content` của bản checkout giống từng byte
# với tệp cùng tên trong `/app/content` của image thì dừng với thông báo
# "ref has the same prompts as the deployed release; run it on the prompt branch".
#
# Workflow tải brief từ thân Issue `loai:noi-dung` vào AB_BRIEFS_DIR (mỗi Issue một tệp
# brief-<số>.yaml, tối đa 5) và đưa bản checkout của lần chạy vào AB_REPO_DIR. Issue không đọc
# được, thiếu label hoặc thiếu khối yaml brief bị bỏ qua kèm cảnh báo trong báo cáo; chỉ dừng khi
# không còn brief nào. Mỗi brief chạy `python3 -m content.run_text` hai lần: OLD cwd /app, NEW cwd
# <tmp>/new với PYTHONPATH=/app. Cùng tham số --repo-root /app, --json; mỗi lượt --out riêng trong
# thư mục tạm nên không ghi vào kho gói thật. OLD giữ --bible /app/templates/channel-bible.vn.md
# của release đang chạy; NEW dùng --bible <tmp>/new/channel-bible.vn.md, bản sao
# templates/channel-bible.vn.md của ref, để thử đúng nội dung của lần chạy workflow. Ref không có
# tệp đó thì NEW quay về bible của release (đường dẫn --bible của OLD). Bản nháp chỉ đọc từ
# <tmp>/out/<issue>/<old|new>/<content_id>/script.yaml, không đọc /packages.
#
# Báo cáo Markdown in giữa hai dòng đánh dấu: mỗi brief xếp ngẫu nhiên OLD/NEW thành Script A/B
# bằng random.SystemRandom (không lặp lại được), in tiêu đề, hook và toàn bộ lời kể từng cảnh của
# bản nháp; đáp án và số liệu cổng nằm trong <details>. Header ghi mỗi bên dùng bible nào (của
# release đang chạy hay của ref, và trường hợp ref thiếu tệp), không hé ánh xạ A/B. Mọi văn bản do
# model sinh được escape '<', '>' và chuỗi đánh dấu báo cáo, mỗi dòng bị cắt ngắn. Thư mục tạm luôn
# được xoá; `keep` không dùng vì báo cáo đã có đủ lời kể và không cần giữ gói nháp.
set -euo pipefail

TAG="${1:?thiếu tag}"
TIMEOUT_S="${2:-900}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
BRIEFS_DIR="${AB_BRIEFS_DIR:-}"
REPO_DIR="${AB_REPO_DIR:-$PWD}"
WARNINGS_FILE="${AB_WARNINGS_FILE:-}"

[[ "$TAG" =~ ^[a-z][a-z0-9-]*$ ]] || { echo "❌ tag không hợp lệ"; exit 2; }
[[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || { echo "❌ timeout phải là số giây"; exit 2; }

# Hai thư mục workflow truyền qua env: tuyệt đối, không '.', '..', '//' hay '/' ở cuối.
require_abs_dir() {
  local name="$1" dir="${2:-}" part
  [ -n "$dir" ] || { echo "❌ Thiếu $name"; exit 2; }
  [[ "$dir" =~ ^/[A-Za-z0-9._/-]+$ ]] \
    || { echo "❌ $name phải là đường dẫn tuyệt đối không chứa ký tự lạ: $dir"; exit 2; }
  case "$dir" in
    */) echo "❌ $name không được kết thúc bằng '/': $dir"; exit 2 ;;
  esac
  local IFS='/'
  # shellcheck disable=SC2086  # cố ý tách theo '/' để bắt từng thành phần rỗng, '.', '..'
  for part in ${dir#/}; do
    case "$part" in
      ''|.|..) echo "❌ $name không được chứa '//', '.' hay '..': $dir"; exit 2 ;;
    esac
  done
}
require_abs_dir AB_BRIEFS_DIR "$BRIEFS_DIR"
require_abs_dir AB_REPO_DIR "$REPO_DIR"
if [ -n "$WARNINGS_FILE" ]; then
  require_abs_dir AB_WARNINGS_FILE "$WARNINGS_FILE"
  [ -f "$WARNINGS_FILE" ] || { echo "❌ Không thấy tệp cảnh báo brief: $WARNINGS_FILE"; exit 2; }
fi
[ -d "$BRIEFS_DIR" ] || { echo "❌ Không thấy thư mục brief: $BRIEFS_DIR"; exit 2; }
[ -f "$REPO_DIR/services/ops/content/text_pipeline.py" ] \
  || { echo "❌ AB_REPO_DIR không có services/ops/content/text_pipeline.py: $REPO_DIR"; exit 2; }

# Brief do workflow đặt tên brief-<số Issue>.yaml và giới hạn 64 KB; kiểm trước khi gọi docker.
BRIEF_COUNT=0
for f in "$BRIEFS_DIR"/brief-*.yaml; do
  [ -e "$f" ] || continue
  name="${f##*/}"
  [[ "$name" =~ ^brief-[0-9]+\.yaml$ ]] \
    || { echo "❌ Tên brief phải là brief-<số Issue>.yaml: $name"; exit 2; }
  size="$(wc -c <"$f")"
  [ "$size" -le 65536 ] || { echo "❌ $name dài quá 64 KB"; exit 2; }
  BRIEF_COUNT=$((BRIEF_COUNT + 1))
  [ "$BRIEF_COUNT" -le 5 ] || { echo "❌ Tối đa 5 brief cho prompt-ab"; exit 2; }
done
[ "$BRIEF_COUNT" -ge 1 ] \
  || { echo "❌ Không có tệp brief-<số Issue>.yaml trong $BRIEFS_DIR"; exit 2; }

[ -d "$DEPLOY_DIR/current/infra" ] \
  || { echo "❌ Không thấy bản deploy hiện tại: $DEPLOY_DIR/current/infra"; exit 1; }
for rel in scripts/scene_script.py scripts/brand_guard.py templates/channel-bible.vn.md; do
  [ -f "$DEPLOY_DIR/current/$rel" ] \
    || { echo "❌ Thiếu $rel trong release hiện tại: $DEPLOY_DIR/current"; exit 1; }
done
cd "$DEPLOY_DIR/current/infra"
OPS_ID="$(docker compose ps -q --status running ops)"
[ -n "$OPS_ID" ] || { echo "❌ Container ops không chạy"; exit 1; }
OPS_IMAGE="$(docker inspect -f '{{.Image}}' "$OPS_ID")" \
  || { echo "❌ Không đọc được image của container ops"; exit 1; }
[ -n "$OPS_IMAGE" ] || { echo "❌ Container ops không có image"; exit 1; }

# Tên release OLD: lấy từ label compose của container đang chạy (đường dẫn release), sau đó tới
# label revision của image; không có thì ghi "unknown" thay vì đoán.
read_release() {
  local id="$1" dir rev resolved
  dir="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$id" 2>/dev/null || true)"
  if [[ "$dir" =~ /releases/([A-Za-z0-9._-]+) ]]; then
    printf '%s' "${BASH_REMATCH[1]:0:7}"
    return 0
  fi
  if [[ "$dir" == */current/infra ]]; then
    resolved="$(readlink -f "$DEPLOY_DIR/current" 2>/dev/null || true)"
    if [ -n "$resolved" ]; then
      printf '%s' "$(basename "$resolved" | cut -c1-7)"
      return 0
    fi
  fi
  rev="$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$OPS_IMAGE" 2>/dev/null || true)"
  case "$rev" in
    ''|'<no value>'|unknown) ;;
    *) printf '%s' "${rev:0:7}"; return 0 ;;
  esac
  printf 'unknown'
}
RELEASE="$(read_release "$OPS_ID")"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/prompt-ab-$TAG.XXXXXX")"
RUN_DIR="$WORK/run"
CONTAINER="prompt-ab-$TAG-$$"
cleanup() {
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# Chỉ RUN_DIR được mount vào container; env-file và bản dump env nằm ngoài thư mục này.
mkdir -p "$RUN_DIR/briefs" "$RUN_DIR/new/content"

NEW_COUNT=0
for f in "$REPO_DIR"/services/ops/content/*.py; do
  [ -e "$f" ] || continue
  case "${f##*/}" in
    test_*.py) continue ;;
  esac
  cp "$f" "$RUN_DIR/new/content/${f##*/}"
  NEW_COUNT=$((NEW_COUNT + 1))
done
[ "$NEW_COUNT" -ge 1 ] || { echo "❌ Không có services/ops/content/*.py trong $REPO_DIR"; exit 1; }

# Bible của NEW: bản của ref, chép cạnh mã mới để container đọc tại /work/new. Ref không có tệp
# thì NEW dùng bible của release đang chạy như OLD; chế độ này được ghi vào header báo cáo.
BIBLE_MODE="deployed"
if [ -f "$REPO_DIR/templates/channel-bible.vn.md" ]; then
  cp "$REPO_DIR/templates/channel-bible.vn.md" "$RUN_DIR/new/channel-bible.vn.md"
  BIBLE_MODE="ref"
fi

for f in "$BRIEFS_DIR"/brief-*.yaml; do
  [ -e "$f" ] || continue
  cp "$f" "$RUN_DIR/briefs/${f##*/}"
done

if [ -n "$WARNINGS_FILE" ]; then
  size="$(wc -c <"$WARNINGS_FILE")"
  [ "$size" -le 8192 ] || { echo "❌ Tệp cảnh báo brief dài quá 8 KB"; exit 2; }
  cp "$WARNINGS_FILE" "$RUN_DIR/warnings.md"
fi

# NEW==OLD: so từng byte từng tệp .py với content của image đang chạy. Chỉ đọc từ container ops,
# không chạy mã. Image có thừa tệp .py cũng tính là khác.
docker cp "$OPS_ID:/app/content" "$WORK/image-content" >/dev/null 2>&1 \
  || { echo "❌ Không đọc được /app/content từ container ops"; exit 1; }
SAME=1
NEW_FILES=0
for f in "$RUN_DIR"/new/content/*.py; do
  NEW_FILES=$((NEW_FILES + 1))
  image_file="$WORK/image-content/${f##*/}"
  if [ ! -f "$image_file" ] || ! cmp -s "$f" "$image_file"; then
    SAME=0
  fi
done
IMAGE_FILES=0
for f in "$WORK"/image-content/*.py; do
  [ -e "$f" ] || continue
  IMAGE_FILES=$((IMAGE_FILES + 1))
done
if [ "$SAME" -eq 1 ] && [ "$IMAGE_FILES" -eq "$NEW_FILES" ]; then
  echo "❌ ref has the same prompts as the deployed release; run it on the prompt branch"
  exit 1
fi

# Env cho dây chuyền chữ: đọc từ container ops nhưng không in giá trị nào. Chỉ ghi đúng các biến
# provider dây chuyền chữ cần vào env-file 600; token của GitHub/YouTube/Telegram/Facebook không
# bao giờ được chép sang.
ENV_RAW="$WORK/ops-env.raw"
ENV_FILE="$WORK/env"
(umask 077; docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$OPS_ID" >"$ENV_RAW") \
  || { echo "❌ Không đọc được env của container ops"; exit 1; }
chmod 600 "$ENV_RAW"
(umask 077; : >"$ENV_FILE")
chmod 600 "$ENV_FILE"

ops_env_value() {
  local name="$1" line
  while IFS= read -r line; do
    case "$line" in
      "$name="*) printf '%s' "${line#*=}"; return 0 ;;
    esac
  done <"$ENV_RAW"
  return 1
}

PROVIDER="$(ops_env_value TEXT_LLM_PROVIDER || true)"
[ -n "$PROVIDER" ] || PROVIDER="openrouter"
case "$PROVIDER" in
  openrouter) KEY_ENV="OPENROUTER_API_KEY" ;;
  opencode-go) KEY_ENV="OPENCODE_API_KEY" ;;
  *) echo "❌ TEXT_LLM_PROVIDER không hợp lệ trong container ops"; exit 1 ;;
esac
printf 'TEXT_LLM_PROVIDER=%s\n' "$PROVIDER" >>"$ENV_FILE"
for name in MODEL_WRITER_VN MODEL_REVIEWER TEXT_LLM_MAX_REQUESTS "$KEY_ENV"; do
  value="$(ops_env_value "$name" || true)"
  case "$value" in
    *$'\n'*) echo "❌ Biến $name chứa ký tự xuống dòng; không ghi env-file"; exit 1 ;;
  esac
  printf '%s=%s\n' "$name" "$value" >>"$ENV_FILE"
done
# Bản dump env thô (có mọi token của Ops) không được tồn tại lúc container chạy.
rm -f "$ENV_RAW"

set +e
REPORT="$(timeout "$((TIMEOUT_S + 120))" docker run --rm -i --name "$CONTAINER" \
  --user "$(id -u):$(id -g)" \
  --cap-drop ALL --security-opt no-new-privileges:true \
  -v "$RUN_DIR:/work" \
  -v "$DEPLOY_DIR/current/scripts/scene_script.py:/app/scripts/scene_script.py:ro" \
  -v "$DEPLOY_DIR/current/scripts/brand_guard.py:/app/scripts/brand_guard.py:ro" \
  -v "$DEPLOY_DIR/current/templates/channel-bible.vn.md:/app/templates/channel-bible.vn.md:ro" \
  --env-file "$ENV_FILE" \
  "$OPS_IMAGE" python3 - "$TIMEOUT_S" "$RELEASE" "$BIBLE_MODE" <<'PY'
import json
import os
import random
import re
import subprocess
import sys
import time

import yaml

work = os.environ.get("PROMPT_AB_WORK") or "/work"
app_root = os.environ.get("PROMPT_AB_APP_ROOT") or "/app"
total_timeout, release, bible_mode = int(sys.argv[1]), sys.argv[2], sys.argv[3]
# OLD luôn dùng bible của release đang chạy; NEW dùng bản sao bible của ref trong thư mục tạm,
# hoặc quay về bible của release khi ref không có tệp (BIBLE_MODE="deployed").
DEPLOYED_BIBLE = os.path.join(app_root, "templates", "channel-bible.vn.md")
BIBLES = {
    "old": DEPLOYED_BIBLE,
    "new": os.path.join(work, "new", "channel-bible.vn.md")
    if bible_mode == "ref" else DEPLOYED_BIBLE,
}
MARKERS = ("=====REPORT-BEGIN=====", "=====REPORT-END=====")
CONTENT_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[0-9]{1,9}$", re.ASCII)
TITLE_LIMIT = 300
NARRATION_LIMIT = 500

CODES = {
    0: "đạt",
    1: "lỗi model/đọc ghi",
    2: "lỗi cấu hình",
    3: "hết hạn mức",
    4: "kịch bản không qua cổng",
    5: "dưới ngưỡng, cần Giám đốc",
    -1: "hết thời gian",
}


def code_text(code):
    if code == -1:
        return f"hết thời gian (quá {per_run} s)"
    return f"{code} ({CODES.get(code, 'mã lạ')})"


def safe_text(value, limit):
    """Escape văn bản model để không đóng <details> hay cắt dấu báo cáo; cắt ngắn mỗi dòng."""
    raw = "—" if value is None or value == "" else str(value)
    text = " ".join(raw.split())
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for marker in MARKERS:
        text = text.replace(marker, "===== REPORT =====")
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def load_warnings():
    path = os.path.join(work, "warnings.md")
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return []
    cleaned = [safe_text(line.strip(), 300) for line in lines if line.strip()]
    return cleaned[:10]


def content_id_of(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    value = data.get("content_id")
    return str(value) if value else ""


def load_draft(out_dir, content_id):
    """Chỉ đọc script.yaml trong thư mục --out của lượt chạy, không đọc /packages."""
    if not CONTENT_ID_RE.fullmatch(content_id or ""):
        return None
    base = os.path.realpath(out_dir)
    target = os.path.realpath(os.path.join(base, content_id, "script.yaml"))
    if os.path.commonpath([base, target]) != base:
        return None
    try:
        with open(target, encoding="utf-8") as handle:
            doc = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError):
        return None
    return doc if isinstance(doc, dict) else None


def run(kind, card, out_dir, cwd, env):
    started = time.monotonic()
    cmd = [
        "python3", "-m", "content.run_text", "--card", card,
        "--repo-root", app_root,
        "--bible", BIBLES[kind],
        "--out", out_dir, "--json",
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=per_run,
        )
        code, stdout = proc.returncode, proc.stdout
    except subprocess.TimeoutExpired:
        code, stdout = -1, ""
    try:
        result = json.loads(stdout)
    except ValueError:
        result = {}
    if not isinstance(result, dict):
        result = {}
    return {"kind": kind, "code": code, "elapsed": time.monotonic() - started,
            "result": result, "draft": None}


old_env = dict(os.environ)
new_env = dict(os.environ)
new_env["PYTHONPATH"] = app_root

brief_dir = os.path.join(work, "briefs")
names = sorted(n for n in os.listdir(brief_dir) if n.startswith("brief-") and n.endswith(".yaml"))
# Chia ngân sách theo số lượt thật (2 lượt mỗi brief), không cố định 10 lượt.
per_run = max(60, total_timeout // max(2, 2 * len(names)))
if not names:
    print("### So sánh mù prompt writer trên server (A/B): ❌ không có brief trong thư mục tạm")
    sys.exit(1)
sections, rows, problems = [], [], 0
for index, name in enumerate(names, start=1):
    issue = name[len("brief-"):-len(".yaml")]
    card = os.path.join(brief_dir, name)
    content_id = content_id_of(card)
    out_dirs = {"old": os.path.join(work, "out", issue, "old"),
                "new": os.path.join(work, "out", issue, "new")}
    runs = {
        "old": run("old", card, out_dirs["old"], app_root, old_env),
        "new": run("new", card, out_dirs["new"], os.path.join(work, "new"), new_env),
    }
    for kind, details in runs.items():
        if not content_id:
            content_id = str(details["result"].get("content_id") or "")
        details["draft"] = load_draft(out_dirs[kind], content_id)

    # Không lặp lại được: mỗi lần chạy xếp A/B mới nên người chấm không đoán được OLD/NEW.
    order = ["old", "new"]
    random.SystemRandom().shuffle(order)
    letter = {order[0]: "A", order[1]: "B"}

    if sections:
        sections.append("")
    sections.append(f"#### Brief {index} — Issue #{issue}")
    for kind in order:
        details = runs[kind]
        draft = details["draft"]
        sections.append("")
        sections.append(f"**Script {letter[kind]}**")
        if draft is None:
            problems += 1
            sections.append(f"_Không có kịch bản: {code_text(details['code'])}._")
            continue
        video = draft.get("video") or {}
        title = safe_text(video.get("title") or "—", TITLE_LIMIT)
        hook = safe_text(video.get("hook") or "—", TITLE_LIMIT)
        sections.append(f"- **Tiêu đề:** {title}")
        sections.append(f"- **Hook:** {hook}")
        sections.append("- **Lời kể:**")
        scenes = draft.get("scenes") or []
        if not scenes:
            sections.append("  1. —")
        for number, scene in enumerate(scenes, start=1):
            narration = scene.get("narration") if isinstance(scene, dict) else None
            sections.append(f"  {number}. {safe_text(narration or '—', NARRATION_LIMIT)}")

    for kind in ("old", "new"):
        details = runs[kind]
        result = details["result"]
        guard = result.get("brand_guard") or {}
        score = guard.get("score")
        score_text = f"{score}/5" if isinstance(score, (int, float)) else "—"
        attempts = result.get("writer_attempts")
        requests = result.get("requests") or {}
        requests_text = ", ".join(
            f"{safe_text(key, 40)} {safe_text(value, 20)}" for key, value in requests.items()
        ) or "—"
        rows.append(
            f"| {index} (#{issue}) | {letter[kind]} | {'OLD' if kind == 'old' else 'NEW'} "
            f"| {code_text(details['code'])} | {score_text} "
            f"| {safe_text(attempts, 40)} | {requests_text} "
            f"| {details['elapsed']:.0f} s |"
        )

brief_list = ", ".join(f"#{n[len('brief-'):-len('.yaml')]}" for n in names)
bible_note = (
    "bible: OLD dùng bản của release đang chạy, NEW dùng templates/channel-bible.vn.md của ref"
    if bible_mode == "ref" else
    "bible: OLD và NEW cùng dùng bản của release đang chạy vì ref không có "
    "templates/channel-bible.vn.md"
)
print(f"### So sánh mù prompt writer trên server (A/B): {len(names)} brief")
print()
print(f"OLD: bản đang chạy `{safe_text(release, 40)}` · NEW: mã nguồn của lần chạy workflow này · "
      f"{bible_note} · brief: {brief_list} · model và key của Ops trên server · mỗi lượt chạy "
      "trong container dùng một lần, gói nháp ghi vào thư mục tạm, đã xoá")
warnings = load_warnings()
if warnings:
    print()
    print("**Brief bị bỏ qua:**")
    for line in warnings:
        print(f"- {line}")
print()
print("**Cách chấm:** Với mỗi brief, chọn A hoặc B (kịch bản Shorts tốt hơn); "
      "NEW thắng nếu được chọn ở ít nhất 3/5.")
print()
print("\n".join(sections))
print()
print("<details><summary>Answer key and gate stats (open only after scoring)</summary>")
print()
print("| Brief | Script | Là | Mã thoát | Brand Guard | Lần viết | Request | Thời gian |")
print("|---|---|---|---|---|---|---|---|")
print("\n".join(rows))
print()
print("</details>")
sys.exit(1 if problems else 0)
PY
)"
RC=$?
set -e

if [ -z "$REPORT" ]; then
  REPORT="### So sánh mù prompt writer trên server (A/B): ❌ không chạy được container dùng một lần"
fi

echo "=====REPORT-BEGIN====="
printf '%s\n' "$REPORT"
echo "=====REPORT-END====="

exit "$RC"
