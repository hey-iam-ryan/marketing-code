"""Kiểm benchmark hai GPU với Docker giả; không cần server hoặc model."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().with_name("server-image-bench-check.sh")


class ImageBenchTest(unittest.TestCase):
    def test_four_runs_copy_distinct_samples_and_clean_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deploy = root / "deploy"
            (deploy / "release" / "infra").mkdir(parents=True)
            (deploy / "current").symlink_to(deploy / "release")
            packages = root / "packages"
            packages.mkdir()
            bin_dir = root / "bin"
            bin_dir.mkdir()
            stub = bin_dir / "docker"
            stub.write_text('''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys, time
args = sys.argv[1:]
if args[:2] == ['image', 'inspect']:
    print('1000000000')
elif 'ps' in args:
    print('ops-id')
elif 'build' in args:
    pass
elif 'config' in args:
    print('marketing/image-factory:0.1.0')
elif 'exec' in args:
    idx = args.index('ops')
    sys.exit(subprocess.call(args[idx + 1:]))
elif 'run' in args and '--entrypoint' in args:
    print('1G')
elif 'run' in args:
    service = next(x for x in args if x in ('image-factory', 'image-factory-gpu1'))
    mode = next(x.split('=', 1)[1] for x in args if x.startswith('IMAGE_SDXL_ACCEL='))
    pkg = pathlib.Path(os.environ['PACKAGES_ROOT']) / 'check-7'
    assets = pkg / 'assets'
    assets.mkdir(exist_ok=True)
    for scene in ('s1', 's2', 's3'):
        (assets / ('ai-' + scene + '.png')).write_text(service + ':' + mode + ':' + scene)
    (pkg / 'images.json').write_text(json.dumps({'images': [{'seconds': 1}] * 3,
        'vram_cap_gb': 9 if service.endswith('gpu1') else 12, 'peak_vram_gb': 8, 'model': 'fake'}))
    (pkg / 'images.done').write_text('{"status": "done"}')
    future = time.time() + 3
    os.utime(pkg / 'images.done', (future, future))
''')
            stub.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                   "DEPLOY_DIR": str(deploy), "PACKAGES_ROOT": str(packages)}
            result = subprocess.run(["bash", str(SCRIPT), "check-7", "30", "0"], env=env,
                                    text=True, capture_output=True, check=True)
            self.assertIn("image-factory-gpu1 | lightning", result.stdout)
            self.assertIn("8 GB / 9 GB", result.stdout)
            sample_dir = deploy / "shared/bench/image/check-7"
            self.assertEqual(len(list(sample_dir.glob("*.png"))), 12)
            self.assertEqual((sample_dir / "image-factory-gpu1-lightning-s3.png").read_text(),
                             "image-factory-gpu1:lightning:s3")
            self.assertFalse((packages / "check-7").exists())


if __name__ == "__main__":
    unittest.main()
