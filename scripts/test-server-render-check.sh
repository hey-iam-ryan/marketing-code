#!/usr/bin/env bash
# Kiểm thử scripts/server-render-check.sh bằng stub docker và thư mục tạm.
# Không cần Docker daemon, không vào server, không đọc secrets: chỉ kiểm tra tham số, cách dựng
# báo cáo (dấu đánh dấu, thời lượng ffprobe, 40 dòng log, gói thử) và việc nối workflow → script.
# Dùng: bash scripts/test-server-render-check.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/server-render-check.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

check() { if eval "$2"; then PASS=$((PASS + 1)); else FAIL=$((FAIL + 1)); echo "FAIL: $1"; fi; }
report_of() { awk '/^=====REPORT-BEGIN=====$/{p=1; next} /^=====REPORT-END=====$/{p=0} p' "$1"; }

[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/server-render-check.sh"; exit 1; }

# --- stub docker: trả lời theo biến môi trường, ghi lại lệnh đã gọi -------------------------
STUB_BIN="$TMP/bin"
mkdir -p "$STUB_BIN"
cat >"$STUB_BIN/docker" <<'STUB'
#!/usr/bin/env bash
set -u
printf '%s\n' "$*" >>"${STUB_CALLS:-/dev/null}"
svc=""
mode=""
for arg in "$@"; do
  case "$arg" in
    ops|video-factory) svc="$arg" ;;
    ps) mode="ps" ;;
    exec) mode="exec" ;;
    logs) mode="logs" ;;
  esac
done
case "$mode" in
  ps) printf '%s\n' "${svc}-id" ;;
  logs) for n in $(seq 1 45); do printf 'log line %s\n' "$n"; done ;;
  exec)
    joined="$*"
    case "$joined" in
      *python3*) printf '%s\n' "${STUB_DRIVER_OUT:-}"; exit "${STUB_DRIVER_RC:-0}" ;;
      *"command -v ffprobe"*) exit "${STUB_HAS_FFPROBE_RC:-0}" ;;
      *ffprobe*) printf '%s\n' "${STUB_FFPROBE:-42.533000}"; exit "${STUB_FFPROBE_RC:-0}" ;;
      *"test -f"*) exit "${STUB_VIDEO_EXISTS_RC:-0}" ;;
      *"test ! -e"*) exit "${STUB_PACKAGE_ABSENT_RC:-0}" ;;
      *) exit 0 ;;
    esac
    ;;
esac
exit 0
STUB
chmod +x "$STUB_BIN/docker"

# Bản "đang chạy" giả: chỉ cần templates/scene-script.render-check.yaml và infra/ để cd vào.
DEPLOY="$TMP/deploy"
mkdir -p "$DEPLOY/rel-20260101-1200/infra" "$DEPLOY/rel-20260101-1200/templates"
printf 'version: 1\nscenes: []\n' >"$DEPLOY/rel-20260101-1200/templates/scene-script.render-check.yaml"
ln -s "$DEPLOY/rel-20260101-1200" "$DEPLOY/current"
export DEPLOY_DIR="$DEPLOY" PATH="$STUB_BIN:$PATH" STUB_CALLS="$TMP/calls"

# --- ca 1–2: tham số sai bị chặn trước khi gọi docker --------------------------------------
OUT="$TMP/out"
if bash "$SCRIPT" 'Bad_ID' 30 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
check "content_id sai trả mã 2 (nhận $rc)" '[ "$rc" = "2" ] && grep -q "content_id không hợp lệ" "$OUT"'
if bash "$SCRIPT" check-1 'vài giây' 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
check "timeout sai trả mã 2 (nhận $rc)" '[ "$rc" = "2" ] && grep -q "timeout phải là số giây" "$OUT"'

