#!/usr/bin/env bash
# POC giọng đọc T008 (VieNeu-TTS v3 Turbo): chạy trên server bởi người vận hành (Hậu).
# Tạo venv + cache model NGOÀI repo, chỉ cài engine cần đo, chạy CPU, không cần
# API key và không chạm container Hermes/Ops. Không tải model trên máy dev.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE_DIR="${VOICE_POC_HOME:-$HOME/voice-poc}"
VENV_DIR="$BASE_DIR/venv"
CACHE_DIR="$BASE_DIR/cache"
OUT_DIR="${VOICE_POC_OUT:-$BASE_DIR/out}"
RECORDED_DIR="${VOICE_POC_RECORDED_DIR:-$BASE_DIR/recorded}"
ENGINES="${VOICE_POC_ENGINES:-vieneu,kokoro,recorded}"
VIENEU_VERSION="${VIENEU_VERSION:-3.8.4}"
THREADS="${VOICE_POC_THREADS:-2}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

note() {
  printf '• %s\n' "$*"
}

die() {
  printf '❌ %s\n' "$*" >&2
  exit 1
}

case "$BASE_DIR" in
  "$REPO_ROOT" | "$REPO_ROOT"/*)
    die "VOICE_POC_HOME=$BASE_DIR nằm trong repo; chọn thư mục ngoài repo (mặc định \$HOME/voice-poc)"
    ;;
esac

case "$THREADS" in
  "" | *[!0-9]*) die "VOICE_POC_THREADS phải là số nguyên >= 1 (đang là '$THREADS')" ;;
esac
if [ "$THREADS" -lt 1 ]; then
  die "VOICE_POC_THREADS phải >= 1"
fi

command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "không thấy $PYTHON_BIN; cài Python >= 3.10 rồi chạy lại"
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
  die "cần Python >= 3.10 cho VieNeu; hiện tại: $("$PYTHON_BIN" --version 2>&1)"
fi

if ! command -v espeak-ng >/dev/null 2>&1 && ! command -v espeak >/dev/null 2>&1; then
  note "⚠ không thấy espeak-ng; VieNeu có thể cần để phiên âm — nếu chạy lỗi, cài bằng: sudo apt-get install -y espeak-ng"
fi

mkdir -p "$BASE_DIR" "$CACHE_DIR" "$OUT_DIR" "$RECORDED_DIR"

cat <<EOF
POC giọng đọc T008 — chạy trên server, CPU, không cần API key.

Sẽ dùng:
  - venv riêng:      $VENV_DIR
  - cache model:     $CACHE_DIR (ngoài repo)
  - WAV + báo cáo:   $OUT_DIR
  - WAV tự thu âm:   $RECORDED_DIR (đặt 01.wav, 02.wav, ... đúng thứ tự câu)

Cần trước khi tải:
  - đĩa trống: >= 8 GB (package + model VieNeu v3 Turbo; ONNX CPU, không cần GPU)
  - RAM: >= 4 GB (khuyến nghị 8 GB), 2+ vCPU
  - chỉ cài package vieneu==$VIENEU_VERSION; không cài Kokoro vì không có
    tiếng Việt chính thức và không tải model của engine bị bỏ qua

Script không chạy docker, không sửa container, không đọc/ghi key.
EOF

FREE_KB="$(df -Pk "$BASE_DIR" | awk 'NR==2 {print $4}')"
if [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt $((8 * 1024 * 1024)) ]; then
  note "⚠ chỉ còn $((FREE_KB / 1024 / 1024)) GB đĩa trống; nên dọn bớt trước khi tải model"
fi
if [ -r /proc/meminfo ]; then
  MEM_MB="$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo)"
  if [ -n "$MEM_MB" ] && [ "$MEM_MB" -lt 4096 ]; then
    note "⚠ máy chỉ có ${MEM_MB} MB RAM; VieNeu có thể hết bộ nhớ khi tổng hợp"
  fi
fi

if [ ! -x "$VENV_DIR/bin/python" ]; then
  note "tạo venv cách ly tại $VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi
if ! "$VENV_DIR/bin/python" -m pip --version >/dev/null 2>&1; then
  "$VENV_DIR/bin/python" -m ensurepip --upgrade
fi

INSTALLED_VERSION="$("$VENV_DIR/bin/python" -c 'import importlib.metadata as m; print(m.version("vieneu"))' 2>/dev/null || true)"
if [ "$INSTALLED_VERSION" != "$VIENEU_VERSION" ]; then
  note "cài vieneu==$VIENEU_VERSION (bản đang có: ${INSTALLED_VERSION:-chưa có})"
  PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1 \
    "$VENV_DIR/bin/python" -m pip install --upgrade "vieneu==$VIENEU_VERSION"
else
  note "đã có vieneu $INSTALLED_VERSION, không cài lại"
fi

export HF_HOME="$CACHE_DIR/huggingface"
export HUGGINGFACE_HUB_CACHE="$CACHE_DIR/huggingface/hub"
export TRANSFORMERS_CACHE="$CACHE_DIR/huggingface/transformers"
export TORCH_HOME="$CACHE_DIR/torch"
export XDG_CACHE_HOME="$CACHE_DIR/xdg"
export PIP_CACHE_DIR="$CACHE_DIR/pip"
export PYTHONUNBUFFERED=1
export OMP_NUM_THREADS="$THREADS"
mkdir -p "$HF_HOME" "$HUGGINGFACE_HUB_CACHE" "$TORCH_HOME" "$XDG_CACHE_HOME" "$PIP_CACHE_DIR"

RUNNER=()
if command -v ionice >/dev/null 2>&1 && ionice -c3 true >/dev/null 2>&1; then
  RUNNER+=(ionice -c3)
fi
if command -v nice >/dev/null 2>&1; then
  RUNNER+=(nice -n 19)
fi
note "chạy POC (engine: $ENGINES, threads: $THREADS, nice/ionice: ${RUNNER[*]:-không có})"
cd "$REPO_ROOT/services/video-factory"
"${RUNNER[@]}" "$VENV_DIR/bin/python" -m voice_poc \
  --engines "$ENGINES" \
  --out "$OUT_DIR" \
  --recorded-dir "$RECORDED_DIR" \
  --device cpu \
  --threads "$THREADS" \
  "$@"

note "WAV từng engine: $OUT_DIR/<engine>/full.wav và sentence-NN.wav"
note "Báo cáo: $OUT_DIR/report.md và $OUT_DIR/report.json"
note "Tải về cho Giám đốc nghe: scp -r <user>@<server>:$OUT_DIR ./voice-poc-out"
