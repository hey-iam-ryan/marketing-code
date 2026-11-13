#!/usr/bin/env bash
# POC giọng đọc T008 (VieNeu-TTS v3 Turbo): chạy trên server bởi người vận hành (Hậu).
# Tạo venv + cache model NGOÀI repo, chỉ cài engine cần đo, chạy CPU, không cần
# API key và không chạm container Hermes/Ops. Không tải model trên máy dev.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
BASE_DIR="${VOICE_POC_HOME:-$HOME/voice-poc}"
VENV_DIR="$BASE_DIR/venv"
CACHE_DIR="$BASE_DIR/cache"
OUT_DIR="${VOICE_POC_OUT:-$BASE_DIR/out}"
RECORDED_DIR="${VOICE_POC_RECORDED_DIR:-$BASE_DIR/recorded}"
ENGINES="${VOICE_POC_ENGINES:-vieneu,kokoro,recorded}"
VIENEU_VERSION="3.8.4"
CONSTRAINTS_FILE="$REPO_ROOT/scripts/voice-poc-constraints.txt"
THREADS="${VOICE_POC_THREADS:-2}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

note() {
  printf '• %s\n' "$*"
}

die() {
  printf '❌ %s\n' "$*" >&2
  exit 1
}

for arg in "$@"; do
  case "$arg" in
    --out | --out=* | --recorded-dir | --recorded-dir=*)
      die "dùng VOICE_POC_OUT / VOICE_POC_RECORDED_DIR thay cho $arg (script tự kiểm tra đường dẫn ngoài repo)"
      ;;
  esac
done

REQUESTED_ENGINES="$ENGINES"
previous=""
for arg in "$@"; do
  if [ "$previous" = "--engines" ]; then
    REQUESTED_ENGINES="$arg"
  fi
  case "$arg" in
    --engines=*) REQUESTED_ENGINES="${arg#*=}" ;;
  esac
  previous="$arg"
done
ENGINE_LIST="${REQUESTED_ENGINES// /}"
NEEDS_VIENEU=0
case ",$ENGINE_LIST," in
  *,vieneu,*) NEEDS_VIENEU=1 ;;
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

resolve_path() {
  "$PYTHON_BIN" -c 'import os, sys; print(os.path.realpath(os.path.expanduser(sys.argv[1])))' "$1"
}

REPO_ROOT="$(resolve_path "$REPO_ROOT")"
BASE_DIR="$(resolve_path "$BASE_DIR")"
VENV_DIR="$BASE_DIR/venv"
CACHE_DIR="$BASE_DIR/cache"
OUT_DIR="$(resolve_path "$OUT_DIR")"
RECORDED_DIR="$(resolve_path "$RECORDED_DIR")"
[ -n "$BASE_DIR" ] && [ -n "$OUT_DIR" ] && [ -n "$RECORDED_DIR" ] || die "không resolve được đường dẫn"

