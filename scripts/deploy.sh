#!/usr/bin/env bash
# Triển khai một commit lên máy hiện tại (server 24/7 do người vận hành kỹ thuật quản lý, Q14).
# Chạy trên server: scripts/deploy-ssh.sh gọi qua SSH (từ .github/workflows/deploy.yml), hoặc chạy tay.
#
# Cấu trúc trên máy:
#   $DEPLOY_DIR/shared/settings.env          cấu hình KHÔNG bí mật (image, giới hạn RAM, SECRETS_MODE)
#   $DEPLOY_DIR/shared/secrets/hermes.env    key của Hermes   (SECRETS_MODE=file, chmod 600)
#   $DEPLOY_DIR/shared/secrets/ops.env       key của Ops      (Phase 3, chmod 600)
#   $DEPLOY_DIR/shared/deploy-bootstrap.env  (chế độ bitwarden, tùy chọn) token để báo Telegram
#   $DEPLOY_DIR/releases/<sha>/              mỗi lần deploy một thư mục
#   $DEPLOY_DIR/current -> releases/<sha>    symlink, đổi nguyên tử, rollback = trỏ lại bản trước
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$HOME/marketing-deploy}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
SHA="${GITHUB_SHA:-$(git -C "$SRC" rev-parse HEAD)}"
SHORT="${SHA:0:7}"
REL="$DEPLOY_DIR/releases/$SHA"
SHARED="$DEPLOY_DIR/shared"
KEEP=5
NOTIFY="$SRC/scripts/notify.sh"
export DEPLOY_DIR

mkdir -p "$DEPLOY_DIR/releases" "$SHARED"

# Thư mục tạm riêng của lần deploy (DOCKER_CONFIG tạm cho docker login, log build). Dọn khi thoát
# để token/tệp tạm không nằm lại trên host dùng chung.
DEPLOY_TMP_DIR="$(mktemp -d "$DEPLOY_DIR/.deploy-tmp.XXXXXX")"
trap 'rm -rf "$DEPLOY_TMP_DIR"' EXIT
export DEPLOY_TMP_DIR

# ---- Cấu hình không bí mật ----
if [ ! -f "$SHARED/settings.env" ]; then
  echo "❌ Thiếu $SHARED/settings.env. Chép từ infra/settings.env.example (không chứa bí mật)."; exit 1
fi
if grep -Ev '^SECRETS_MODE=' "$SHARED/settings.env" | grep -Eq '^[A-Z0-9_]*(TOKEN|_KEY|SECRET|PASSWORD)[A-Z0-9_]*=.+'; then
  echo "❌ settings.env có vẻ chứa bí mật. Chuyển key đó vào shared/secrets/*.env hoặc Bitwarden."; exit 1
fi
if ! grep -Eq '^HERMES_INFERENCE_MODEL=[^[:space:]#]+' "$SHARED/settings.env"; then
  echo "❌ Chọn HERMES_INFERENCE_MODEL trong settings.env sau B3."; exit 1
fi
SECRETS_MODE="$(grep -E '^SECRETS_MODE=' "$SHARED/settings.env" | cut -d= -f2- || true)"
SECRETS_MODE="${SECRETS_MODE:-file}"
export SECRETS_MODE

