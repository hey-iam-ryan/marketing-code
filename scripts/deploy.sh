#!/usr/bin/env bash
# Triển khai một commit lên máy hiện tại (máy cá nhân ở Phase 1–2, Oracle/VPS từ Phase 3).
# Được gọi bởi .github/workflows/deploy.yml trên self-hosted runner, hoặc chạy tay.
#
# Cấu trúc trên máy:
#   $DEPLOY_DIR/shared/settings.env          cấu hình KHÔNG bí mật (image, giới hạn RAM...)
#   $DEPLOY_DIR/shared/deploy-bootstrap.env  (tùy chọn) token Bitwarden để báo Telegram
#   Mọi key/token khác nằm trong Bitwarden Secrets Manager, không có trên máy dưới dạng file.
#   $DEPLOY_DIR/releases/<sha>/    mỗi lần deploy một thư mục
#   $DEPLOY_DIR/current -> releases/<sha>   symlink, đổi nguyên tử, rollback = trỏ lại bản trước
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
SHA="${GITHUB_SHA:-$(git -C "$SRC" rev-parse HEAD)}"
SHORT="${SHA:0:7}"
REL="$DEPLOY_DIR/releases/$SHA"
KEEP=5
NOTIFY="$SRC/scripts/notify.sh"

mkdir -p "$DEPLOY_DIR/releases" "$DEPLOY_DIR/shared"
if [ ! -f "$DEPLOY_DIR/shared/settings.env" ]; then
  echo "❌ Thiếu $DEPLOY_DIR/shared/settings.env. Chép từ infra/settings.env.example (không chứa bí mật)."; exit 1
fi
if grep -Eq '(TOKEN|KEY|SECRET|PASSWORD)=.+' "$DEPLOY_DIR/shared/settings.env"; then
  echo "❌ settings.env có vẻ chứa bí mật. Chuyển key đó vào Bitwarden Secrets Manager."; exit 1
fi

echo "▶ Chuẩn bị release $SHORT"
rsync -a --delete --exclude .git "$SRC/" "$REL/"
ln -sfn "$DEPLOY_DIR/shared/settings.env" "$REL/infra/.env"
chmod +x "$REL/infra/healthcheck.sh"

echo "▶ Kiểm tra cấu hình"
docker compose -f "$REL/infra/docker-compose.yml" config -q

PREV="$(readlink "$DEPLOY_DIR/current" 2>/dev/null || true)"
ln -sfn "$REL" "$DEPLOY_DIR/current"

up() { (cd "$DEPLOY_DIR/current/infra" && docker compose pull --ignore-buildable -q && docker compose up -d --build --remove-orphans); }

echo "▶ Khởi chạy"
if up && "$DEPLOY_DIR/current/infra/healthcheck.sh"; then
  echo "$SHA" > "$DEPLOY_DIR/last_good"
  # Giữ $KEEP bản gần nhất
  # (vòng lặp thay cho xargs -r để chạy được cả trên macOS lẫn Linux)
  ls -1dt "$DEPLOY_DIR"/releases/* | tail -n +$((KEEP + 1)) | while read -r old; do
    if [ "$old" != "$REL" ] && [ "$old" != "$PREV" ]; then rm -rf "$old"; fi
  done
  "$NOTIFY" "✅ Deploy $SHORT thành công" "$DEPLOY_DIR/shared/deploy-bootstrap.env"
  echo "✅ Deploy $SHORT thành công"
else
  echo "❌ Deploy $SHORT lỗi"
  if [ -n "$PREV" ] && [ -d "$PREV" ]; then
    echo "↩ Rollback về $(basename "$PREV" | cut -c1-7)"
    ln -sfn "$PREV" "$DEPLOY_DIR/current"
    up || true
    "$NOTIFY" "🔴 Deploy $SHORT lỗi, đã rollback về $(basename "$PREV" | cut -c1-7). Xem log GitHub Actions." "$DEPLOY_DIR/shared/deploy-bootstrap.env"
  else
    "$NOTIFY" "🔴 Deploy $SHORT lỗi, không có bản trước để rollback." "$DEPLOY_DIR/shared/deploy-bootstrap.env"
  fi
  exit 1
fi
