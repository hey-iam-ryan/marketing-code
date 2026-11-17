#!/usr/bin/env python3
"""Worker Image Factory: tạo hình minh họa hoạt hình cho cảnh ``ai_image`` (T045).

Chạy trong container riêng, **không mạng, không key**, dùng một GPU. Ops ghi ``image.request``
(danh sách ``scene_id``, ``prompt``, ``seed``); worker kiểm prompt, ghép tiền tố phong cách hoạt
hình, tạo ``assets/ai-<scene_id>.png`` (1080×1920) bằng tên tạm rồi ``os.replace``, ghi
``images.json`` rồi cuối cùng ``images.done``; lỗi thì ``images.failed``. Chạy song song với lượt
giọng của Video Factory trên cùng gói nên dùng marker riêng ``.image.inprogress``.

Prompt đòi ảnh thật/ảnh chụp bị từ chối theo cảnh (``prompt_rejected``) dù Ops đã lọc: worker không tin đầu
vào. Bộ tạo hình là một đối tượng có ``generate(prompt, negative_prompt, seed, width, height)``
trả byte PNG; ``fake`` (thư viện chuẩn) dùng cho test và kiểm tra luồng, model thật thêm khi
đo trên GPU (phase 01 của plan T045).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import socket
import struct
import sys
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
# Trong image, protocol.py được chép cạnh worker; trong repo thì nằm ở services/video-factory.
if not (_HERE / "protocol.py").is_file():
    sys.path.insert(0, str(_HERE.parent / "video-factory"))

import protocol  # noqa: E402
from generators import GENERATORS, GeneratorUnavailable, InvalidGeneratorConfig  # noqa: E402  (chỉ thư viện chuẩn lúc import)

WIDTH, HEIGHT = 1080, 1920
DEFAULT_POLL_SECONDS = 5.0
STYLE_PREFIX = (
    "flat 2D cartoon illustration, hand-drawn editorial style, bold clean outlines, simple shapes, "
    "limited palette of deep navy #0F172A and amber #F59E0B with soft neutrals, no text, no letters"
)
NEGATIVE_PROMPT = (
    "photo, photograph, photorealistic, realistic skin, realistic face, 3d render, "
    "text, letters, watermark, logo, signature"
)
# Từ chỉ ảnh thật/chân dung thật (Anh + Việt, so không phân biệt hoa thường).
_REALISM_TERMS = (
    "photo", "photograph", "photorealistic", "photo-realistic", "hyperrealistic", "hyper-realistic",
    "realistic", "lifelike", "real person", "real people", "dslr", "35mm",
    "ảnh thật", "ảnh chụp", "chân thực", "như thật", "người thật",
)
_REALISM_RE = re.compile(
    r"(?<![\w])(" + "|".join(re.escape(term) for term in _REALISM_TERMS) + r")(?![\w])",
    re.IGNORECASE,
)


class PromptRejected(Exception):
    reason = "prompt_rejected"

    def __init__(self, failing: dict[str, str]) -> None:
        super().__init__("; ".join(f"{scene}: {why}" for scene, why in failing.items()))
        self.failing = failing


class Generator(Protocol):
    name: str
    model: str
    license: str

    def generate(self, prompt: str, negative_prompt: str, seed: int, width: int, height: int) -> bytes: ...


# Câu phủ định như "không giống mặt người thật" là yêu cầu an toàn, không phải đòi ảnh thật. Một từ
# cấm được bỏ qua khi trong cùng mệnh đề, tối đa 3 từ trước nó, có từ phủ định và giữa hai từ không có
# từ đảo ý hay nối mệnh đề ("không hoạt hình mà như thật", "no photo and realistic" bị từ chối).
_NEGATION_WORDS = frozenset({
    "không", "chẳng", "chả", "đừng", "tránh", "no", "not", "non", "never", "without", "avoid",
})
_CONTRAST_WORDS = frozenset({"mà", "nhưng", "và", "but", "and", "rather", "instead", "only", "merely"})
_CLAUSE_SPLIT_RE = re.compile(r"[.,;:!?()\[\]\"\n—–]")
_NEGATION_WINDOW = 3


def _is_negated(prompt: str, start: int) -> bool:
    clause = _CLAUSE_SPLIT_RE.split(prompt[:start])[-1]
    words = clause.lower().replace("-", " ").split()[-(_NEGATION_WINDOW + 1):]
    for index in range(len(words) - 1, -1, -1):
        if words[index] in _CONTRAST_WORDS:
            return False
        if words[index] in _NEGATION_WORDS:
            return True
    return False


def check_prompt(prompt: str) -> str | None:
    """Lý do từ chối prompt, hoặc ``None`` nếu được phép."""
    for found in _REALISM_RE.finditer(prompt):
        if not _is_negated(prompt, found.start()):
            return f"prompt đòi hình như ảnh thật: '{found.group(1)}'"
    return None


def styled_prompt(prompt: str) -> str:
    return f"{STYLE_PREFIX}. {prompt.strip()}"


def png_bytes(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """PNG một màu bằng thư viện chuẩn (RGB 8 bit)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    row = b"\x00" + bytes(rgb) * width
    raw = zlib.compress(row * height, 6)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


