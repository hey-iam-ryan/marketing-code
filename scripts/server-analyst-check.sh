#!/usr/bin/env bash
# Số liệu nền của video đã đăng (T079). Chỉ đọc.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Trong container ops, mở các DB SQLite ở chế độ chỉ đọc (`mode=ro`):
# - hàng đợi đăng (`jobs`): số job theo tài khoản và trạng thái, danh sách job đã `sent`;
# - Analyst (`ANALYST_DB`): mỗi video đã đăng và snapshot mới nhất theo từng mốc (24h, 72h, 7d,
#   28d): views, tỉ lệ xem trung bình, thời lượng xem trung bình, trạng thái thu;
# - 5 lượt `collect` gần nhất.
# Không gọi API, không ghi DB, không in token hay giá trị biến môi trường khác ngoài đường dẫn DB
# và công tắc bật/tắt.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
cd "$DEPLOY_DIR/current/infra" || { echo "❌ Không thấy bản deploy hiện tại"; exit 1; }

report_fail() {
  echo "=====REPORT-BEGIN====="
  echo "### Số liệu nền Analyst: ❌ $1"
  echo "=====REPORT-END====="
  exit 1
}

OPS_ID="$(docker compose ps -q --status running ops 2>/dev/null || true)"
[ -n "$OPS_ID" ] || report_fail "container ops không chạy"

RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"

read -r -d '' PROBE <<'PY'
import os
import sqlite3
import time
from datetime import datetime, timezone

env = os.environ
CHECKPOINTS = ("24h", "72h", "7d", "28d")


def ts(value):
    if value is None:
        return "—"
    return datetime.fromtimestamp(float(value), timezone.utc).strftime("%Y-%m-%d %H:%M")


def open_ro(path):
    if not path or not os.path.isfile(path):
        return None
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


def queue_paths():
    paths = {}
    for key in ("APPROVAL_TARGET_QUEUES", "ANALYST_QUEUES", "OPS_REPORT_QUEUES"):
        for item in env.get(key, "").split(","):
            name, sep, path = item.strip().partition("=")
            if sep and os.path.isabs(path.strip()):
                paths.setdefault(path.strip(), name.strip())
    return paths


def fmt(value, digits=1):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def reason_text(s_status, a_status, s_reason, a_reason):
    """Chỉ hiện lý do khi trạng thái tương ứng là unavailable; DB cũ không có cột thì trống."""
    parts = []
    if s_status == "unavailable" and s_reason:
        parts.append(str(s_reason))
    if a_status == "unavailable" and a_reason:
        parts.append(str(a_reason))
    return "; ".join(parts).replace("|", "/")[:200] or "—"


print(f"ANALYST_ENABLED: {env.get('ANALYST_ENABLED', '') or '(trống)'}")
print(f"ANALYST_DB: {env.get('ANALYST_DB', '') or '(trống)'}")
print(f"Giờ server (UTC): {ts(time.time())}")
print()

print("## Hàng đợi đăng")
for path, name in sorted(queue_paths().items()):
    try:
        db = open_ro(path)
        if db is None:
            print(f"- {name} ({path}): không có file")
            continue
        rows = db.execute(
            "SELECT account, state, COUNT(*) FROM jobs GROUP BY account, state ORDER BY account, state"
        ).fetchall()
        counts = ", ".join(f"{a}/{s}={n}" for a, s, n in rows) or "trống"
        print(f"- {name} ({path}): {counts}")
        for content_id, account, remote_id, updated in db.execute(
            "SELECT content_id, account, remote_id, updated_at FROM jobs WHERE state = 'sent' "
            "ORDER BY updated_at"
        ):
            print(f"  sent {content_id} → {account} {remote_id or '—'} lúc {ts(updated)}")
        db.close()
    except sqlite3.Error as exc:
        print(f"- {name} ({path}): LỖI {type(exc).__name__}: {str(exc)[:120]}")
print()

print("## Analyst")
try:
    db = open_ro(env.get("ANALYST_DB", "").strip())
    if db is None:
        print("Không có DB Analyst (chưa bật hoặc chưa thu lần nào).")
    else:
        videos = db.execute(
            "SELECT platform, video_id, account, title, published_at FROM videos ORDER BY published_at"
        ).fetchall()
        print(f"Số video: {len(videos)}")
        snapshot_columns = {
            str(row[1]) for row in db.execute("PRAGMA table_info(snapshots)")
        }
        reason_columns = (
            "statistics_reason, analytics_reason"
            if {"statistics_reason", "analytics_reason"} <= snapshot_columns
            else "NULL AS statistics_reason, NULL AS analytics_reason"
        )
        print("| Đăng (UTC) | Nền tảng | Video | Tiêu đề | Mốc | Views | % xem TB | Giây xem TB | Thống kê/Analytics | Lý do |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for platform, video_id, account, title, published in videos:
            snaps = {
                row[0]: row[1:]
                for row in db.execute(
                    "SELECT checkpoint, views, avg_view_percentage, avg_view_duration, "
                    "statistics_status, analytics_status, "
                    + reason_columns
                    + " FROM snapshots WHERE platform = ? AND video_id = ?",
                    (platform, video_id),
                )
            }
            label = (title or "").replace("|", "/")[:50]
            if not snaps:
                print(f"| {ts(published)} | {platform} | {video_id} | {label} | chưa có | — | — | — | — | — |")
            for checkpoint in CHECKPOINTS:
                if checkpoint not in snaps:
                    continue
                views, pct, dur, s_status, a_status, s_reason, a_reason = snaps[checkpoint]
                print(
                    f"| {ts(published)} | {platform} | {video_id} | {label} | {checkpoint} | {fmt(views)} | "
                    f"{fmt(pct)} | {fmt(dur, 0)} | {s_status}/{a_status} | "
                    f"{reason_text(s_status, a_status, s_reason, a_reason)} |"
                )
        print()
        print("5 lượt collect gần nhất:")
        for ran_at, status, detail in db.execute(
            "SELECT ran_at, status, detail FROM collector_runs ORDER BY ran_at DESC LIMIT 5"
        ):
            print(f"- {ts(ran_at)} {status} {(detail or '')[:160]}")
        db.close()
except sqlite3.Error as exc:
    print(f"LỖI {type(exc).__name__}: {str(exc)[:160]}")
PY

redact() {
  sed -e "s#${HOME}#~#g" \
    | grep -v -i -E '(bearer|authorization|password|secret|api[_-]?key|token)' || true
}

PROBE_OUT="$(docker compose exec -T ops python3 -c "$PROBE" 2>&1 | tail -n 200 | cut -c1-400 | redact)"

verdict="❓ xem chi tiết"
if printf '%s' "$PROBE_OUT" | grep -q '^Số video: '; then
  verdict="✅ $(printf '%s' "$PROBE_OUT" | grep -m1 '^Số video: ')"
elif printf '%s' "$PROBE_OUT" | grep -q '^Không có DB Analyst'; then
  verdict="⚠️ chưa có DB Analyst"
fi

echo "=====REPORT-BEGIN====="
cat <<EOF
### Số liệu nền Analyst: ${verdict}

Bản đang chạy: \`$RELEASE\` · chỉ đọc, DB mở với \`mode=ro\`

$PROBE_OUT
EOF
echo "=====REPORT-END====="