# ---- Bí mật (chế độ file): kiểm tra trước khi đụng tới container đang chạy ----
check_secret_file() {  # $1 = service, $2.. = key bắt buộc
  local svc="$1"; shift; local f="$SHARED/secrets/$svc.env"
  [ -f "$f" ] || { echo "❌ Thiếu $f. Tạo bằng: ./scripts/init-secrets.sh $svc"; return 1; }
  chmod 600 "$f"                                   # luôn ép quyền chỉ chủ máy đọc được
  local k missing=""
  for k in "$@"; do grep -Eq "^$k=.+" "$f" || missing="$missing $k"; done
  [ -z "$missing" ] || { echo "❌ $f còn thiếu:$missing (./scripts/init-secrets.sh $svc)"; return 1; }
  echo "✅ Key của $svc đủ (không in giá trị)"
}
# Chỉ sao chép các biến ops-mcp thực sự dùng, giữ nguyên cú pháp giá trị env.
write_ops_mcp_env() {  # $1 = ops.env, $2 = ops-mcp.env
  local source="$1" target="$2" tmp
  tmp="$(mktemp "${target}.tmp.XXXXXX")"
  chmod 600 "$tmp"
  if [ -f "$source" ]; then
    if ! awk -F= '$1 ~ /^(TELEGRAM_CHANNEL_BOT_TOKEN|OPENROUTER_API_KEY|OPENCODE_API_KEY|MODEL_WRITER_VN|MODEL_REVIEWER|MODEL_CHEAP|TEXT_LLM_PROVIDER|TEXT_LLM_MAX_REQUESTS|STORY_LLM_PROVIDER|STORY_MODEL|STORY_LLM_MAX_REQUESTS|STORY_LLM_MAX_TOKENS)$/ { print }' "$source" >"$tmp"; then
      rm -f "$tmp"
      return 1
    fi
  fi
  mv -f "$tmp" "$target"
}
if [ "$SECRETS_MODE" = "file" ]; then
  chmod 700 "$SHARED/secrets" 2>/dev/null || true
  check_secret_file hermes TELEGRAM_BOT_TOKEN TELEGRAM_OWNER_ID TELEGRAM_ALLOWED_USERS OPENROUTER_API_KEY GITHUB_TOKEN
  # OWNER_ID: một ID số nhận thông báo deploy. ALLOWED_USERS: các ID số cách nhau bằng dấu
  # phẩy (thành viên ngang quyền), bắt buộc gồm OWNER_ID; không cho '*'. Không in giá trị.
  owner_id="$(sed -n 's/^TELEGRAM_OWNER_ID=//p' "$SHARED/secrets/hermes.env")"
  allowed_users="$(sed -n 's/^TELEGRAM_ALLOWED_USERS=//p' "$SHARED/secrets/hermes.env" | tr -d '[:space:]')"
  if ! [[ "$owner_id" =~ ^[0-9]+$ ]] || ! [[ "$allowed_users" =~ ^[0-9]+(,[0-9]+)*$ ]] \
     || [[ ",$allowed_users," != *",$owner_id,"* ]]; then
    echo "❌ TELEGRAM_OWNER_ID phải là một ID số; TELEGRAM_ALLOWED_USERS là các ID số cách nhau bằng dấu phẩy và phải có TELEGRAM_OWNER_ID."; exit 1
  fi
  # Ops chưa cần key để chạy; nếu có file, bảo vệ quyền mà không bắt buộc key nền tảng.
  if [ -f "$SHARED/secrets/ops.env" ]; then
    check_secret_file ops
    # Nút duyệt dùng ID của Giám đốc; hai file lệch nhau thì Ops từ chối mọi lượt bấm.
    ops_owner_id="$(sed -n 's/^TELEGRAM_OWNER_ID=//p' "$SHARED/secrets/ops.env" | tr -d '[:space:]')"
    if [ -n "$ops_owner_id" ] && [ "$ops_owner_id" != "$owner_id" ]; then
      echo "❌ TELEGRAM_OWNER_ID trong ops.env phải trùng TELEGRAM_OWNER_ID của hermes.env (không in giá trị)."; exit 1
    fi
  fi
  write_ops_mcp_env "$SHARED/secrets/ops.env" "$SHARED/secrets/ops-mcp.env"
  # dashboard.env (nếu có) cũng phải 600 như các file khác; validator kiểm tra nội dung sau.
  if [ -f "$SHARED/secrets/dashboard.env" ]; then chmod 600 "$SHARED/secrets/dashboard.env"; fi
elif [ "$SECRETS_MODE" != "bitwarden" ]; then
  echo "❌ SECRETS_MODE phải là 'file' hoặc 'bitwarden' (đang là '$SECRETS_MODE')"; exit 1
fi

# ---- Dashboard Hermes (tùy chọn): kiểm tra trước khi rsync/đổi symlink/up ----
# Không source settings.env; validator đọc file bằng Python và chỉ in tên biến/lý do.
dash_rc=0
dash_out="$(python3 "$SRC/scripts/dashboard_config.py" --settings "$SHARED/settings.env" \
  --secrets-dir "$SHARED/secrets" --mode "$SECRETS_MODE")" || dash_rc=$?
