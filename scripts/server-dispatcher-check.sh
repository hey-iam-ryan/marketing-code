#!/usr/bin/env bash
# Chẩn đoán vì sao Dispatcher không nhận thẻ nội dung `tt:ready`. Chỉ đọc.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Thu thập: trạng thái container ops, cấu hình Dispatcher không bí mật (repo, interval; token chỉ
# báo có/không và loại), các dòng log có chữ Dispatcher (gộp theo nội dung), một lượt đọc thẻ Ready
# qua đúng code của Dispatcher (GitHubCardSource) với lỗi đã làm sạch, một lượt gọi API GitHub
# trực tiếp (chỉ mã HTTP, thông điệp của GitHub và header quyền), và `python3 -m ops_status`.
# Không đổi gì trên server, không ghi Issue, không in giá trị token hay biến môi trường khác.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
cd "$DEPLOY_DIR/current/infra" || { echo "❌ Không thấy bản deploy hiện tại"; exit 1; }

report_fail() {
  echo "=====REPORT-BEGIN====="
  echo "### Chẩn đoán Dispatcher: ❌ $1"
  echo "=====REPORT-END====="
  exit 1
}

OPS_ID="$(docker compose ps -q --status running ops 2>/dev/null || true)"
[ -n "$OPS_ID" ] || report_fail "container ops không chạy"

redact() {
  # Bỏ home của user deploy khỏi đường dẫn; bỏ dòng có dấu hiệu bí mật (trừ dòng báo cáo của probe).
  sed -e "s#${HOME}#~#g" \
    | grep -v -i -E '(bearer|authorization|password|secret|api[_-]?key)' \
    | sed -E 's#(gh[pousr]_|github_pat_)[A-Za-z0-9_]{10,}#[token]#g' || true
}

RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"
STARTED="$(docker inspect -f '{{.State.StartedAt}}' "$OPS_ID" 2>/dev/null | cut -c1-19)"
HEALTH="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}không có healthcheck{{end}}' "$OPS_ID" 2>/dev/null)"

# Probe chạy trong container ops với đúng env của Dispatcher. Chỉ in mã HTTP, đếm thẻ và lỗi đã
# làm sạch; token chỉ báo có/không và loại (tiền tố công khai), không bao giờ in giá trị.
read -r -d '' PROBE <<'PY'
import json, os, urllib.error, urllib.request

def out(key, value):
    print(f"{key}: {value}")

env = os.environ
token = env.get("PLANNER_GITHUB_TOKEN", "").strip()
repo = env.get("DISPATCHER_GITHUB_REPO", "").strip() or "(trống)"
kind = "không có"
if token:
    kind = ("fine-grained" if token.startswith("github_pat_")
            else "classic" if token.startswith("ghp_") else "khác")
out("DISPATCHER_ENABLED", env.get("DISPATCHER_ENABLED", "") or "(trống)")
out("DISPATCHER_GITHUB_REPO", repo)
out("DISPATCHER_INTERVAL_SECONDS", env.get("DISPATCHER_INTERVAL_SECONDS", "") or "(mặc định)")
out("APPROVAL_ENABLED", env.get("APPROVAL_ENABLED", "") or "(trống)")
out("PLANNER_GITHUB_TOKEN", f"{'có' if token else 'KHÔNG CÓ'} (loại: {kind})")

# 1) Đúng đường đọc của Dispatcher.
try:
    import dispatcher
    from content.http import default_transport
    source = dispatcher.GitHubCardSource(default_transport(), repo=repo, token=token)
    cards = source.ready_cards()
    nums = ", ".join(f"#{c.number}" for c in cards) or "không có"
    out("ready_cards", f"OK, {len(cards)} thẻ nội dung tt:ready ({nums})")
except Exception as exc:  # noqa: BLE001 - báo lỗi đã làm sạch, không traceback
    if "dispatcher" in globals():
        out("ready_cards", f"LỖI {dispatcher._error_text(exc)}")
    else:  # import hỏng: tên module không phải bí mật
        out("ready_cards", f"LỖI {type(exc).__name__}: {str(exc)[:160]}")

