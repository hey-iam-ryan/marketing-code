#!/usr/bin/env bash
# Kiểm thử scripts/server-analyst-check.sh bằng stub docker và thư mục tạm.
# Chạy thật probe python3 trên DB SQLite giả: lý do `unavailable` hiện trong bảng, hàng `ok`
# không hiện lý do, và DB schema cũ (chưa có cột lý do) vẫn đọc được với lý do `—`.
# Không cần Docker daemon, không vào server, không đọc secrets.
# Dùng: bash scripts/test-server-analyst-check.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/server-analyst-check.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

check() { if eval "$2"; then PASS=$((PASS + 1)); else FAIL=$((FAIL + 1)); echo "FAIL: $1"; fi; }
report_of() { awk '/^=====REPORT-BEGIN=====$/{p=1; next} /^=====REPORT-END=====$/{p=0} p' "$1"; }

[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/server-analyst-check.sh"; exit 1; }

# --- stub docker: chạy thật probe python3 -c với môi trường của test -----------------------
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
mode=""
for arg in "$@"; do
  case "$arg" in
    ps|exec) mode="$arg" ;;
  esac
done
case "$mode" in
  ps) printf 'ops-id\n' ;;
  exec)
    while [ "$#" -gt 0 ] && [ "$1" != "python3" ]; do shift; done
    shift || true
    exec python3 "$@"
    ;;
esac
exit 0
STUB
chmod +x "$STUB_BIN/docker"

# Bản "đang chạy" giả: script chỉ cần cd vào infra/.
DEPLOY="$TMP/deploy"
mkdir -p "$DEPLOY/rel-20260101-1200/infra"
ln -s "$DEPLOY/rel-20260101-1200" "$DEPLOY/current"
export DEPLOY_DIR="$DEPLOY" PATH="$STUB_BIN:$PATH"

NOW=1800000000

python3 - "$TMP/new.db" "$NOW" <<'PY'
import sqlite3
import sys

path, now = sys.argv[1], float(sys.argv[2])
db = sqlite3.connect(path)
db.executescript(
    """
    CREATE TABLE videos (
        platform TEXT NOT NULL, video_id TEXT NOT NULL, account TEXT NOT NULL,
        title TEXT, published_at REAL NOT NULL, PRIMARY KEY (platform, video_id)
    ) WITHOUT ROWID;
    CREATE TABLE snapshots (
        platform TEXT NOT NULL, video_id TEXT NOT NULL, checkpoint TEXT NOT NULL,
        captured_at REAL NOT NULL, views INTEGER, likes INTEGER, comments INTEGER,
        minutes_watched REAL, avg_view_duration REAL, avg_view_percentage REAL,
        subscribers_gained INTEGER, ctr REAL, revenue REAL,
        statistics_status TEXT NOT NULL, analytics_status TEXT NOT NULL,
        ctr_status TEXT NOT NULL DEFAULT 'unavailable',
        revenue_status TEXT NOT NULL DEFAULT 'unavailable',
        statistics_reason TEXT, analytics_reason TEXT,
        PRIMARY KEY (platform, video_id, checkpoint)
    ) WITHOUT ROWID;
    CREATE TABLE collector_runs (
        ran_at REAL PRIMARY KEY, status TEXT NOT NULL, detail TEXT
    ) WITHOUT ROWID;
    """
)
db.executemany(
    "INSERT INTO videos VALUES ('youtube', ?, 'youtube-main', ?, ?)",
    [("vid-bad", "Video lỗi", now), ("vid-ok", "Video tốt", now)],
)
db.execute(
    "INSERT INTO snapshots (platform, video_id, checkpoint, captured_at,"
    " statistics_status, analytics_status, statistics_reason, analytics_reason)"
    " VALUES ('youtube', 'vid-bad', '24h', ?, 'unavailable', 'unavailable', ?, ?)",
    (
        now,
        "statistics: HTTP 403 forbidden",
        "analytics: HTTP 403 insufficientPermissions",
    ),
)
db.execute(
    "INSERT INTO snapshots (platform, video_id, checkpoint, captured_at, views,"
    " avg_view_percentage, avg_view_duration, statistics_status, analytics_status,"
    " statistics_reason) VALUES ('youtube', 'vid-ok', '24h', ?, 100, 40.0, 30.0,"
    " 'ok', 'ok', 'should-not-show')",
    (now,),
)
db.commit()
db.close()
PY

