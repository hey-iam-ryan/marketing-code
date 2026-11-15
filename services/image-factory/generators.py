"""Bộ tạo hình model thật cho image-factory (T045): SDXL base 1.0 và FLUX.1 [schnell] nén 4 bit.

Chỉ nạp trong container có GPU: ``torch``/``diffusers`` import lười, thiếu thì ném
``GeneratorUnavailable`` để worker ghi ``images.failed`` (``model_unavailable``) thay vì chết.
Model đọc từ cache Hugging Face mount chỉ đọc (``HF_HOME``, ``HF_HUB_OFFLINE=1``), ghim revision;
container không mạng nên không bao giờ tải.

VRAM bị chặn cứng bằng ``torch.cuda.set_per_process_memory_fraction`` theo ``IMAGE_FACTORY_VRAM_GB``
(mặc định 12, giới hạn chủ server đặt). Hình sinh ở độ phân giải gốc của model (khoảng 1 MP, tỉ lệ dọc)
rồi phóng lên 1080×1920 bằng Lanczos, vì cả hai model kém đi khi sinh thẳng 2 MP.
"""
from __future__ import annotations

import io
import hashlib
import os
import re
from pathlib import Path
from typing import Any

SDXL_REPO = "stabilityai/stable-diffusion-xl-base-1.0"
SDXL_REVISION = "462165984030d82259a11f4367a4eed129e94a7b"
SDXL_LICENSE = "CreativeML Open RAIL++-M"
VAE_REPO = "madebyollin/sdxl-vae-fp16-fix"
VAE_REVISION = "207b116dae70ace3637169f1ddd2434b91b3a8cd"
ACCEL_LORAS = {
    "lightning": ("ByteDance/SDXL-Lightning", "c9a24f48e1c025556787b0c58dd67a091ece2e44", "sdxl_lightning_8step_lora.safetensors"),
    "lcm": ("latent-consistency/lcm-lora-sdxl", "a18548dd4956b174ec5b0d78d340c8dae0a129cd", "pytorch_lora_weights.safetensors"),
}
FLUX_REPO = "black-forest-labs/FLUX.1-schnell"
FLUX_REVISION = "741f7c3ce8b383c54771c7003378a50191e9efe9"
FLUX_LICENSE = "Apache-2.0"

# Kích thước sinh (bội số 64, khoảng 1 MP, gần 9:16) trước khi phóng lên 1080×1920.
SDXL_SIZE = (768, 1344)
FLUX_SIZE = (768, 1360)
FLUX_STEPS = 4


class GeneratorUnavailable(Exception):
    """Không có model/GPU/thư viện để tạo hình; worker ghi ``images.failed`` lý do ``model_unavailable``."""

    reason = "model_unavailable"


class InvalidGeneratorConfig(GeneratorUnavailable):
    """Cấu hình không hợp lệ phải dừng khi khởi động."""


def _unavailable(message: str) -> Exception:
    return GeneratorUnavailable(message)


def _vram_cap_gb() -> float:
    try:
        return max(1.0, float(os.environ.get("IMAGE_FACTORY_VRAM_GB", "12")))
    except ValueError:
        return 12.0


class _Base:
    name = "base"
    model = ""
    license = ""
    size = (768, 1344)

    def __init__(self) -> None:
        try:
            import torch  # noqa: F401
        except ImportError as exc:
            raise _unavailable(f"thiếu torch trong image: {exc}") from None
        import torch

        if not torch.cuda.is_available():
            raise _unavailable("không thấy GPU CUDA trong container")
        total_gb = torch.cuda.get_device_properties(0).total_memory / 1024**3
        cap = min(_vram_cap_gb(), total_gb)
        torch.cuda.set_per_process_memory_fraction(cap / total_gb, 0)
        self.vram_cap_gb = round(cap, 2)
        self._torch = torch
        self.pipe = self._load()
        self.peak_vram_gb = 0.0

    def _load(self) -> Any:  # pragma: no cover - cần GPU
        raise NotImplementedError

    def _call(self, prompt: str, negative_prompt: str, generator: Any) -> Any:  # pragma: no cover
        raise NotImplementedError

    def generate(self, prompt: str, negative_prompt: str, seed: int, width: int, height: int) -> bytes:
        torch = self._torch
        torch.cuda.reset_peak_memory_stats(0)
        generator = torch.Generator(device="cpu").manual_seed(seed)
        image = self._call(prompt, negative_prompt, generator)
        self.peak_vram_gb = max(self.peak_vram_gb, torch.cuda.max_memory_allocated(0) / 1024**3)
        return _to_png(image, width, height)