# 2) Gọi API trực tiếp để thấy mã HTTP và quyền GitHub yêu cầu.
def call(path):
    req = urllib.request.Request(
        "https://api.github.com" + path,
        headers={"Authorization": "Bearer " + token,
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "marketing-ops-server-check"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read(2_000_000) or b"null")
            return resp.status, resp.headers, body, ""
    except urllib.error.HTTPError as err:
        msg = ""
        try:
            msg = str(json.loads(err.read(20_000) or b"{}").get("message", ""))[:160]
        except Exception:  # noqa: BLE001
            pass
        return err.code, err.headers, None, msg
    except Exception as exc:  # noqa: BLE001
        return None, {}, None, type(exc).__name__

if token and "/" in repo:
    for label, path in (("GET repo", f"/repos/{repo}"),
                        ("GET issues tt:ready", f"/repos/{repo}/issues?state=open&labels=tt:ready&per_page=50")):
        status, headers, body, msg = call(path)
        detail = msg
        if isinstance(body, list):
            content = [i.get("number") for i in body
                       if "pull_request" not in i
                       and any(l.get("name") == "loai:noi-dung" for l in i.get("labels", []))]
            detail = f"{len(body)} Issue tt:ready, nội dung: {content}"
        elif isinstance(body, dict):
            detail = f"full_name={body.get('full_name')} private={body.get('private')}"
        perms = headers.get("X-Accepted-GitHub-Permissions", "") if headers else ""
        remaining = headers.get("X-RateLimit-Remaining", "") if headers else ""
        out(label, f"HTTP {status} · {detail}"
            + (f" · quyền cần: {perms}" if perms else "")
            + (f" · rate còn: {remaining}" if remaining else ""))
else:
    out("GitHub API", "bỏ qua (thiếu token hoặc repo)")
PY

PROBE_OUT="$(docker compose exec -T ops python3 -c "$PROBE" 2>&1 | tail -n 20 | cut -c1-400 | redact)"
STATUS_OUT="$(docker compose exec -T ops python3 -m ops_status 2>&1 | tail -n 70 | cut -c1-300 | redact)"
LOGS="$(docker compose logs --no-color --since 24h ops 2>&1 \
  | grep -i 'dispatcher' | sed -E 's/^[^|]*\| *//' | cut -c1-240 \
  | sort | uniq -c | sort -rn | head -n 20 | redact)"
LAST_LOGS="$(docker compose logs --no-color --since 24h ops 2>&1 \
  | grep -i 'dispatcher' | tail -n 10 | cut -c1-300 | redact)"

verdict="❓ xem chi tiết"
if printf '%s' "$PROBE_OUT" | grep -q '^ready_cards: OK'; then
  verdict="✅ Dispatcher đọc được thẻ Ready"
elif printf '%s' "$PROBE_OUT" | grep -q '^ready_cards: LỖI'; then
  verdict="❌ Dispatcher không đọc được thẻ Ready"
fi
if printf '%s' "$LOGS" | grep -q 'Dispatcher tắt'; then
  verdict="$verdict · ⚠️ log có dòng \"Dispatcher tắt\""
fi

echo "=====REPORT-BEGIN====="
cat <<EOF
### Chẩn đoán Dispatcher: ${verdict}

Bản đang chạy: \`$RELEASE\` · container ops chạy từ $STARTED · health: $HEALTH

**Cấu hình và lượt đọc thử** (token không in giá trị)
\`\`\`
$PROBE_OUT
\`\`\`

**Log 24 giờ có chữ Dispatcher, gộp theo nội dung** (số lần · dòng)
\`\`\`
${LOGS:-không có dòng nào}
\`\`\`

<details><summary>\`python3 -m ops_status\`</summary>

\`\`\`
$STATUS_OUT
\`\`\`
</details>

<details><summary>10 dòng log Dispatcher cuối</summary>

\`\`\`
${LAST_LOGS:-không có dòng nào}
\`\`\`
</details>
EOF
echo "=====REPORT-END====="