@dataclass
class FakeGenerator:
    """Bộ tạo hình giả: PNG một màu theo seed. Không GPU, không model; ghi lại lời gọi."""

    name: str = "fake"
    model: str = "fake/solid-color"
    license: str = "n/a"
    calls: list[dict[str, Any]] = field(default_factory=list)

    def generate(self, prompt: str, negative_prompt: str, seed: int, width: int, height: int) -> bytes:
        self.calls.append({"prompt": prompt, "negative_prompt": negative_prompt, "seed": seed})
        rgb = ((seed * 67) % 256, (seed * 131) % 256, (seed * 197) % 256)
        return png_bytes(width, height, rgb)


@dataclass
class ImageOutcome:
    content_id: str | None
    ok: bool
    reason: str
    failing_scenes: tuple[str, ...] = ()
    resumed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "content_id": self.content_id,
            "ok": self.ok,
            "reason": self.reason,
            "failing_scenes": list(self.failing_scenes),
            "resumed": self.resumed,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _rounded(value: object) -> float | None:
    return round(float(value), 3) if isinstance(value, (int, float)) else None


def _failure_reason(exc: BaseException) -> str:
    if isinstance(exc, (PromptRejected, GeneratorUnavailable)):
        return exc.reason
    if isinstance(exc, protocol.ProtocolError):
        return "bad_request"
    if _is_oom(exc) or isinstance(exc, MemoryError):
        return "oom"
    return "worker_error"


def _is_oom(exc: BaseException) -> bool:
    return (type(exc).__name__ == "OutOfMemoryError"
            or isinstance(exc, RuntimeError) and "out of memory" in str(exc).lower())


