#!/usr/bin/env bash
# Bật hook của repo cho bản clone này (chạy một lần sau khi clone).
# Dùng: scripts/install-hooks.sh
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
[ -f .githooks/pre-push ] || { echo "Thiếu .githooks/pre-push" >&2; exit 1; }
chmod +x .githooks/pre-push
git config core.hooksPath .githooks
echo "Đã bật hook: core.hooksPath=.githooks (pre-push)."
