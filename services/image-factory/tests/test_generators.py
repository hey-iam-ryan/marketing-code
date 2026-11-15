"""Kiểm cấu hình SDXL không cần GPU hoặc tải model."""
import os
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
        with mock.patch.object(pathlib.Path, "is_file", return_value=True):
            settings = self.settings(IMAGE_STYLE_LORA="style.safetensors", IMAGE_STYLE_LORA_SCALE="1.2")
        self.assertEqual(settings["loras"][-1]["file"], "style.safetensors")
        self.assertEqual(settings["loras"][-1]["scale"], 1.2)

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