ensure_outside_repo() {
  case "$1" in
    "$REPO_ROOT" | "$REPO_ROOT"/*)
      die "$2=$1 nằm trong repo; chọn thư mục ngoài repo"
      ;;
  esac
}
ensure_outside_repo "$BASE_DIR" "VOICE_POC_HOME"
ensure_outside_repo "$OUT_DIR" "VOICE_POC_OUT"
ensure_outside_repo "$RECORDED_DIR" "VOICE_POC_RECORDED_DIR"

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

Ước tính tải (ước tính, có thể đổi theo phiên bản):
  - package + venv:                 ~1 GB
  - model VieNeu v3 Turbo + tokenizer: ~1 GB
  - đĩa trống cần: >= 4 GB (khuyến nghị 8 GB)
  - RAM khả dụng cần: >= 2 GB (khuyến nghị tổng 8 GB), 2+ vCPU
  - chỉ cài package vieneu==$VIENEU_VERSION; không cài Kokoro vì không có
    tiếng Việt chính thức và không tải model của engine bị bỏ qua

Script không chạy docker, không sửa container, không cần key.
EOF

FORCE="${VOICE_POC_FORCE:-0}"
FREE_KB="$(df -Pk "$BASE_DIR" 2>/dev/null | awk 'NR==2 {print $4}')" || FREE_KB=""
if [ -z "$FREE_KB" ]; then
  note "⚠ không đọc được dung lượng đĩa trống của $BASE_DIR; bỏ qua kiểm tra đĩa"
elif [ "$FREE_KB" -lt $((4 * 1024 * 1024)) ]; then
  if [ "$FORCE" = "1" ]; then
    note "⚠ chỉ còn $((FREE_KB / 1024 / 1024)) GB đĩa trống (< 4 GB), tiếp tục vì VOICE_POC_FORCE=1"
  else
    die "chỉ còn $((FREE_KB / 1024 / 1024)) GB đĩa trống, cần >= 4 GB; dọn bớt hoặc đặt VOICE_POC_FORCE=1"
  fi
fi
if [ -r /proc/meminfo ]; then
  MEM_AVAILABLE_MB="$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo)"
  if [ -n "$MEM_AVAILABLE_MB" ] && [ "$MEM_AVAILABLE_MB" -lt 2048 ]; then
    if [ "$FORCE" = "1" ]; then
      note "⚠ chỉ còn ${MEM_AVAILABLE_MB} MB RAM khả dụng (< 2 GB), tiếp tục vì VOICE_POC_FORCE=1"
    else
      die "chỉ còn ${MEM_AVAILABLE_MB} MB RAM khả dụng, cần >= 2 GB; đóng bớt tiến trình hoặc đặt VOICE_POC_FORCE=1"
    fi
  fi
else
  note "⚠ không đọc được /proc/meminfo; bỏ qua kiểm tra RAM khả dụng"
fi

confirm_download() {
  if [ "${VOICE_POC_YES:-0}" = "1" ]; then
    return 0
  fi
  if [ -t 0 ]; then
    local answer
    printf 'Tiếp tục cài/tải (ước tính ~2 GB)? [y/N] '
    if ! read -r answer; then
      return 1
    fi
    case "$answer" in
      y | Y | yes | YES | Yes) return 0 ;;
    esac
  fi
  return 1
}

if ! confirm_download; then
  die "chưa xác nhận tải/cài; đặt VOICE_POC_YES=1 hoặc chạy trong terminal rồi trả lời y"
fi
note "đã xác nhận tải/cài"

export HF_HOME="$CACHE_DIR/huggingface"
export HUGGINGFACE_HUB_CACHE="$CACHE_DIR/huggingface/hub"
export TRANSFORMERS_CACHE="$CACHE_DIR/huggingface/transformers"
export TORCH_HOME="$CACHE_DIR/torch"
export XDG_CACHE_HOME="$CACHE_DIR/xdg"
export PIP_CACHE_DIR="$CACHE_DIR/pip"
export TMPDIR="$CACHE_DIR/tmp"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONUNBUFFERED=1
export OMP_NUM_THREADS="$THREADS"
if [ "${VOICE_POC_KEEP_HF_TOKEN:-0}" = "1" ]; then
  note "giữ HF_TOKEN/HUGGING_FACE_HUB_TOKEN vì VOICE_POC_KEEP_HF_TOKEN=1"
else
  unset HF_TOKEN HUGGING_FACE_HUB_TOKEN
  note "đã bỏ HF_TOKEN/HUGGING_FACE_HUB_TOKEN khỏi môi trường (VOICE_POC_KEEP_HF_TOKEN=1 để giữ)"
fi
mkdir -p "$HF_HOME" "$HUGGINGFACE_HUB_CACHE" "$TORCH_HOME" "$XDG_CACHE_HOME" "$PIP_CACHE_DIR" "$TMPDIR"

RUNNER=()
if command -v ionice >/dev/null 2>&1 && ionice -c3 true >/dev/null 2>&1; then
  RUNNER+=(ionice -c3)
fi
if command -v nice >/dev/null 2>&1; then
  RUNNER+=(nice -n 19)
fi
run_limited() {
  if [ "${#RUNNER[@]}" -gt 0 ]; then
    "${RUNNER[@]}" "$@"
  else
    "$@"
  fi
}

RUN_PYTHON="$PYTHON_BIN"
if [ "$NEEDS_VIENEU" = "1" ]; then
  [ -f "$CONSTRAINTS_FILE" ] || die "thiếu $CONSTRAINTS_FILE trong repo"

  if [ ! -x "$VENV_DIR/bin/python" ]; then
    note "tạo venv cách ly tại $VENV_DIR"
    if ! run_limited "$PYTHON_BIN" -m venv "$VENV_DIR"; then
      die "không tạo được venv; trên Debian/Ubuntu cài python3-venv: sudo apt-get install -y python3-venv"
    fi
  fi
  if ! "$VENV_DIR/bin/python" -m pip --version >/dev/null 2>&1; then
    run_limited "$VENV_DIR/bin/python" -m ensurepip --upgrade
  fi

  INSTALLED_VERSION="$("$VENV_DIR/bin/python" -c 'import importlib.metadata as m; print(m.version("vieneu"))' 2>/dev/null || true)"
  if [ "$INSTALLED_VERSION" != "$VIENEU_VERSION" ]; then
    note "cài vieneu==$VIENEU_VERSION (bản đang có: ${INSTALLED_VERSION:-chưa có})"
    export PIP_DISABLE_PIP_VERSION_CHECK=1
    export PIP_NO_INPUT=1
    run_limited "$VENV_DIR/bin/python" -m pip install --upgrade \
      --only-binary=:all: \
      --constraint "$CONSTRAINTS_FILE" "vieneu==$VIENEU_VERSION"
  else
    note "đã có vieneu $INSTALLED_VERSION, không cài lại"
  fi
  RUN_PYTHON="$VENV_DIR/bin/python"
else
  note "engine '$REQUESTED_ENGINES' không cần vieneu; bỏ qua tạo venv/cài package"
fi

if [ -w /proc/self/oom_score_adj ]; then
  if printf '1000\n' > /proc/self/oom_score_adj 2>/dev/null; then
    note "đặt oom_score_adj=1000 để kernel ưu tiên kill POC trước Hermes/Ops"
  else
    note "⚠ không đặt được oom_score_adj=1000; bỏ qua (không ảnh hưởng kết quả)"
  fi
fi

note "chạy POC (engine: $REQUESTED_ENGINES, threads: $THREADS, nice/ionice: ${RUNNER[*]:-không có})"
cd "$REPO_ROOT/services/video-factory"
POC_CMD=("$RUN_PYTHON" -m voice_poc
  --engines "$REQUESTED_ENGINES"
  --out "$OUT_DIR"
  --recorded-dir "$RECORDED_DIR"
  --device cpu
  --threads "$THREADS"
  "$@")
run_limited "${POC_CMD[@]}"

note "WAV từng engine: $OUT_DIR/<engine>/full.wav và sentence-NN.wav"
note "Báo cáo: $OUT_DIR/report.md và $OUT_DIR/report.json"
note "Tải về cho Giám đốc nghe: scp -r <user>@<server>:$OUT_DIR ./voice-poc-out"
