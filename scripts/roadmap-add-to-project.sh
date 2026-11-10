#!/usr/bin/env bash
# Đưa mọi Issue có trong streams/ và tasks/ vào GitHub Project (bỏ qua Issue đã có).
# Lý do: Issue do workflow tạo bằng GITHUB_TOKEN không kích hoạt workflow add-to-project, và
# PROJECT_TOKEN không cần quyền đọc repo nếu thêm theo node id (addProjectV2ItemById).
# Dùng: READ_TOKEN=<token đọc Issue> PROJECT_TOKEN=<token Project> \
#       PROJECT_OWNER=<user> PROJECT_NUMBER=<số> scripts/roadmap-add-to-project.sh
#   - READ_TOKEN: đọc node id của Issue trong repo (GITHUB_TOKEN của workflow là đủ).
#   - PROJECT_TOKEN: chỉ dùng cho Project; không cần quyền repo.
# Không in giá trị token. Thoát 0 khi mọi Issue đã nằm trong Project, 1 khi có lỗi.
set -uo pipefail

ROOT="${ROADMAP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
: "${PROJECT_OWNER:?cần PROJECT_OWNER}"
: "${PROJECT_NUMBER:?cần PROJECT_NUMBER}"
if [ -z "${READ_TOKEN:-}" ] || [ -z "${PROJECT_TOKEN:-}" ]; then
  echo "::error::Thiếu READ_TOKEN hoặc PROJECT_TOKEN"
  exit 1
fi

numbers="$(grep -hE '^issue:[[:space:]]*[0-9]+[[:space:]]*$' "$ROOT"/streams/*.md "$ROOT"/tasks/*.md 2>/dev/null |
  sed -E 's/^issue:[[:space:]]*([0-9]+).*/\1/' | sort -un)"
if [ -z "$numbers" ]; then
  echo "Không có Issue nào trong streams/ và tasks/."
  exit 0
fi

project_id="$(GH_TOKEN="$PROJECT_TOKEN" gh api graphql \
  -f query='query($o:String!,$n:Int!){user(login:$o){projectV2(number:$n){id}}}' \
  -f o="$PROJECT_OWNER" -F n="$PROJECT_NUMBER" --jq '.data.user.projectV2.id' 2>/dev/null)" || project_id=""
if [ -z "$project_id" ] || [ "$project_id" = "null" ]; then
  echo "::error::Không đọc được Project $PROJECT_OWNER/$PROJECT_NUMBER bằng PROJECT_TOKEN"
  exit 1
fi

ok=0
fail=0
for n in $numbers; do
  node="$(GH_TOKEN="$READ_TOKEN" gh issue view "$n" --json id --jq '.id' 2>/dev/null)" || node=""
  if [ -z "$node" ]; then
    echo "::error::Issue #$n: không đọc được node id"
    fail=$((fail + 1))
    continue
  fi
  if GH_TOKEN="$PROJECT_TOKEN" gh api graphql \
    -f query='mutation($p:ID!,$c:ID!){addProjectV2ItemById(input:{projectId:$p,contentId:$c}){item{id}}}' \
    -f p="$project_id" -f c="$node" >/dev/null 2>&1; then
    ok=$((ok + 1))
  else
    echo "::error::Issue #$n: không thêm được vào Project"
    fail=$((fail + 1))
  fi
done

echo "Project $PROJECT_OWNER/$PROJECT_NUMBER: $ok Issue có trong Project, $fail lỗi."
[ "$fail" -eq 0 ]
