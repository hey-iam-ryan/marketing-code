"""Kiểm benchmark hai GPU với Docker giả; không cần server hoặc model."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().with_name("server-image-bench-check.sh")


class ImageBenchTest(unittest.TestCase):
    def run_bench(self, scenario="ok", timeout="30"):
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
            stub.write_text(r'''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys, time
args = sys.argv[1:]
if args[:2] == ['image', 'inspect']:
    print('1000000000')
elif args[:2] == ['rm', '-f']:
    with open(os.environ['LOG'], 'a') as f:
        f.write('rm ' + args[-1] + '\n')
elif 'ps' in args:
    service = args[-1]
    if service == 'ops' or service == os.environ.get('RUNNING_SERVICE'):
        print('running-id')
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
    name = args[args.index('--name') + 1]
    worker = next(x.split('=', 1)[1] for x in args if x.startswith('IMAGE_WORKER_ID='))
    with open(os.environ['LOG'], 'a') as f:
        f.write(name + ' ' + worker + '\n')
    if os.environ.get('SCENARIO') == 'timeout':
        time.sleep(3)
        sys.exit(0)
    pkg = pathlib.Path(os.environ['PACKAGES_ROOT']) / 'check-7'
    assets = pkg / 'assets'
    assets.mkdir(exist_ok=True)
    for scene in ('s1', 's2', 's3'):
        (assets / ('ai-' + scene + '.png')).write_text(service + ':' + mode + ':' + scene)
    (pkg / 'images.json').write_text(json.dumps({'images': [{'seconds': 1}] * 3,
        'vram_cap_gb': 9 if service.endswith('gpu1') else 12, 'peak_vram_gb': 8, 'model': 'fake',
        'settings': {'accel': 'wrong' if os.environ.get('SCENARIO') == 'mode' else mode},
        'worker_id': 'wrong' if os.environ.get('SCENARIO') == 'worker' else worker}))
    (pkg / 'images.done').write_text('{"status": "done"}')
    future = time.time() + 3
    os.utime(pkg / 'images.done', (future, future))
''')
            stub.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                   "DEPLOY_DIR": str(deploy), "PACKAGES_ROOT": str(packages), "LOG": str(root / "log"),
                   "SCENARIO": scenario, "RUNNING_SERVICE": scenario}
            result = subprocess.run(["bash", str(SCRIPT), "check-7", timeout, "0"], env=env,
                                    text=True, capture_output=True)
            if scenario in ("image-factory", "image-factory-gpu1"):
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("dừng profile image/image-gpu1 trước khi bench", result.stdout)
                self.assertFalse((packages / "check-7").exists())
                return
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = (root / "log").read_text().splitlines()
            names = [line.split()[0] for line in lines if not line.startswith("rm ")]
            self.assertEqual(len(set(names)), 3)
            for line in lines:
                if not line.startswith("rm "):
                    name, worker = line.split()
                    self.assertTrue(name.startswith(worker + "-"))
            if scenario == "timeout":
                self.assertEqual(len([line for line in lines if line.startswith("rm ")]), 3)
                return
            if scenario in ("mode", "worker"):
                self.assertEqual(result.stdout.count("sai chế độ hoặc worker_id"), 3)
                self.assertFalse((deploy / "shared/bench/image/check-7").exists())
                return
            # Chỉ GPU0: không có lượt GPU1 (GPU1 dành cho việc khác).
            self.assertNotIn("image-factory-gpu1", result.stdout.split("Log container")[0])
            self.assertIn("image-factory | lightning", result.stdout)
            sample_dir = deploy / "shared/bench/image/check-7"
            self.assertEqual(len(list(sample_dir.glob("*.png"))), 9)
            self.assertEqual((sample_dir / "image-factory-lightning-s3.png").read_text(),
                             "image-factory:lightning:s3")
            self.assertFalse((packages / "check-7").exists())

    def test_three_gpu0_runs_copy_distinct_samples_and_clean_package(self):
        self.run_bench()

    def test_running_workers_block_before_package_creation(self):
        for service in ("image-factory", "image-factory-gpu1"):
            with self.subTest(service=service):
                self.run_bench(service)

    def test_rejects_mismatched_manifest(self):
        for scenario in ("mode", "worker"):
            with self.subTest(scenario=scenario):
                self.run_bench(scenario)

    def test_timeout_removes_each_named_container(self):
        self.run_bench("timeout", "1")


if __name__ == "__main__":
    unittest.main()