printf '%s\n' "$dash_out" | while IFS=$'\t' read -r status label reason; do
  [ -n "$status" ] || continue
  if [ "$status" = "OK" ]; then
    echo "✅ $label"
  else
    echo "❌ $label: $reason"
  fi
done
[ "$dash_rc" -eq 0 ] || { echo "❌ Cấu hình dashboard chưa đạt; dừng trước khi đổi runtime."; exit 1; }

echo "▶ Chuẩn bị release $SHORT (bí mật: $SECRETS_MODE)"
rsync -a --delete --exclude .git --exclude 'infra/secrets/*.env' "$SRC/" "$REL/"
ln -sfn "$SHARED/settings.env" "$REL/infra/.env"
if [ "$SECRETS_MODE" = "file" ]; then
  for f in "$SHARED"/secrets/*.env; do [ -e "$f" ] && ln -sfn "$f" "$REL/infra/secrets/$(basename "$f")"; done
fi
chmod +x "$REL/infra/healthcheck.sh"

echo "▶ Kiểm tra cấu hình"
docker compose -f "$REL/infra/docker-compose.yml" config -q

PREV="$(readlink "$DEPLOY_DIR/current" 2>/dev/null || true)"
ln -sfn "$REL" "$DEPLOY_DIR/current"

# --force-recreate: bind mount lấy đường dẫn qua symlink `current`, Docker chỉ phân giải lúc TẠO
# container. Container không đổi image/config sẽ không được tạo lại và vẫn trỏ vào release cũ; khi
# release đó bị xoá (giữ $KEEP bản) thì thư mục mount thành rỗng (Hermes mất skill truong-phong, #201)
# và file mount kẹt bản cũ. Tạo lại mọi container để tất cả mount đúng release đang chạy.
#
# Image được chuẩn bị trước bằng scripts/deploy-docker.sh: chỉ kéo image thiếu (thử lại + mirror),
# rồi compose build bằng docker driver mặc định. Deploy không dùng builder docker-container của CI
# (video-factory-ci): builder đó có image store riêng nên luôn phải hỏi registry cho base image.
export DEPLOY_BUILD_LOG="$DEPLOY_DIR/.deploy-build.log"
up() {
  (
    cd "$DEPLOY_DIR/current/infra" || exit 1
    bash "$SRC/scripts/deploy-docker.sh" pull || exit 1
    bash "$SRC/scripts/deploy-docker.sh" up
  )
}

# Rollback chỉ cần đưa container về release trước: không đọc Compose JSON, không kéo image, không
# phụ thuộc python3. Nhờ vậy rollback vẫn chạy khi bước chuẩn bị image của deploy mới hỏng.
up_minimal() {
  (
    cd "$DEPLOY_DIR/current/infra" || exit 1
    BUILDX_BUILDER=default docker compose up -d --build --force-recreate --remove-orphans
  )
}

echo "▶ Khởi chạy"
if up && "$DEPLOY_DIR/current/infra/healthcheck.sh"; then
  echo "$SHA" > "$DEPLOY_DIR/last_good"
  # Giữ $KEEP bản gần nhất (vòng lặp thay cho xargs -r để chạy được cả trên macOS lẫn Linux)
  ls -1dt "$DEPLOY_DIR"/releases/* | tail -n +$((KEEP + 1)) | while read -r old; do
    if [ "$old" != "$REL" ] && [ "$old" != "$PREV" ]; then rm -rf "$old"; fi
  done
  "$NOTIFY" "✅ Deploy $SHORT thành công"
  echo "✅ Deploy $SHORT thành công"
else
  echo "❌ Deploy $SHORT lỗi"
  if [ -n "$PREV" ] && [ -d "$PREV" ]; then
    echo "↩ Rollback về $(basename "$PREV" | cut -c1-7)"
    ln -sfn "$PREV" "$DEPLOY_DIR/current"
    up_minimal || true
    "$NOTIFY" "🔴 Deploy $SHORT lỗi, đã rollback về $(basename "$PREV" | cut -c1-7). Xem log GitHub Actions."
  else
    "$NOTIFY" "🔴 Deploy $SHORT lỗi, không có bản trước để rollback."
  fi
  exit 1
fi