class SdxlGenerator(_Base):
    name = "sdxl"
    model = f"{SDXL_REPO}@{SDXL_REVISION[:7]}"
    license = SDXL_LICENSE
    size = SDXL_SIZE

    def __init__(self) -> None:
        self.settings = self.read_settings()
        super().__init__()

    @staticmethod
    def read_settings() -> dict[str, Any]:
        accel = os.environ.get("IMAGE_SDXL_ACCEL", "lightning")
        modes = {"none": (28, 6.0), "lightning": (8, 0.0), "lcm": (8, 1.5)}
        if accel not in modes:
            raise InvalidGeneratorConfig("IMAGE_SDXL_ACCEL phải là none, lightning hoặc lcm")
        style = os.environ.get("IMAGE_STYLE_LORA", "")
        try:
            scale = float(os.environ.get("IMAGE_STYLE_LORA_SCALE", "0.8"))
        except ValueError:
            raise InvalidGeneratorConfig("IMAGE_STYLE_LORA_SCALE phải là số trong khoảng (0, 2]") from None
        if not 0 < scale <= 2:
            raise InvalidGeneratorConfig("IMAGE_STYLE_LORA_SCALE phải là số trong khoảng (0, 2]")
        if style and (not re.fullmatch(r"[A-Za-z0-9._-]+\.safetensors", style) or ".." in style):
            raise InvalidGeneratorConfig("IMAGE_STYLE_LORA phải là tên file .safetensors hợp lệ")
        if style and not (Path("/models/loras") / style).is_file():
            raise InvalidGeneratorConfig(f"không tìm thấy IMAGE_STYLE_LORA: {style}")
        loras = []
        if accel != "none":
            repo, revision, _ = ACCEL_LORAS[accel]
            loras.append({"name": repo, "revision": revision, "license": "openrail++", "scale": 1.0})
        if style:
            try:
                with (Path("/models/loras") / style).open("rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
            except OSError as exc:
                raise InvalidGeneratorConfig(f"không đọc được IMAGE_STYLE_LORA: {exc}") from None
            loras.append({"name": style, "sha256": digest,
                          "license": "unknown (do người vận hành cung cấp)", "scale": scale})
        steps, guidance = modes[accel]
        return {"accel": accel, "steps": steps, "guidance": guidance,
                "vae": {"name": VAE_REPO, "revision": VAE_REVISION, "license": "MIT"},
                "loras": loras, "vae_tiling": _vram_cap_gb() < 11,
                "compile": os.environ.get("IMAGE_SDXL_COMPILE", "0") == "1"}

    def _load(self) -> Any:  # pragma: no cover - cần GPU
        try:
            from diffusers import AutoencoderKL, EulerDiscreteScheduler, LCMScheduler, StableDiffusionXLPipeline
            from huggingface_hub import hf_hub_download
        except ImportError as exc:
            raise _unavailable(f"thiếu diffusers hoặc huggingface_hub: {exc}") from None
        try:
            vae = AutoencoderKL.from_pretrained(VAE_REPO, revision=VAE_REVISION,
                                                torch_dtype=self._torch.float16, local_files_only=True)
        except (OSError, ValueError, RuntimeError, KeyError, ImportError) as exc:
            raise _unavailable(f"không nạp được {VAE_REPO} từ cache: {exc}") from None
        try:
            pipe = StableDiffusionXLPipeline.from_pretrained(
                SDXL_REPO, revision=SDXL_REVISION, variant="fp16", vae=vae,
                torch_dtype=self._torch.float16, use_safetensors=True, local_files_only=True)
            accel = self.settings["accel"]
            if accel != "none":
                repo, revision, filename = ACCEL_LORAS[accel]
                path = hf_hub_download(repo, filename, revision=revision, local_files_only=True)
                pipe.load_lora_weights(path)
                pipe.fuse_lora()
                pipe.unload_lora_weights()
                if accel == "lightning":
                    pipe.scheduler = EulerDiscreteScheduler.from_config(pipe.scheduler.config, timestep_spacing="trailing")
                else:
                    pipe.scheduler = LCMScheduler.from_config(pipe.scheduler.config)
            style = os.environ.get("IMAGE_STYLE_LORA", "")
            if style:
                pipe.load_lora_weights(str(Path("/models/loras") / style), adapter_name="style")
                pipe.set_adapters("style", adapter_weights=self.settings["loras"][-1]["scale"])
            pipe.unet.to(memory_format=self._torch.channels_last)
            self.settings["vae_tiling"] = self.vram_cap_gb < 11
            if self.settings["vae_tiling"]:
                pipe.enable_vae_tiling()
            if self.settings["compile"]:
                os.environ.setdefault("TORCHINDUCTOR_CACHE_DIR", "/tmp/torchinductor")
                pipe.unet = self._torch.compile(pipe.unet)
            return pipe.to("cuda")
        except (OSError, ValueError, RuntimeError, KeyError, ImportError) as exc:
            raise _unavailable(f"không nạp được SDXL hoặc LoRA từ cache: {exc}") from None

    def _call(self, prompt: str, negative_prompt: str, generator: Any) -> Any:  # pragma: no cover
        width, height = self.size
        kwargs = {"prompt": prompt, "width": width, "height": height,
                  "num_inference_steps": self.settings["steps"], "guidance_scale": self.settings["guidance"],
                  "generator": generator}
        if self.settings["accel"] != "lightning":
            kwargs["negative_prompt"] = negative_prompt
        return self.pipe(**kwargs).images[0]


class FluxGenerator(_Base):
    """FLUX.1 [schnell]: transformer (23,8 GB BF16) và T5 nén NF4 + offload để vừa 12 GB."""

    name = "flux"
    model = f"{FLUX_REPO}@{FLUX_REVISION[:7]}"
    license = FLUX_LICENSE
    size = FLUX_SIZE

    def _load(self) -> Any:  # pragma: no cover - cần GPU
        try:
            from diffusers import FluxPipeline
            from diffusers.quantizers import PipelineQuantizationConfig
        except ImportError as exc:
            raise _unavailable(f"thiếu diffusers/quantizers: {exc}") from None
        quant = PipelineQuantizationConfig(
            quant_backend="bitsandbytes_4bit",
            quant_kwargs={
                "load_in_4bit": True,
                "bnb_4bit_quant_type": "nf4",
                "bnb_4bit_compute_dtype": self._torch.bfloat16,
            },
            components_to_quantize=["transformer", "text_encoder_2"],
        )
        try:
            pipe = FluxPipeline.from_pretrained(
                FLUX_REPO,
                revision=FLUX_REVISION,
                torch_dtype=self._torch.bfloat16,
                quantization_config=quant,
                local_files_only=True,
            )
        except (OSError, ValueError) as exc:
            raise _unavailable(f"không nạp được FLUX từ cache: {exc}") from None
        pipe.enable_model_cpu_offload()
        return pipe

    def _call(self, prompt: str, negative_prompt: str, generator: Any) -> Any:  # pragma: no cover
        # schnell không dùng guidance nên bỏ negative prompt; tiền tố phong cách vẫn nằm trong prompt.
        width, height = self.size
        return self.pipe(
            prompt=prompt,
            width=width,
            height=height,
            num_inference_steps=FLUX_STEPS,
            guidance_scale=0.0,
            max_sequence_length=256,
            generator=generator,
        ).images[0]


def _to_png(image: Any, width: int, height: int) -> bytes:
    """Cắt giữa theo tỉ lệ đích rồi phóng Lanczos lên ``width``×``height``; trả byte PNG."""
    from PIL import Image

    src_w, src_h = image.size
    target = width / height
    if src_w / src_h > target:
        new_w = round(src_h * target)
        left = (src_w - new_w) // 2
        image = image.crop((left, 0, left + new_w, src_h))
    else:
        new_h = round(src_w / target)
        top = (src_h - new_h) // 2
        image = image.crop((0, top, src_w, top + new_h))
    image = image.convert("RGB").resize((width, height), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


GENERATORS = {"sdxl": SdxlGenerator, "flux": FluxGenerator}
