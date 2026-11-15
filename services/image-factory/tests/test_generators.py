"""Kiểm cấu hình SDXL không cần GPU hoặc tải model."""
import os
import hashlib
import io
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from generators import InvalidGeneratorConfig, SdxlGenerator


class SettingsTest(unittest.TestCase):
    def settings(self, **env):
        with mock.patch.dict(os.environ, env, clear=True):
            return SdxlGenerator.read_settings()

    def test_modes_and_memory(self):
        for mode, steps, guidance in (("none", 28, 6), ("lightning", 8, 0), ("lcm", 8, 1.5)):
            with self.subTest(mode=mode):
                settings = self.settings(IMAGE_SDXL_ACCEL=mode, IMAGE_FACTORY_VRAM_GB="9")
                self.assertEqual((settings["steps"], settings["guidance"]), (steps, guidance))
                self.assertTrue(settings["vae_tiling"])
                self.assertEqual(len(settings["loras"]), int(mode != "none"))
        self.assertEqual(self.settings()["accel"], "lightning")

    def test_invalid_configuration(self):
        for env in ({"IMAGE_SDXL_ACCEL": "bogus"}, {"IMAGE_STYLE_LORA": "../x.safetensors"},
                    {"IMAGE_STYLE_LORA": "missing.safetensors"}, {"IMAGE_STYLE_LORA": "x/y.safetensors"},
                    {"IMAGE_STYLE_LORA_SCALE": "0"}, {"IMAGE_STYLE_LORA_SCALE": "2.1"},
                    {"IMAGE_STYLE_LORA_SCALE": "nan"}):
            with self.subTest(env=env), self.assertRaises(InvalidGeneratorConfig):
                self.settings(**env)

    def test_style_metadata(self):
        with mock.patch.object(pathlib.Path, "is_file", return_value=True), \
                mock.patch.object(pathlib.Path, "open", return_value=io.BytesIO(b"style weights")):
            settings = self.settings(IMAGE_STYLE_LORA="style.safetensors", IMAGE_STYLE_LORA_SCALE="1.2")
        metadata = settings["loras"][-1]
        self.assertEqual(metadata["name"], "style.safetensors")
        self.assertEqual(metadata["sha256"], hashlib.sha256(b"style weights").hexdigest())
        self.assertEqual(metadata["license"], "unknown (do người vận hành cung cấp)")
        self.assertEqual(metadata["scale"], 1.2)

    def test_load_errors_are_model_unavailable(self):
        import types
        from generators import GeneratorUnavailable
        for component in ("vae", "lora"):
            for error in (RuntimeError("bad"), KeyError("bad"), ImportError("bad")):
                with self.subTest(component=component, error=type(error).__name__):
                    vae = mock.Mock()
                    pipe = mock.Mock()
                    if component == "vae":
                        vae.from_pretrained.side_effect = error
                    else:
                        pipe.from_pretrained.return_value.load_lora_weights.side_effect = error
                    diffusers = types.ModuleType("diffusers")
                    diffusers.AutoencoderKL = vae
                    diffusers.StableDiffusionXLPipeline = pipe
                    diffusers.EulerDiscreteScheduler = mock.Mock()
                    diffusers.LCMScheduler = mock.Mock()
                    hub = types.ModuleType("huggingface_hub")
                    hub.hf_hub_download = mock.Mock(return_value="path")
                    instance = object.__new__(SdxlGenerator)
                    instance.settings = self.settings()
                    instance._torch = mock.Mock()
                    with mock.patch.dict(sys.modules, {"diffusers": diffusers, "huggingface_hub": hub}):
                        with self.assertRaises(GeneratorUnavailable) as caught:
                            instance._load()
                    self.assertIn("không nạp được", str(caught.exception))

    def test_lightning_omits_negative_prompt(self):
        instance = object.__new__(SdxlGenerator)
        instance.settings = self.settings()
        instance.pipe = mock.Mock()
        instance.pipe.return_value.images = [object()]
        instance._call("prompt", "negative", object())
        self.assertNotIn("negative_prompt", instance.pipe.call_args.kwargs)
        instance.settings = self.settings(IMAGE_SDXL_ACCEL="lcm")
        instance._call("prompt", "negative", object())
        self.assertEqual(instance.pipe.call_args.kwargs["negative_prompt"], "negative")
