#!/usr/bin/env bash
# So sánh mù prompt writer của bản đang chạy (OLD) với prompt của mã nguồn lần chạy workflow
# (NEW) trên các brief nội dung thật (T074, Issue #374).
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Workflow tải brief từ thân Issue `loai:noi-dung` vào AB_BRIEFS_DIR (mỗi Issue một tệp
# brief-<số>.yaml, tối đa 5) và đưa bản checkout của lần chạy vào AB_REPO_DIR. Script chép brief
# và `services/ops/content/*.py` của bản checkout vào /tmp/prompt-ab-<tag>/new/content/ trong
# container ops, rồi chạy `python3 -m content.run_text` hai lần cho mỗi brief: OLD cwd /app,
# NEW cwd <tmp>/new với PYTHONPATH=/app. Cùng tham số --repo-root /app, --bible
# /app/templates/channel-bible.vn.md, --json; mỗi lượt --out riêng trong thư mục tạm nên không
# ghi vào kho gói thật.
#
# Báo cáo Markdown in giữa hai dòng đánh dấu: mỗi brief xếp ngẫu nhiên OLD/NEW thành Script A/B
# (seed = tag + số Issue nên chạy lại cho cùng thứ tự), in tiêu đề, hook và toàn bộ lời kể từng
# cảnh của bản nháp; đáp án và số liệu cổng nằm trong <details>. Thư mục tạm luôn được xoá;
# `keep` không dùng vì báo cáo đã có đủ lời kể và không cần giữ gói nháp.
set -euo pipefail

TAG="${1:?thiếu tag}"
TIMEOUT_S="${2:-900}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
BRIEFS_DIR="${AB_BRIEFS_DIR:-}"
REPO_DIR="${AB_REPO_DIR:-$PWD}"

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
cd "$DEPLOY_DIR/current/infra"
ops() { docker compose exec -T ops "$@"; }
[ -n "$(docker compose ps -q --status running ops)" ] || { echo "❌ Container ops không chạy"; exit 1; }
RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"

WORK="/tmp/prompt-ab-$TAG"
cleanup() { ops rm -rf "$WORK" >/dev/null 2>&1 || true; }
trap cleanup EXIT

ops sh -c 'rm -rf "$1" && mkdir -p "$1/new/content" "$1/out"' sh "$WORK"
for f in "$REPO_DIR"/services/ops/content/*.py; do
  [ -e "$f" ] || { echo "❌ Không có services/ops/content/*.py trong $REPO_DIR"; exit 1; }
  ops sh -c 'cat > "$1"' sh "$WORK/new/content/${f##*/}" <"$f"
done
for f in "$BRIEFS_DIR"/brief-*.yaml; do
  [ -e "$f" ] || continue
  ops sh -c 'cat > "$1"' sh "$WORK/${f##*/}" <"$f"
done

set +e
REPORT="$(ops python3 - "$WORK" "$TIMEOUT_S" "$TAG" "$RELEASE" <<'PY'
import json
import os
import random
import subprocess
import sys
import time

work, total_timeout, tag, release = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
per_run = max(60, total_timeout // 10)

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


def content_id_of(path):
    import yaml

    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    value = data.get("content_id")
    return str(value) if value else ""


def load_draft(package_dir):
    import yaml

    try:
        with open(os.path.join(package_dir, "script.yaml"), encoding="utf-8") as handle:
            doc = yaml.safe_load(handle)
    except Exception:
        return None
    return doc if isinstance(doc, dict) else None


def run(kind, card, out_dir, cwd, env):
    started = time.monotonic()
    cmd = [
        "python3", "-m", "content.run_text", "--card", card,
        "--repo-root", "/app", "--bible", "/app/templates/channel-bible.vn.md",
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
new_env["PYTHONPATH"] = "/app"

names = sorted(n for n in os.listdir(work) if n.startswith("brief-") and n.endswith(".yaml"))
if not names:
    print("### So sánh mù prompt writer trên server (A/B): ❌ không có brief trong thư mục tạm")
    sys.exit(1)
sections, rows, problems = [], [], 0
for index, name in enumerate(names, start=1):
    issue = name[len("brief-"):-len(".yaml")]
    card = os.path.join(work, name)
    content_id = content_id_of(card)
    out_dirs = {"old": os.path.join(work, "out", issue, "old"),
                "new": os.path.join(work, "out", issue, "new")}
    runs = {
        "old": run("old", card, out_dirs["old"], "/app", old_env),
        "new": run("new", card, out_dirs["new"], os.path.join(work, "new"), new_env),
    }
    for kind, details in runs.items():
        if not content_id:
            content_id = str(details["result"].get("content_id") or "")
        package_dir = details["result"].get("package_dir") or (
            os.path.join(out_dirs[kind], content_id) if content_id else ""
        )
        details["draft"] = load_draft(package_dir) if package_dir else None

    # Cùng tag và số Issue thì thứ tự A/B lặp lại được, không phụ thuộc brief khác.
    order = ["old", "new"]
    random.Random(f"{tag}:{issue}").shuffle(order)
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
        title = " ".join(str(video.get("title") or "—").split())
        hook = " ".join(str(video.get("hook") or "—").split())
        sections.append(f"- **Tiêu đề:** {title}")
        sections.append(f"- **Hook:** {hook}")
        sections.append("- **Lời kể:**")
        scenes = draft.get("scenes") or []
        if not scenes:
            sections.append("  1. —")
        for number, scene in enumerate(scenes, start=1):
            narration = scene.get("narration") if isinstance(scene, dict) else None
            sections.append(f"  {number}. {' '.join(str(narration or '—').split())}")

    for kind in ("old", "new"):
        details = runs[kind]
        result = details["result"]
        guard = result.get("brand_guard") or {}
        score = guard.get("score")
        score_text = f"{score}/5" if isinstance(score, (int, float)) else "—"
        attempts = result.get("writer_attempts")
        requests = result.get("requests") or {}
        requests_text = ", ".join(f"{key} {value}" for key, value in requests.items()) or "—"
        rows.append(
            f"| {index} (#{issue}) | {letter[kind]} | {'OLD' if kind == 'old' else 'NEW'} "
            f"| {code_text(details['code'])} | {score_text} "
            f"| {attempts if attempts is not None else '—'} | {requests_text} "
            f"| {details['elapsed']:.0f} s |"
        )

brief_list = ", ".join(f"#{n[len('brief-'):-len('.yaml')]}" for n in names)
print(f"### So sánh mù prompt writer trên server (A/B): {len(names)} brief")
print()
print(f"OLD: bản đang chạy `{release}` · NEW: mã nguồn của lần chạy workflow này · brief: "
      f"{brief_list} · model và key của Ops trên server · gói nháp ghi vào thư mục tạm, đã xoá")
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
  REPORT="### So sánh mù prompt writer trên server (A/B): ❌ trình chạy trong container ops bị lỗi"
fi

echo "=====REPORT-BEGIN====="
printf '%s\n' "$REPORT"
echo "=====REPORT-END====="

exit "$RC"