# --- ca 3: dựng xong, keep=1 → báo cáo đủ mục, không xoá gói ------------------------------
: >"$TMP/calls"
export STUB_DRIVER_OUT="- Trạng thái: ✅ Dựng xong
- Video trong container ops: \`/packages/check-7/video.mp4\` · 5.0 MiB
<!--state=done elapsed=42-->"
if bash "$SCRIPT" check-7 900 1 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report"
check "dựng xong trả mã 0 (nhận $rc)" '[ "$rc" = "0" ]'
check "báo cáo có đúng một cặp dấu đánh dấu" \
  '[ "$(grep -c "^=====REPORT-BEGIN=====$" "$OUT")" = "1" ] && [ "$(grep -c "^=====REPORT-END=====$" "$OUT")" = "1" ]'
check "tiêu đề báo cáo" 'grep -q "### Kiểm tra dựng video thật trên server: ✅ Video thật dựng xong" "$TMP/report"'
check "có content_id và đường dẫn video trên server" \
  'grep -q "\`check-7\`" "$TMP/report" && grep -q "/packages/check-7/video.mp4" "$TMP/report"'
check "có thời gian chạy" 'grep -q "Thời gian từ lúc ghi \`voice.request\` đến lúc có kết quả: 42 s" "$TMP/report"'
check "có thời lượng ffprobe" 'grep -q "Thời lượng video (ffprobe): 42.5 s" "$TMP/report"'
check "có trạng thái từ bước dựng" 'grep -q "\- Trạng thái: ✅ Dựng xong" "$TMP/report"'
check "giữ gói thử khi keep=1" \
  'grep -q "Gói thử: giữ lại trên server" "$TMP/report" && grep -q "docker cp" "$TMP/report"'
check "log worker cắt còn 40 dòng cuối" \
  '! grep -q "log line 5$" "$TMP/report" && grep -q "log line 45$" "$TMP/report"'
check "không xoá gói khi keep=1" '! grep -q "rm -rf" "$TMP/calls"'

# --- ca 4: dựng lỗi, keep=0 → mã lỗi, báo cáo ❌, có xoá gói ------------------------------
: >"$TMP/calls"
export STUB_DRIVER_OUT="- Trạng thái: ❌ Bước dựng báo lỗi
- Chi tiết: \`renderer_error: chrome thoát mã 1\`
- Mã lý do: \`renderer_error\`
<!--state=failed elapsed=7-->"
if bash "$SCRIPT" check-8 900 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report"
check "dựng lỗi trả mã khác 0 (nhận $rc)" '[ "$rc" != "0" ]'
check "báo cáo nêu lỗi và lý do" \
  'grep -q "❌ Dựng video lỗi" "$TMP/report" && grep -q "renderer_error" "$TMP/report"'
check "mặc định xoá gói thử (keep=0)" \
  'grep -q "đã xoá khỏi server" "$TMP/report" && grep -q "rm -rf" "$TMP/calls"'

# --- ca 5: thiếu ffprobe vẫn có báo cáo ----------------------------------------------------
: >"$TMP/calls"
export STUB_HAS_FFPROBE_RC=1 STUB_DRIVER_OUT="- Trạng thái: ✅ Dựng xong
<!--state=done elapsed=3-->"
if bash "$SCRIPT" check-9 900 1 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
report_of "$OUT" >"$TMP/report"
check "thiếu ffprobe thì nói rõ không đo được" \
  '[ "$rc" = "0" ] && grep -q "không đo được (container video-factory không có ffprobe)" "$TMP/report"'

# --- ca 6: nối workflow → script (một lựa chọn mới mà thiếu case là lỗi im lặng) ----------
check "server-check-ssh.sh ánh xạ render → server-render-check.sh" \
  'grep -q "render) REMOTE_SCRIPT=\"\$SRC/scripts/server-render-check.sh\"" "$ROOT/scripts/server-check-ssh.sh"'
# Chỉ kiểm có "render" trong danh sách, không khóa cả danh sách để thêm kiểm tra khác không làm hỏng ca này.
check "workflow có lựa chọn render" \
  'grep -Eq "options: \[([a-z-]+, )*render(, [a-z-]+)*\]" "$ROOT/.github/workflows/server-check.yml"'
check "server-check-ssh.sh ánh xạ image-bench → server-image-bench-check.sh" \
  'grep -q "image-bench) REMOTE_SCRIPT=\"\$SRC/scripts/server-image-bench-check.sh\"" "$ROOT/scripts/server-check-ssh.sh"'
check "workflow có lựa chọn image-bench" \
  'grep -Eq "options: \[([a-z-]+, )*image-bench(, [a-z-]+)*\]" "$ROOT/.github/workflows/server-check.yml"'
if bash "$ROOT/scripts/server-check-ssh.sh" bogus tag 60 0 >"$OUT" 2>&1; then rc=0; else rc=$?; fi
check "server-check-ssh.sh chặn kiểm tra không hỗ trợ (nhận $rc)" '[ "$rc" = "2" ]'

SUFFIX=""
[ "$FAIL" = "0" ] || SUFFIX=", ❌ $FAIL ca lỗi"
echo "✅ $PASS ca đạt$SUFFIX"
[ "$FAIL" = "0" ]
