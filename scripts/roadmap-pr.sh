#!/usr/bin/env bash
# Mở PR chứa thay đổi roadmap do workflow tự sinh (streams/, tasks/, docs/roadmap.md).
# Không đẩy thẳng lên main: thay đổi tự động cũng đi qua PR để người duyệt quyết khi có xung đột.
# Dùng: scripts/roadmap-pr.sh <tiền-tố-nhánh> <tiêu-đề> <nội-dung-PR>
#   - Không có thay đổi trong ba đường dẫn trên: thoát, không làm gì.
#   - Đã có PR mở cùng tiêu đề: bỏ qua (tiêu đề nêu rõ thay đổi nên không mất cập nhật mới).
#   - Nhánh có hậu tố GITHUB_RUN_ID để không bao giờ phải force-push.
# Lưu ý: PR do GITHUB_TOKEN tạo không tự chạy CI; cần bật "Allow GitHub Actions to create pull requests".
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
gh pr create --base main --head "$branch" --title "$title" --body "$body"
