#!/usr/bin/env bash
# Chẩn đoán vì sao Hermes không còn skill truong-phong (T043, Issue #201). Chỉ đọc.
# Chạy NGAY TRÊN SERVER; scripts/server-check-ssh.sh (gọi từ .github/workflows/server-check.yml)
# chép file này vào file tạm trên server rồi chạy `bash <file> <tag> <timeout_s> <keep>`.
#
# Thu thập: mount của container hermes (đường dẫn host rút gọn, không lộ home), file trong
# /opt/skills/truong-phong và phần đầu SKILL.md, phần skills của config.yaml đang mount, skill riêng
# của Hermes trong $HERMES_HOME/skills (bản trùng tên sẽ che skill ngoài), danh sách skill theo CLI,
# và các dòng log có chữ skill/quarantine/shadow (đã lọc dòng có token/key/secret).
# Không đổi gì trên server, không đọc settings.env hay file key, không in biến môi trường.
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
cd "$DEPLOY_DIR/current/infra" || { echo "❌ Không thấy bản deploy hiện tại"; exit 1; }

HERMES_ID="$(docker compose ps -q --status running hermes 2>/dev/null || true)"
if [ -z "$HERMES_ID" ]; then
  echo "=====REPORT-BEGIN====="
  echo "### Chẩn đoán skill Hermes (T043): ❌ container hermes không chạy"
  echo "=====REPORT-END====="
  exit 1
fi

redact() {
  # Bỏ home của user deploy khỏi đường dẫn; bỏ dòng có dấu hiệu bí mật.
  sed -e "s#${HOME}#~#g" | grep -v -i -E 'token|secret|password|api[_-]?key|bearer|authorization' || true
}
hx() { docker compose exec -T hermes "$@" 2>&1; }

RELEASE="$(basename "$(readlink -f "$DEPLOY_DIR/current")" | cut -c1-7)"
IMAGE="$(docker inspect -f '{{.Config.Image}}' "$HERMES_ID" 2>/dev/null)"
STARTED="$(docker inspect -f '{{.State.StartedAt}}' "$HERMES_ID" 2>/dev/null | cut -c1-19)"
MOUNTS="$(docker inspect -f '{{range .Mounts}}{{.Type}} {{.Source}} -> {{.Destination}} rw={{.RW}}{{println}}{{end}}' "$HERMES_ID" 2>/dev/null \
  | sed -E 's#^(volume) [^ ]*/volumes/([^/]+)/_data#\1 \2#' | redact)"
HOME_IN="$(hx sh -c 'printf %s "${HERMES_HOME:-/opt/data}"' | tail -n1)"

EXTERNAL="$(hx sh -c 'ls -la /opt/skills /opt/skills/truong-phong 2>&1' | redact)"
SKILL_HEAD="$(hx sh -c 'head -n 4 /opt/skills/truong-phong/SKILL.md 2>&1 | cut -c1-200' | redact)"
CONFIG_SKILLS="$(hx sh -c "sed -n '/^skills:/,/^[a-z_]*:/p' \"$HOME_IN/config.yaml\" 2>&1 | head -n 8" | redact)"
LOCAL_SKILLS="$(hx sh -c "find \"$HOME_IN/skills\" -maxdepth 3 -name SKILL.md 2>&1 | head -n 40; echo; ls -la \"$HOME_IN/skills\" 2>&1 | head -n 30" | redact)"
QUARANTINE="$(hx sh -c "find \"$HOME_IN\" -maxdepth 4 -iname '*quarantin*' 2>/dev/null | head -n 20" | redact)"
CLI_LIST="$(hx sh -c 'hermes skills list 2>&1 | head -n 60' | redact)"
LOGS="$(docker compose logs --no-color --since 72h hermes 2>&1 \
  | grep -i -E 'skill|quarantin|shadow|truong-phong|external_dirs' | tail -n 40 | cut -c1-300 | redact)"

found="❓"
if printf '%s' "$CLI_LIST" | grep -q 'truong-phong'; then found="✅ CLI liệt kê truong-phong"; else found="❌ CLI không liệt kê truong-phong"; fi

echo "=====REPORT-BEGIN====="
cat <<EOF
### Chẩn đoán skill Hermes (T043): ${found}

Bản đang chạy: \`$RELEASE\` · image \`$IMAGE\` · container chạy từ $STARTED · \`HERMES_HOME\` = \`$HOME_IN\`

**Mount của container hermes** (đường dẫn host rút gọn)
\`\`\`
$MOUNTS
\`\`\`

**Skill ngoài: \`/opt/skills\`**
\`\`\`
$EXTERNAL
\`\`\`

**Đầu \`SKILL.md\` trong container**
\`\`\`
$SKILL_HEAD
\`\`\`

**Phần \`skills:\` của config.yaml đang dùng**
\`\`\`
$CONFIG_SKILLS
\`\`\`

**Skill riêng của Hermes (\`$HOME_IN/skills\`; bản trùng tên sẽ che skill ngoài)**
\`\`\`
$LOCAL_SKILLS
\`\`\`

**Thư mục/tệp quarantine trong \`$HOME_IN\`**
\`\`\`
${QUARANTINE:-không có}
\`\`\`

**\`hermes skills list\`**
\`\`\`
$CLI_LIST
\`\`\`

<details><summary>Log hermes 72 giờ có chữ skill/quarantine/shadow (40 dòng cuối)</summary>

\`\`\`
${LOGS:-không có dòng nào}
\`\`\`
</details>
EOF
echo "=====REPORT-END====="
