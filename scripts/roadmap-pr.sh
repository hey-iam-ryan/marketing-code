#!/usr/bin/env bash
# Mở PR chứa thay đổi roadmap do workflow tự sinh (streams/, tasks/, docs/roadmap.md).
# Không đẩy thẳng lên main: thay đổi tự động cũng đi qua PR để người duyệt quyết khi có xung đột.
# Dùng: scripts/roadmap-pr.sh <tiền-tố-nhánh> <tiêu-đề> <nội-dung-PR>
#   - Không có thay đổi trong ba đường dẫn trên: thoát, không làm gì.
#   - Đã có PR mở cùng tiêu đề: bỏ qua (tiêu đề nêu rõ thay đổi nên không mất cập nhật mới).
#   - Nhánh có hậu tố GITHUB_RUN_ID để không bao giờ phải force-push.
# Lưu ý: PR do GITHUB_TOKEN tạo không tự chạy CI; cần bật "Allow GitHub Actions to create pull requests".
# Khi repo chưa bật ô đó, `gh pr create` bị GitHub từ chối: script in cách khắc phục, xóa nhánh
# vừa đẩy để không để lại nhánh mồ côi và thoát mã 3. Lỗi khác: giữ nhánh, in lệnh chạy tay, thoát 1.
set -euo pipefail

prefix="$1"
title="$2"
body="$3"
paths=(streams tasks docs/roadmap.md)

if [ -z "$(git status --porcelain -- "${paths[@]}")" ]; then
  echo "Không có thay đổi roadmap để mở PR."
  exit 0
fi

if gh pr list --state open --json title --jq '.[].title' | grep -Fxq -- "$title"; then
  echo "Đã có PR mở cùng tiêu đề, bỏ qua: $title"
  exit 0
fi

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
branch="${prefix}-${GITHUB_RUN_ID:-$(date +%s)}"
git switch -c "$branch"
git add -- "${paths[@]}"
git commit -q -m "$title"
git push -q origin "$branch"

if pr_out="$(gh pr create --base main --head "$branch" --title "$title" --body "$body" 2>&1)"; then
  printf '%s\n' "$pr_out"
  exit 0
fi

printf '%s\n' "$pr_out" >&2

# GitHub chỉ cho GITHUB_TOKEN mở PR khi repo bật ô "Allow GitHub Actions to create and approve
# pull requests". Không bật thì mọi lần chạy đều đẩy nhánh rồi chết, để lại nhánh mồ côi.
if printf '%s' "$pr_out" | grep -Fq "not permitted to create or approve pull requests"; then
  cat >&2 <<MSG
Bị chặn quyền mở PR. Cách khắc phục (chỉ owner repo làm được):
  Settings → Actions → General → Workflow permissions →
  bật "Allow GitHub Actions to create and approve pull requests".
Đã xóa nhánh $branch vừa đẩy để không để lại nhánh mồ côi.
MSG
  git push -q origin --delete "$branch" || true
  exit 3
fi

cat >&2 <<MSG
Mở PR thất bại. Nhánh $branch vẫn được giữ để chạy tay:
  gh pr create --base main --head "$branch" --title "$title" --body "<nội dung>"
MSG
exit 1