class ImageWorker:
    def __init__(self, root: str | Path, *, generator: Generator, owner: str | None = None,
                 stale_after_s: float | None = None) -> None:
        self.root = Path(root)
        self.generator = generator
        self.owner = owner or os.environ.get("IMAGE_WORKER_ID") or socket.gethostname()
        try:
            self.stale_after_s = float(stale_after_s if stale_after_s is not None else os.environ.get("IMAGE_CLAIM_STALE_SECONDS", "900"))
            if not math.isfinite(self.stale_after_s) or self.stale_after_s <= 0:
                raise ValueError
        except (TypeError, ValueError):
            raise InvalidGeneratorConfig("IMAGE_CLAIM_STALE_SECONDS phải là số dương") from None
        self.defer_on_resource_error = os.environ.get("IMAGE_DEFER_ON_RESOURCE_ERROR", "0") == "1"
        self.deferred_until: dict[str, float] = {}

    def run_once(self) -> ImageOutcome:
        """Xử lý tối đa một ``image.request`` đang chờ."""
        if self.defer_on_resource_error and isinstance(self.generator, _UnavailableGenerator):
            return ImageOutcome(None, True, "idle")
        pending = protocol.list_image_packages(self.root)
        for content_id in pending:
            if self.deferred_until.get(content_id, 0) > time.monotonic():
                continue
            self.deferred_until.pop(content_id, None)
            outcome = self.process(content_id)
            if outcome.reason != "idle":
                return outcome
        return ImageOutcome(None, True, "idle")

    def process(self, content_id: str) -> ImageOutcome:
        marker: Path | None = None
        resumed = False
        interrupted = False
        generating = False
        try:
            directory = protocol.package_dir(self.root, content_id)
            claim = protocol.claim_inprogress(directory, protocol.IMAGE_INPROGRESS_NAME, self.owner, self.stale_after_s)
            if claim is None:
                return ImageOutcome(None, True, "idle")
            marker, resumed = claim
            if not protocol.image_request_is_pending(directory):
                return ImageOutcome(None, True, "idle")
            request = protocol.read_image_request(self.root, content_id)
            images = request["images"]
            entries: list[dict[str, Any]] = []
            fallbacks: list[dict[str, str]] = []
            # Không để ảnh của lần chạy dở trước lọt vào composition khi cảnh rơi về preset.
            with protocol._locked_directory(directory):
                if not protocol._owns_inprogress_unlocked(marker, self.owner):
                    return ImageOutcome(content_id, False, "claim_lost")
                self._clean_leftovers(directory)
                assets = directory / protocol.ASSETS_DIR_NAME
                if assets.is_dir() and not assets.is_symlink():
                    for path in assets.glob("ai-*.png"):
                        if path.is_file() and not path.is_symlink():
                            path.unlink(missing_ok=True)
            pass_started = time.monotonic()
            budget = request.get("budget_seconds")
            for item in images:
                scene_id = item["scene_id"]
                if budget is not None and time.monotonic() - pass_started >= budget:
                    fallbacks.append({"scene_id": scene_id, "reason": "budget"})
                    if not protocol.touch_inprogress(marker, self.owner):
                        return ImageOutcome(content_id, False, "claim_lost")
                    continue
                if check_prompt(item["prompt"]):
                    fallbacks.append({"scene_id": scene_id, "reason": "prompt_rejected"})
                    if not protocol.touch_inprogress(marker, self.owner):
                        return ImageOutcome(content_id, False, "claim_lost")
                    continue
                started = time.monotonic()
                data = None
                for attempt in range(2):
                    try:
                        generating = True
                        data = self.generator.generate(
                            styled_prompt(item["prompt"]), NEGATIVE_PROMPT, item["seed"], WIDTH, HEIGHT
                        )
                        if not isinstance(data, bytes) or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                            raise ValueError("bộ tạo hình không trả PNG")
                        generating = False
                        break
                    except Exception as exc:
                        if isinstance(exc, GeneratorUnavailable):
                            raise
                        if self.defer_on_resource_error and (_is_oom(exc) or isinstance(exc, MemoryError)):
                            raise
                        generating = False
                        if attempt == 1:
                            data = None
                        elif not protocol.touch_inprogress(marker, self.owner):
                            return ImageOutcome(content_id, False, "claim_lost")
                if data is None:
                    fallbacks.append({"scene_id": scene_id, "reason": "generation_failed"})
                    if not protocol.touch_inprogress(marker, self.owner):
                        return ImageOutcome(content_id, False, "claim_lost")
                    continue
                name = protocol.image_asset_name(scene_id)
                with protocol._locked_directory(directory):
                    if not protocol._owns_inprogress_unlocked(marker, self.owner):
                        return ImageOutcome(content_id, False, "claim_lost")
                    protocol.atomic_write_bytes(directory / name, data)
                if not protocol.touch_inprogress(marker, self.owner):
                    return ImageOutcome(content_id, False, "claim_lost")
                entries.append({
                    "scene_id": item["scene_id"],
                    "file": name,
                    "seed": item["seed"],
                    "prompt": item["prompt"],
                    "seconds": round(time.monotonic() - started, 3),
                })

            with protocol._locked_directory(directory):
                if not protocol._owns_inprogress_unlocked(marker, self.owner):
                    return ImageOutcome(content_id, False, "claim_lost")
                protocol.atomic_write_json(directory / protocol.IMAGE_MANIFEST_NAME, {
                    "version": protocol.REQUEST_VERSION,
                    "content_id": content_id,
                    "script_hash": request.get("script_hash"),
                    "generator": self.generator.name,
                    "worker_id": self.owner,
                    "settings": getattr(self.generator, "settings", {}),
                    "model": self.generator.model,
                    "license": self.generator.license,
                    "style_prefix": STYLE_PREFIX,
                    "vram_cap_gb": getattr(self.generator, "vram_cap_gb", None),
                    "peak_vram_gb": _rounded(getattr(self.generator, "peak_vram_gb", None)),
                    "load_seconds": _rounded(getattr(self.generator, "load_seconds", None)),
                    "width": WIDTH,
                    "height": HEIGHT,
                    "images": entries,
                    "fallbacks": fallbacks,
                    "generated_at": _now(),
                })
                if not protocol._owns_inprogress_unlocked(marker, self.owner):
                    return ImageOutcome(content_id, False, "claim_lost")
                protocol.atomic_write_json(directory / protocol.IMAGE_DONE_NAME, {
                    "version": protocol.REQUEST_VERSION,
                    "content_id": content_id,
                    "status": "done",
                    "images": len(entries),
                    "resumed": resumed,
                    "generated_at": _now(),
                })
                (directory / protocol.IMAGE_FAILED_NAME).unlink(missing_ok=True)
            if fallbacks:
                counts = {reason: sum(item["reason"] == reason for item in fallbacks)
                          for reason in sorted({item["reason"] for item in fallbacks})}
                print(json.dumps({"content_id": content_id, "fallbacks": counts}, ensure_ascii=False), flush=True)
            return ImageOutcome(content_id, True, "images_done", (), resumed)
        except (KeyboardInterrupt, SystemExit):
            interrupted = True
            raise
        except Exception as exc:  # noqa: BLE001 - mọi lỗi đều thành images.failed, worker sống tiếp
            if marker is None or not protocol.owns_inprogress(marker, self.owner):
                return ImageOutcome(content_id, False, "claim_lost")
            if self.defer_on_resource_error and generating and (isinstance(exc, GeneratorUnavailable) or _is_oom(exc)):
                self.deferred_until[content_id] = time.monotonic() + self.stale_after_s
                return ImageOutcome(content_id, False, "deferred")
            reason = _failure_reason(exc)
            failing = tuple(getattr(exc, "failing", {}) or ())
            # Ops có thể thu hồi claim vì timeout sau lần kiểm tra ở trên.
            with protocol._locked_directory(directory):
                if not protocol._owns_inprogress_unlocked(marker, self.owner):
                    return ImageOutcome(content_id, False, "claim_lost")
                self._write_failed(content_id, reason, failing, str(exc))
            return ImageOutcome(content_id, False, reason, failing, resumed)
        finally:
            # Bị tắt giữa chừng thì giữ marker để lần sau biết là làm lại.
            if marker is not None and not interrupted:
                protocol.release_owned_inprogress(marker, self.owner)

    def _clean_leftovers(self, directory: Path) -> None:
        """Xóa file tạm của lần chạy bị tắt giữa chừng (chỉ file của worker này)."""
        assets = directory / protocol.ASSETS_DIR_NAME
        candidates = list(directory.glob(f".{protocol.IMAGE_MANIFEST_NAME}.*.tmp"))
        candidates += list(directory.glob(f".{protocol.IMAGE_DONE_NAME}.*.tmp"))
        candidates += list(directory.glob(f".{protocol.IMAGE_FAILED_NAME}.*.tmp"))
        if assets.is_dir() and not assets.is_symlink():
            candidates += list(assets.glob(".ai-*.png.*.tmp"))
        for path in candidates:
            if path.is_file() and not path.is_symlink():
                path.unlink(missing_ok=True)

    def _write_failed(self, content_id: str, reason: str, failing: Sequence[str], message: str) -> None:
        try:
            directory = protocol.package_dir(self.root, content_id)
            if not directory.is_dir():
                return
            protocol.atomic_write_json(directory / protocol.IMAGE_FAILED_NAME, {
                "version": protocol.REQUEST_VERSION,
                "content_id": content_id,
                "status": "failed",
                "reason": reason,
                "failing_scenes": list(failing),
                "errors": [{"message": message[:500]}],
                "generated_at": _now(),
            })
        except Exception:  # noqa: BLE001 - không ghi được thì Ops thấy timeout
            pass