python3 - "$TMP/old.db" "$NOW" <<'PY'
import sqlite3
import sys

path, now = sys.argv[1], float(sys.argv[2])
db = sqlite3.connect(path)
db.executescript(
    """
    CREATE TABLE videos (
        platform TEXT NOT NULL, video_id TEXT NOT NULL, account TEXT NOT NULL,
        title TEXT, published_at REAL NOT NULL, PRIMARY KEY (platform, video_id)
    ) WITHOUT ROWID;
    CREATE TABLE snapshots (
        platform TEXT NOT NULL, video_id TEXT NOT NULL, checkpoint TEXT NOT NULL,
        captured_at REAL NOT NULL, views INTEGER, likes INTEGER, comments INTEGER,
        minutes_watched REAL, avg_view_duration REAL, avg_view_percentage REAL,
        subscribers_gained INTEGER, ctr REAL, revenue REAL,
        statistics_status TEXT NOT NULL, analytics_status TEXT NOT NULL,
        ctr_status TEXT NOT NULL DEFAULT 'unavailable',
        revenue_status TEXT NOT NULL DEFAULT 'unavailable',
        PRIMARY KEY (platform, video_id, checkpoint)
    ) WITHOUT ROWID;
    CREATE TABLE collector_runs (
        ran_at REAL PRIMARY KEY, status TEXT NOT NULL, detail TEXT
    ) WITHOUT ROWID;
    INSERT INTO videos VALUES ('youtube', 'vid-old', 'youtube-main', 'Video cũ', :now);
    INSERT INTO snapshots (platform, video_id, checkpoint, captured_at, views,
        statistics_status, analytics_status)
        VALUES ('youtube', 'vid-old', '24h', :now, 7, 'unavailable', 'unavailable');
    """
    .replace(":now", str(now))
)
db.commit()
db.close()
PY

# --- ca 1: DB mới có cột lý do ------------------------------------------------------------
export ANALYST_DB="$TMP/new.db"
OUT="$TMP/out-new"
if bash "$SCRIPT" check-1 30 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report-new"
check "DB mới: chạy xong trả mã 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "DB mới: bảng có cột Lý do" 'grep -q "| Lý do |" "$TMP/report-new"'
check "DB mới: hiện lý do statistics" \
  'grep -q "statistics: HTTP 403 forbidden" "$TMP/report-new"'
check "DB mới: hiện lý do analytics" \
  'grep -q "analytics: HTTP 403 insufficientPermissions" "$TMP/report-new"'
check "DB mới: hàng ok không hiện lý do" \
  'grep -q "| 24h | 100 | 40.0 | 30 | ok/ok | — |" "$TMP/report-new"'
check "DB mới: không in lý do của hàng ok" \
  '! grep -q "should-not-show" "$TMP/report-new"'

# --- ca 2: DB schema cũ chưa có cột lý do -------------------------------------------------
export ANALYST_DB="$TMP/old.db"
OUT="$TMP/out-old"
if bash "$SCRIPT" check-2 30 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report-old"
check "DB cũ: chạy xong trả mã 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "DB cũ: vẫn hiện hàng snapshot" \
  'grep -q "| 24h | 7 | — | — | unavailable/unavailable | — |" "$TMP/report-old"'
check "DB cũ: không lỗi SQL" '! grep -q "LỖI" "$TMP/report-old"'

echo "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -eq 0 ]
