#!/usr/bin/env bash
# Kiểm thử scripts/roadmap-pr.sh trên repo tạm có remote bare và `gh` giả. Không gọi GitHub thật.
# Dùng: bash scripts/test-roadmap-pr.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/roadmap-pr.sh"
[ -f "$SCRIPT" ] || { echo "FAIL: thiếu scripts/roadmap-pr.sh"; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0
ok() { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; }

mkdir -p "$TMP/bin"
cat >"$TMP/bin/gh" <<'GH'
#!/usr/bin/env bash
echo "$*" >>"$GH_LOG"
if [ "$1 $2" = "pr list" ]; then cat "$GH_OPEN_TITLES" 2>/dev/null || true; fi
if [ "$1 $2" = "pr create" ] && [ -s "${GH_CREATE_FAIL:-/dev/null}" ]; then
  cat "$GH_CREATE_FAIL" >&2
  exit 1
fi
exit 0
GH
chmod +x "$TMP/bin/gh"
export PATH="$TMP/bin:$PATH" GH_LOG="$TMP/gh.log" GH_OPEN_TITLES="$TMP/open-titles" \
  GH_CREATE_FAIL="$TMP/create-fail"
: >"$GH_LOG"
: >"$GH_OPEN_TITLES"
: >"$GH_CREATE_FAIL"

git init -q --bare "$TMP/remote.git"
git clone -q "$TMP/remote.git" "$TMP/work" 2>/dev/null
cd "$TMP/work"
git config user.email "dev@example.com"
git config user.name "dev"
git checkout -q -b main
mkdir -p tasks streams docs
printf 'a\n' >tasks/T001-a.md
printf 'r\n' >docs/roadmap.md
printf 'x\n' >other.txt
git add .
git commit -q -m "chore: seed"
git push -q origin main 2>/dev/null

remote_branches() { git ls-remote --heads origin | awk '{print $2}' | sed 's#refs/heads/##' | sort | tr '\n' ' '; }

# 1. Không có thay đổi: không nhánh, không PR.
bash "$SCRIPT" chore/roadmap-x "chore(roadmap): t1" "body" >/dev/null 2>&1
if [ "$(remote_branches)" = "main " ] && ! grep -q "pr create" "$GH_LOG"; then ok "không thay đổi thì không mở PR"; else bad "không thay đổi thì không mở PR"; fi

# 2. Có thay đổi trong roadmap và một file ngoài phạm vi.
printf 'b\n' >>tasks/T001-a.md
printf 'y\n' >>other.txt
GITHUB_RUN_ID=123 bash "$SCRIPT" chore/roadmap-x "chore(roadmap): t2" "body" >/dev/null 2>&1 || true
if [ "$(remote_branches)" = "chore/roadmap-x-123 main " ]; then ok "đẩy nhánh có hậu tố run id"; else bad "đẩy nhánh có hậu tố run id (nhận: $(remote_branches))"; fi
if git show --stat --format=%s chore/roadmap-x-123 | grep -q "tasks/T001-a.md" \
  && ! git show --stat --format=%s chore/roadmap-x-123 | grep -q "other.txt"; then ok "chỉ commit file roadmap, không kéo theo file khác"; else bad "chỉ commit file roadmap"; fi
if [ "$(git log -1 --format=%an chore/roadmap-x-123)" = "github-actions[bot]" ] \
  && [ "$(git log -1 --format=%s chore/roadmap-x-123)" = "chore(roadmap): t2" ]; then ok "commit do bot, tiêu đề đúng"; else bad "commit do bot, tiêu đề đúng"; fi
if grep -q -- "pr create --base main --head chore/roadmap-x-123 --title chore(roadmap): t2" "$GH_LOG"; then ok "gọi gh pr create đúng tham số"; else bad "gọi gh pr create đúng tham số"; fi
if [ -n "$(git status --porcelain -- other.txt)" ]; then ok "để nguyên thay đổi ngoài phạm vi ở working tree"; else bad "để nguyên thay đổi ngoài phạm vi ở working tree"; fi

# 3. Đã có PR mở cùng tiêu đề: bỏ qua, không đẩy nhánh mới.
git checkout -q main
git reset -q --hard origin/main
printf 'c\n' >>tasks/T001-a.md
echo "chore(roadmap): t3" >"$GH_OPEN_TITLES"
GITHUB_RUN_ID=456 bash "$SCRIPT" chore/roadmap-x "chore(roadmap): t3" "body" >/dev/null 2>&1 || true
if [ "$(remote_branches)" = "chore/roadmap-x-123 main " ]; then ok "bỏ qua khi đã có PR mở cùng tiêu đề"; else bad "bỏ qua khi đã có PR mở cùng tiêu đề (nhận: $(remote_branches))"; fi

# 4. Repo chưa bật "Allow GitHub Actions to create pull requests": chỉ đường khắc phục,
#    xóa nhánh vừa đẩy, thoát mã 3.
git checkout -q main
git reset -q --hard origin/main
printf 'd\n' >>tasks/T001-a.md
: >"$GH_OPEN_TITLES"
printf 'pull request create failed: GraphQL: GitHub Actions is not permitted to create or approve pull requests (createPullRequest)\n' >"$GH_CREATE_FAIL"
rc=0
GITHUB_RUN_ID=789 bash "$SCRIPT" chore/roadmap-x "chore(roadmap): t4" "body" >"$TMP/out4" 2>&1 || rc=$?
if [ "$rc" -eq 3 ]; then ok "bị chặn quyền thì thoát mã 3"; else bad "bị chặn quyền thì thoát mã 3 (nhận: $rc)"; fi
if [ "$(remote_branches)" = "chore/roadmap-x-123 main " ]; then ok "bị chặn quyền thì xóa nhánh vừa đẩy"; else bad "bị chặn quyền thì xóa nhánh vừa đẩy (nhận: $(remote_branches))"; fi
if grep -q "Allow GitHub Actions to create and approve pull requests" "$TMP/out4"; then ok "bị chặn quyền thì in cách khắc phục"; else bad "bị chặn quyền thì in cách khắc phục"; fi

# 5. Lỗi khác khi mở PR: giữ nhánh, in lệnh chạy tay, thoát mã 1.
git checkout -q main
git reset -q --hard origin/main
printf 'e\n' >>tasks/T001-a.md
: >"$GH_OPEN_TITLES"
printf 'HTTP 422: Validation Failed\n' >"$GH_CREATE_FAIL"
rc=0
GITHUB_RUN_ID=999 bash "$SCRIPT" chore/roadmap-x "chore(roadmap): t5" "body" >"$TMP/out5" 2>&1 || rc=$?
if [ "$rc" -eq 1 ]; then ok "lỗi khác thì thoát mã 1"; else bad "lỗi khác thì thoát mã 1 (nhận: $rc)"; fi
if [ "$(remote_branches)" = "chore/roadmap-x-123 chore/roadmap-x-999 main " ]; then ok "lỗi khác thì giữ nhánh để chạy tay"; else bad "lỗi khác thì giữ nhánh để chạy tay (nhận: $(remote_branches))"; fi
if grep -q -- "--head \"chore/roadmap-x-999\"" "$TMP/out5"; then ok "lỗi khác thì in lệnh gh pr create chạy tay"; else bad "lỗi khác thì in lệnh gh pr create chạy tay"; fi

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
