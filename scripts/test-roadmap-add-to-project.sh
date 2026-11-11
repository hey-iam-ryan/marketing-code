#!/usr/bin/env bash
# Kiểm thử scripts/roadmap-add-to-project.sh với `gh` giả. Không gọi GitHub thật.
# Dùng: bash scripts/test-roadmap-add-to-project.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/roadmap-add-to-project.sh"
[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/roadmap-add-to-project.sh"; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0
ok() { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; }

# gh giả: ghi lại token dùng cho từng loại lệnh; biến GH_FAIL_* để giả lỗi.
mkdir -p "$TMP/bin"
cat >"$TMP/bin/gh" <<'GH'
#!/usr/bin/env bash
if [ "$1 $2" = "issue view" ]; then
  echo "view $3 token=$GH_TOKEN" >>"$GH_LOG"
  [ "$3" = "${GH_FAIL_VIEW:-}" ] && exit 1
  echo "NODE_$3"
  exit 0
fi
if [ "$1 $2" = "api graphql" ]; then
  case "$*" in
    *projectV2\(number*)
      echo "project token=$GH_TOKEN" >>"$GH_LOG"
      [ -n "${GH_FAIL_PROJECT:-}" ] && exit 1
      echo "PROJ_1" ;;
    *addProjectV2ItemById*)
      echo "add $* token=$GH_TOKEN" >>"$GH_LOG"
      case "$*" in *"c=NODE_${GH_FAIL_ADD:-none}"*) exit 1 ;; esac ;;
  esac
  exit 0
fi
exit 0
GH
chmod +x "$TMP/bin/gh"
export PATH="$TMP/bin:$PATH" GH_LOG="$TMP/gh.log"

make_repo() {
  rm -rf "$TMP/repo"
  mkdir -p "$TMP/repo/streams" "$TMP/repo/tasks"
  printf -- '---\nid: S1\nissue: 2\n---\n' >"$TMP/repo/streams/S1-a.md"
  printf -- '---\nid: T001\nissue: 3\n---\n' >"$TMP/repo/tasks/T001-a.md"
  printf -- '---\nid: T002\nissue: 80\n---\n' >"$TMP/repo/tasks/T002-b.md"
  printf -- '---\nid: T003\nissue:\n---\n' >"$TMP/repo/tasks/T003-c.md"
}

run() {
  : >"$GH_LOG"
  set +e
  OUT="$(env ROADMAP_DIR="$TMP/repo" PROJECT_OWNER=owner PROJECT_NUMBER=1 "$@" bash "$SCRIPT" 2>&1)"
  CODE=$?
  set -e
}

# 1. Mọi Issue có số được thêm; file chưa có số bị bỏ qua; đúng token cho từng việc.
make_repo
run READ_TOKEN=TOKREAD PROJECT_TOKEN=TOKPROJ
if [ "$CODE" -eq 0 ] && grep -q "3 Issue có trong Project, 0 lỗi" <<<"$OUT"; then ok "thêm 3 Issue có số"; else bad "thêm 3 Issue có số (code=$CODE: $OUT)"; fi
if grep -q "view 80 token=TOKREAD" "$GH_LOG" && ! grep -q "view .* token=TOKPROJ" "$GH_LOG"; then ok "đọc Issue bằng READ_TOKEN"; else bad "đọc Issue bằng READ_TOKEN"; fi
if grep -q "project token=TOKPROJ" "$GH_LOG" && ! grep -q "add .* token=TOKREAD" "$GH_LOG"; then ok "ghi Project bằng PROJECT_TOKEN"; else bad "ghi Project bằng PROJECT_TOKEN"; fi
if ! grep -q "TOKPROJ\|TOKREAD" <<<"$OUT"; then ok "không in token"; else bad "không in token ($OUT)"; fi

# 2. Thiếu token: thoát 1, không gọi gh.
make_repo
run READ_TOKEN=TOKREAD PROJECT_TOKEN=
if [ "$CODE" -eq 1 ] && [ ! -s "$GH_LOG" ]; then ok "thiếu PROJECT_TOKEN thì dừng"; else bad "thiếu PROJECT_TOKEN thì dừng (code=$CODE)"; fi

# 3. Không đọc được Project: thoát 1.
make_repo
run READ_TOKEN=TOKREAD PROJECT_TOKEN=TOKPROJ GH_FAIL_PROJECT=1
if [ "$CODE" -eq 1 ] && grep -q "Không đọc được Project" <<<"$OUT"; then ok "Project không đọc được thì lỗi"; else bad "Project không đọc được thì lỗi (code=$CODE)"; fi

# 4. Một Issue lỗi: vẫn thêm các Issue khác, thoát 1, báo đúng số lỗi.
make_repo
run READ_TOKEN=TOKREAD PROJECT_TOKEN=TOKPROJ GH_FAIL_ADD=3
if [ "$CODE" -eq 1 ] && grep -q "2 Issue có trong Project, 1 lỗi" <<<"$OUT" && grep -q "Issue #3" <<<"$OUT"; then
  ok "lỗi một Issue không chặn Issue khác"
else
  bad "lỗi một Issue không chặn Issue khác (code=$CODE: $OUT)"
fi

# 5. Không đọc được node id: đếm là lỗi.
make_repo
run READ_TOKEN=TOKREAD PROJECT_TOKEN=TOKPROJ GH_FAIL_VIEW=80
if [ "$CODE" -eq 1 ] && grep -q "Issue #80: không đọc được node id" <<<"$OUT"; then ok "node id lỗi được báo"; else bad "node id lỗi được báo (code=$CODE)"; fi

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
