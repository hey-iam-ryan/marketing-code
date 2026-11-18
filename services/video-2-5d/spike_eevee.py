"""Render a minimal GPU frame; pass EEVEE or CYCLES as the first argument."""
import sys
import time
import subprocess

try:
    import bpy
except ImportError:
    engine = sys.argv[1] if len(sys.argv) > 1 else "EEVEE"
    raise SystemExit(subprocess.run(
        ["blender", "-b", "--python-exit-code", "1", "--python", __file__, "--", engine],
        timeout=300, check=False,
    ).returncode)

engine = sys.argv[-1] if sys.argv[-1] in ("EEVEE", "CYCLES") else "EEVEE"
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE_NEXT" if engine == "EEVEE" else "CYCLES"
if engine == "CYCLES":
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "CUDA"
    prefs.get_devices()
    devices = [device for device in prefs.devices if device.type == "CUDA"]
    if not devices:
        raise RuntimeError("No CUDA device available")
    for device in prefs.devices:
        device.use = device in devices
    scene.cycles.device = "GPU"
    scene.cycles.samples = 8
else:
    scene.eevee.taa_render_samples = 8
scene.render.resolution_x = 720
scene.render.resolution_y = 1280
scene.render.resolution_percentage = 100
scene.render.filepath = "/tmp/video25d-spike.png"
start = time.monotonic()
bpy.ops.render.render(write_still=True)
print(f"SPIKE engine={engine} seconds={time.monotonic() - start:.2f}", flush=True)
