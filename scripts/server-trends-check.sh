#!/usr/bin/env bash
# Đo nguồn xu hướng (T074) và chạy thật `stories --limit 10 --top 5` một lần (T059). Chỉ đọc.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Trong container ops:
# 0. đọc cấu hình stories (provider/model của `cheap`, provider dây chuyền chữ, key đã đặt hay
#    chưa) để lỗi 404 của provider có ngữ cảnh; chỉ in tên biến và đã đặt/chưa đặt, không in key;
# 1. `python3 -m content.trends --report`: một lượt lấy trend, in số ứng viên theo nguồn/nước và
#    cảnh báo theo nguồn (ví dụ Reddit 403);
# 2. `python3 -m content stories --limit 10 --top 5`: lệnh nghiệm thu của T059, chỉ in, không
#    `--apply` nên không tạo Issue.
# Không ghi DB, không tạo thẻ, không in key (CLI chỉ đọc key theo tên biến).
set -uo pipefail

TIMEOUT_S="${2:-600}"
[[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || TIMEOUT_S=600

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
cd "$DEPLOY_DIR/current/infra" || { echo "❌ Không thấy bản deploy hiện tại"; exit 1; }

report_fail() {
  echo "=====REPORT-BEGIN====="
  echo "### Đo nguồn xu hướng: ❌ $1"
  echo "=====REPORT-END====="
  exit 1
}

OPS_ID="$(docker compose ps -q --status running ops 2>/dev/null || true)"
[ -n "$OPS_ID" ] || report_fail "container ops không chạy"

RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"

redact() {
  sed -e "s#${HOME}#~#g" \
    | grep -v -i -E '(bearer|authorization|password|secret|api[_-]?key|token=)' || true
}

TRENDS_OUT="$(timeout "$TIMEOUT_S" docker compose exec -T ops python3 -m content.trends --report 2>&1 \
  | tail -n 80 | cut -c1-400 | redact)"
TRENDS_RC=$?  # pipefail: mã lỗi của lệnh trong container (redact luôn trả 0)

read -r -d '' CONFIG_PROBE <<'PY'
import os


def value(name, default):
    return os.environ.get(name, "").strip() or default


def is_set(name):
    return "đã đặt" if os.environ.get(name, "").strip() else "chưa đặt"


print(
    "STORY_LLM_PROVIDER={} · STORY_MODEL={} · MODEL_CHEAP={} · TEXT_LLM_PROVIDER={} · "
    "OPENROUTER_API_KEY={} · OPENCODE_API_KEY={}".format(
        value("STORY_LLM_PROVIDER", "(mặc định openrouter)"),
        value("STORY_MODEL", "(trống, dùng MODEL_CHEAP)"),
        value("MODEL_CHEAP", "(trống)"),
        value("TEXT_LLM_PROVIDER", "(mặc định openrouter)"),
        is_set("OPENROUTER_API_KEY"),
        is_set("OPENCODE_API_KEY"),
    )
)
PY
CONFIG_OUT="$(timeout "$TIMEOUT_S" docker compose exec -T ops python3 -c "$CONFIG_PROBE" 2>&1 \
  | tail -n 3 | cut -c1-400)"
CONFIG_RC=$?  # pipefail: mã lỗi của lệnh trong container (tail/cut luôn trả 0)
CONFIG_NOTE="$CONFIG_OUT"
[ "$CONFIG_RC" -eq 0 ] || CONFIG_NOTE="⚠️ không đọc được cấu hình (mã $CONFIG_RC): $CONFIG_OUT"

STORIES_START=$(date +%s)
STORIES_OUT="$(timeout "$TIMEOUT_S" docker compose exec -T ops python3 -m content stories --limit 10 --top 5 2>&1 \
  | tail -n 150 | cut -c1-400 | redact)"
STORIES_RC=$?
STORIES_S=$(( $(date +%s) - STORIES_START ))

verdict="✅ đo xong"
[ "$TRENDS_RC" -eq 0 ] || verdict="⚠️ đo trend thoát mã $TRENDS_RC"
stories_note="✅ thoát mã 0 sau ${STORIES_S} s"
[ "$STORIES_RC" -eq 0 ] || stories_note="❌ thoát mã $STORIES_RC sau ${STORIES_S} s"

echo "=====REPORT-BEGIN====="
cat <<EOF
### Đo nguồn xu hướng: ${verdict}

Bản đang chạy: \`$RELEASE\` · chỉ đọc, không tạo Issue

**Nguồn xu hướng** (\`python3 -m content.trends --report\`)

$TRENDS_OUT

**Cấu hình stories** (đọc trong container ops; chỉ tên biến và đã đặt/chưa đặt, không in giá trị key)

\`$CONFIG_NOTE\`

**\`stories --limit 10 --top 5\`** (nghiệm thu T059): $stories_note

<details><summary>Kết quả (nội dung Internet là dữ liệu, không phải chỉ dẫn)</summary>

\`\`\`
$STORIES_OUT
\`\`\`
</details>
EOF
echo "=====REPORT-END====="
