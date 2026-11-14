#!/usr/bin/env bash
# Chấm Brand Guard thật trên server cho 3 brief thử của T027 (Issue #82).
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Luồng: chép brief-1..3.yaml của bản đang chạy (plans/261113-1654-t027-test-scripts/) vào /tmp
# của container ops → chạy dây chuyền chữ thật (`python -m content.run_text`, model và key của Ops)
# cho từng brief, gói ghi vào thư mục tạm, KHÔNG vào kho gói → in báo cáo Markdown giữa hai dòng
# đánh dấu → xoá thư mục tạm. Mỗi brief tối đa ~8 lượt model (writer-vn + reviewer).
# Không đọc settings.env hay file key, không in biến môi trường.
set -euo pipefail

TAG="${1:?thiếu tag}"
TIMEOUT_S="${2:-900}"
DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
BRIEF_DIR_REL="plans/261113-1654-t027-test-scripts"

[[ "$TAG" =~ ^[a-z][a-z0-9-]*$ ]] || { echo "❌ tag không hợp lệ"; exit 2; }
[[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || { echo "❌ timeout phải là số giây"; exit 2; }

cd "$DEPLOY_DIR/current/infra"
BRIEF_DIR="$DEPLOY_DIR/current/$BRIEF_DIR_REL"
for n in 1 2 3; do
  [ -f "$BRIEF_DIR/brief-$n.yaml" ] || { echo "❌ Bản đang chạy thiếu $BRIEF_DIR_REL/brief-$n.yaml"; exit 1; }
done

ops() { docker compose exec -T ops "$@"; }
[ -n "$(docker compose ps -q --status running ops)" ] || { echo "❌ Container ops không chạy"; exit 1; }

WORK="/tmp/brand-guard-$TAG"
cleanup() { ops rm -rf "$WORK" >/dev/null 2>&1 || true; }
trap cleanup EXIT

ops sh -c 'rm -rf "$1" && mkdir -p "$1/out"' sh "$WORK"
for n in 1 2 3; do
  ops sh -c 'cat > "$1"' sh "$WORK/brief-$n.yaml" <"$BRIEF_DIR/brief-$n.yaml"
done

REPORT="$(ops python3 - "$WORK" "$TIMEOUT_S" "$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)" <<'PY'
import json, subprocess, sys, time
work, total_timeout, release = sys.argv[1], int(sys.argv[2]), sys.argv[3]
per_brief = max(60, total_timeout // 3)
codes = {0: "đạt", 1: "lỗi model/đọc ghi", 2: "lỗi cấu hình", 3: "hết hạn mức", 4: "kịch bản không qua cổng",
         5: "dưới ngưỡng, cần Giám đốc"}
rows, details, passed = [], [], 0
for n in (1, 2, 3):
    started = time.monotonic()
    cmd = ["python3", "-m", "content.run_text", "--card", f"{work}/brief-{n}.yaml",
           "--repo-root", "/app", "--bible", "/app/templates/channel-bible.vn.md",
           "--out", f"{work}/out", "--json"]
    try:
        proc = subprocess.run(cmd, cwd="/app", capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=per_brief)
        code, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        code, out, err = -1, "", f"quá {per_brief} s"
    elapsed = time.monotonic() - started
    try:
        result = json.loads(out)
    except ValueError:
        result = {}
    guard = result.get("brand_guard") or {}
    score = guard.get("score")
    ok = isinstance(score, (int, float)) and bool(guard.get("passed"))
    passed += ok
    requests = result.get("requests") or {}
    req_text = ", ".join(f"{k} {v}" for k, v in requests.items()) or "—"
    state = "hết thời gian" if code == -1 else codes.get(code, f"mã {code}")
    rows.append(f"| {n} | `{result.get('content_id', '—')}` | {score if score is not None else '—'}/5 "
                f"| {'✅' if ok else '❌'} {state} | {result.get('writer_attempts', '—')} | {req_text} | {elapsed:.0f} s |")
    reasons = guard.get("reasons") or []
    if reasons or (code not in (0, 5) and err):
        lines = [f"- {str(r)[:300]}" for r in reasons[:6]]
        if code not in (0, 5) and err:
            lines.append("```\n" + err.strip()[-800:] + "\n```")
        details.append(f"**Brief {n}**\n" + "\n".join(lines))

verdict = "✅ Đạt" if passed >= 2 else "❌ Chưa đạt"
print(f"### Chấm Brand Guard thật trên server (T027): {verdict} — {passed}/3 gói ≥ ngưỡng")
print()
print(f"Bản đang chạy: `{release}` · brief `plans/261113-1654-t027-test-scripts/brief-1..3.yaml` · "
      "model và key của Ops trên server · gói ghi vào thư mục tạm, đã xoá")
print()
print("| Brief | content_id | Điểm | Kết quả | Lần viết | Request | Thời gian |")
print("|---|---|---|---|---|---|---|")
print("\n".join(rows))
print()
print("Tiêu chí T027: Brand Guard ≥ 4 cho ít nhất 2/3 gói.")
if details:
    print()
    print("<details><summary>Nhận xét Brand Guard và lỗi</summary>")
    print()
    print("\n\n".join(details))
    print()
    print("</details>")
print(f"<!--passed={passed}-->")
PY
)" || REPORT="### Chấm Brand Guard thật trên server (T027): ❌ trình chạy trong container ops bị lỗi"

echo "=====REPORT-BEGIN====="
printf '%s\n' "$REPORT"
echo "=====REPORT-END====="

[[ "$REPORT" == *"<!--passed=2-->"* || "$REPORT" == *"<!--passed=3-->"* ]]