def build_generator(kind: str) -> Generator:
    """``fake`` cho test; ``sdxl``/``flux`` nạp model thật (cần GPU, torch, model mount)."""
    if kind == "fake":
        return FakeGenerator()
    factory = GENERATORS.get(kind)
    if factory is None:
        raise GeneratorUnavailable(f"bộ tạo hình chưa hỗ trợ: {kind}")
    started = time.monotonic()
    generator = factory()
    generator.load_seconds = time.monotonic() - started
    return generator


class _UnavailableGenerator:
    """Model không nạp được: mỗi yêu cầu ghi ``images.failed`` (``model_unavailable``), worker không chết."""

    name = "unavailable"
    model = ""
    license = ""

    def __init__(self, error: GeneratorUnavailable) -> None:
        self.error = error

    def generate(self, *args: object, **kwargs: object) -> bytes:
        raise GeneratorUnavailable(str(self.error))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--packages", type=Path, default=Path("/packages"), help="kho gói dùng chung")
    parser.add_argument(
        "--generator", choices=("fake", *GENERATORS), default=os.environ.get("IMAGE_GENERATOR", "fake")
    )
    parser.add_argument("--poll", type=float, default=DEFAULT_POLL_SECONDS)
    parser.add_argument("--once", action="store_true", help="xử lý tối đa một yêu cầu rồi thoát")
    args = parser.parse_args(argv)

    # Kho gói dùng chung với Ops: file/thư mục mới phải ghi được cho nhóm (Ops dọn hình cũ).
    os.umask(0o002)
    try:
        generator = build_generator(args.generator)
    except InvalidGeneratorConfig as exc:
        print(json.dumps({"ok": False, "reason": "invalid_config", "error": str(exc)}, ensure_ascii=False), flush=True)
        return 1
    except GeneratorUnavailable as exc:
        print(json.dumps({"ok": False, "reason": "model_unavailable", "error": str(exc)}, ensure_ascii=False), flush=True)
        generator = _UnavailableGenerator(exc)
    try:
        worker = ImageWorker(args.packages, generator=generator)
    except InvalidGeneratorConfig as exc:
        print(json.dumps({"ok": False, "reason": "invalid_config", "error": str(exc)}, ensure_ascii=False), flush=True)
        return 1
    while True:
        outcome = worker.run_once()
        if outcome.reason != "idle" or args.once:
            print(json.dumps(outcome.as_dict(), ensure_ascii=False), flush=True)
        if args.once:
            return 0 if outcome.ok else 1
        if outcome.reason == "idle":
            time.sleep(max(0.5, args.poll))


if __name__ == "__main__":
    raise SystemExit(main())
