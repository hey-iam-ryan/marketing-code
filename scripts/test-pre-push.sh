#!/usr/bin/env bash
# Kiểm thử hook .githooks/pre-push trên repo tạm có remote bare. Không đụng repo thật.
# Mỗi ca khẳng định cả mã thoát LẪN lý do bị chặn, để "đỏ" không đến từ lỗi môi trường.
# Dùng: bash scripts/test-pre-push.sh   (thoát mã 1 nếu có ca lỗi)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

for f in .githooks/pre-push scripts/install-hooks.sh; do
  if [ ! -f "$ROOT/$f" ]; then
    echo "FAIL: thiếu $f"
    exit 1
  fi
done

git init -q --bare "$TMP/remote.git"
git clone -q "$TMP/remote.git" "$TMP/work" 2>/dev/null
cd "$TMP/work"
git config user.email "test@example.com"
git config user.name "test"
git checkout -q -b main
mkdir -p .githooks scripts
cp "$ROOT/.githooks/pre-push" .githooks/pre-push
cp "$ROOT/scripts/install-hooks.sh" scripts/install-hooks.sh
chmod +x .githooks/pre-push scripts/install-hooks.sh
git add .
git commit -q -m "chore: seed"
git push -q origin main 2>/dev/null   # chưa cài hook nên chưa bị chặn

bash scripts/install-hooks.sh >/dev/null
if [ "$(git config core.hooksPath)" != ".githooks" ]; then
  echo "FAIL: install-hooks.sh không đặt core.hooksPath=.githooks"
  exit 1
fi

ok() { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; sed 's/^/       | /' "$TMP/out"; }

# expect_ok <tên> <lệnh...>: lệnh phải thành công
expect_ok() {
  local name=$1
  shift
  if "$@" >"$TMP/out" 2>&1; then ok "$name"; else bad "$name"; fi
}

# expect_blocked <tên> <chuỗi lý do> <lệnh...>: lệnh phải thất bại VÀ có chuỗi lý do
expect_blocked() {
  local name=$1 reason=$2
  shift 2
  if "$@" >"$TMP/out" 2>&1; then
    bad "$name (lẽ ra bị chặn)"
  elif grep -qF -- "$reason" "$TMP/out"; then
    ok "$name"
  else
    bad "$name (bị chặn nhưng sai lý do, cần: $reason)"
  fi
}

branch() { git checkout -q main && git checkout -q -b "$1"; }
commit() { printf '%s\n' "$2" >"$1.txt" && git add "$1.txt" && git commit -q -m "$3"; }

branch feat/ok-1
commit a "one" "feat(infra): add the first thing"
expect_ok "nhánh và commit hợp lệ được push" git push origin feat/ok-1

commit b "two" "added stuff"
expect_blocked "commit sai Conventional Commits bị chặn" "Conventional Commit" git push origin feat/ok-1
git reset -q --hard HEAD~1
commit b "two" "fix(infra): handle the second thing"
expect_ok "chỉ kiểm tra commit mới, push tiếp nhánh đã có" git push origin feat/ok-1

branch Feature/Bad_Name
commit c "three" "feat: ok subject"
expect_blocked "tên nhánh sai regex bị chặn" "tên nhánh" git push origin Feature/Bad_Name

branch fix/long-subject
commit d "four" "fix(infra): this subject line is deliberately far too long to be accepted by the hook"
expect_blocked "tiêu đề commit quá 72 ký tự bị chặn" "72" git push origin fix/long-subject

branch fix/whitespace
printf 'trailing   \n' >w.txt && git add w.txt && git commit -q -m "fix(infra): add whitespace error"
expect_blocked "lỗi khoảng trắng bị git diff --check chặn" "diff --check" git push origin fix/whitespace

# gitleaks là tùy chọn trên máy dev: chỉ chạy ca này khi đã cài. Bí mật giả được ghép lúc chạy
# để chuỗi dạng token không nằm trong repo (CI quét gitleaks toàn bộ lịch sử).
if command -v gitleaks >/dev/null 2>&1; then
  branch fix/leaky-secret
  fake_token="gh""p_""a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
  printf 'token = "%s"\n' "$fake_token" >cfg.txt && git add cfg.txt && git commit -q -m "fix(infra): add config"
  expect_blocked "bí mật trong commit chưa push bị gitleaks chặn" "gitleaks" git push origin fix/leaky-secret
else
  echo "skip - bí mật bị gitleaks chặn (chưa cài gitleaks)"
fi

branch chore/bad-shell
printf 'if then\n' >scripts/broken.sh && git add scripts/broken.sh && git commit -q -m "chore(scripts): add broken shell"
expect_blocked "shell sai cú pháp bị bash -n chặn" "bash -n" git push origin chore/bad-shell

branch chore/gate-fail
printf 'import sys\nsys.exit(1)\n' >scripts/check_repo.py && git add scripts/check_repo.py
git commit -q -m "chore(scripts): add failing repo check"
expect_blocked "check_repo.py lỗi thì chặn push" "check_repo.py" git push origin chore/gate-fail

branch chore/roadmap-fail
printf 'import sys\nsys.exit(1)\n' >scripts/roadmap.py && git add scripts/roadmap.py
git commit -q -m "chore(scripts): add failing roadmap check"
expect_blocked "roadmap.py check lỗi thì chặn push" "roadmap.py" git push origin chore/roadmap-fail

branch chore/merge-case
commit e "five" "chore: side a"
git checkout -q main && git checkout -q -b chore/side-b
commit f "six" "chore: side b"
git checkout -q chore/merge-case
git merge -q --no-ff -m "Merge branch 'chore/side-b' into chore/merge-case" chore/side-b
expect_ok "commit merge được bỏ qua kiểm tra tiêu đề" git push origin chore/merge-case

git checkout -q main
commit g "seven" "chore: change on main"
expect_blocked "push thẳng lên main bị chặn" "main" git push origin main
expect_ok "ALLOW_MAIN_PUSH=1 cho phép push main" env ALLOW_MAIN_PUSH=1 git push origin main
expect_blocked "xóa nhánh main bị chặn" "main" git push origin --delete main

git tag v0.0.1
expect_ok "push tag không bị kiểm tra nhánh" git push origin v0.0.1
expect_ok "xóa nhánh khác main được phép" git push origin --delete feat/ok-1

echo
echo "Kết quả: $PASS đạt, $FAIL lỗi"
[ "$FAIL" -eq 0 ]
