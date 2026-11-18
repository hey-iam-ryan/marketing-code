"""Build and render the scene in Blender. Input arrives only as JSON data."""
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
data = json.loads(Path(args[0]).read_text(encoding="utf-8"))
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "CUDA"
prefs.get_devices()
cuda = [d for d in prefs.devices if d.type == "CUDA"]
if not cuda:
    raise RuntimeError("No CUDA device")
for device in prefs.devices:
    device.use = device in cuda
scene.cycles.device = "GPU"
scene.cycles.samples = 8
scene.render.resolution_x, scene.render.resolution_y = 720, 1280
scene.render.resolution_percentage = 100
scene.render.fps = 30
scene.view_settings.view_transform = "Standard"
scene.frame_start = 1
scene.frame_end = max(1, math.ceil(data["duration"] * 30))
scene.frame_step = 2
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = data["frames"] + "/f_"
scene.render.use_freestyle = True
outlined = bpy.data.collections.new("Outlined set")
scene.collection.children.link(outlined)
line_set = scene.view_layers[0].freestyle_settings.linesets[0]
line_set.linestyle = bpy.data.linestyles.new("Outline")
line_set.select_by_collection = True
line_set.collection = outlined
scene.world = bpy.data.worlds.new("World")
scene.world.color = (0.09, 0.09, 0.09)


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    return mat


def box(name, location, scale, mat):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    ob = bpy.context.object
    ob.name = name
    ob.scale = scale
    ob.data.materials.append(mat)
    outlined.objects.link(ob)
    return ob


def image_material(name, filename):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(filename)
    emission = nodes.new("ShaderNodeEmission")
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    mix = nodes.new("ShaderNodeMixShader")
    out = nodes.new("ShaderNodeOutputMaterial")
    links = mat.node_tree.links
    links.new(tex.outputs["Color"], emission.inputs["Color"])
    links.new(tex.outputs["Alpha"], mix.inputs[0])
    links.new(transparent.outputs[0], mix.inputs[1])
    links.new(emission.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], out.inputs["Surface"])
    return mat


walls = [material("attic", (0.31, 0.21, 0.17)), material("studio", (0.12, 0.18, 0.29)),
         material("street", (0.055, 0.07, 0.16))]
for wall, path in zip(walls, data["textures"]):
    wall.use_nodes = True
    image = wall.node_tree.nodes.new("ShaderNodeTexImage")
    image.image = bpy.data.images.load(path)
    wall.node_tree.links.new(image.outputs["Color"], wall.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
floor = material("floor", (0.12, 0.11, 0.15))
trim = material("trim", (0.55, 0.35, 0.21))
window_light = material("window light", (0.95, 0.69, 0.28))
curtain = material("curtain", (0.31, 0.12, 0.24))
for index in range(3):
    x = index * 12
    box("backdrop", (x, 2, 2.5), (8, .2, 5), walls[index])
    box("floor", (x, 0, -.08), (8, 6, .16), floor)
    for side in (-1, 1):
        box("pillar", (x + side * 1.18, 1.7, 2.2), (.12, .25, 4.4), trim)
    if index == 0:
        for height in (1.2, 2.2, 3.2):
            box("shelf", (x - .98, 1.4, height), (.7, .6, .12), trim)
        roof = box("attic beam", (x, 1.8, 3.65), (2.7, .18, .14), trim)
        roof.rotation_euler.y = -.18
    elif index == 1:
        box("stage", (x, 1.3, .25), (5, 1.4, .35), trim)
        for dx in (-1.1, 1.1):
            box("curtain", (x + dx, 1.6, 2.3), (.3, .15, 4.5), curtain)
            box("studio light", (x + dx * .75, 1.4, 3.55), (.38, .3, .22), window_light)
    else:
        for dx in (-.96, .96):
            box("window", (x + dx, 1.8, 2.8), (.48, .1, 1.4), window_light)
        box("street lamp pole", (x + 1.0, .8, 1.7), (.09, .09, 3.4), trim)
        box("street lamp", (x + .9, .8, 3.45), (.38, .3, .18), window_light)

hosts = []
for index, path in enumerate(data["characters"]):
    bpy.ops.mesh.primitive_plane_add(size=2, location=(0, 0, 1.45), rotation=(math.pi / 2, 0, 0))
    ob = bpy.context.object
    ob.name = f"host-{index}"
    ob.scale = (.85, 1.28, 1)
    ob.data.materials.append(image_material(ob.name, path))
    hosts.append(ob)

bpy.ops.object.light_add(type="AREA", location=(0, -3, 5))
light = bpy.context.object
light.data.energy = 700
light.data.shape = "DISK"
light.data.size = 5
camera_positions = ((0, -7.4, 2.0), (-.55, -6.9, 2.2), (.55, -6.9, 1.9))
for index, shot in enumerate(data["shots"]):
    x = shot["set"] * 12
    start = max(1, round(shot["start"] * 30) + 1)
    end = max(start + 1, round(shot["end"] * 30))
    entering = index == 0 or data["shots"][index - 1]["scene_id"] != shot["scene_id"]
    leaving = index + 1 == len(data["shots"]) or data["shots"][index + 1]["scene_id"] != shot["scene_id"]
    transition = min(6, max(1, (end - start) // 3))
    for expression, host in enumerate(hosts):
        host.hide_render = expression != shot["expression"]
        host.keyframe_insert("hide_render", frame=start)
        host.location = (x - (2.3 if entering else .18), 0, 1.45)
        host.keyframe_insert("location", frame=start)
        host.location = (x, 0, 1.49)
        host.keyframe_insert("location", frame=min(end, start + transition))
        host.keyframe_insert("location", frame=max(start, end - transition))
        host.location.x = x + (2.3 if leaving else .12)
        host.keyframe_insert("location", frame=end)
    light.location.x = x
    light.keyframe_insert("location", frame=start)
    light.data.energy = 700
    light.data.keyframe_insert("energy", frame=start)
    light.data.energy = 780
    light.data.keyframe_insert("energy", frame=(start + end) // 2)
    light.data.energy = 700
    light.data.keyframe_insert("energy", frame=end)
    pos = camera_positions[shot["camera"]]
    bpy.ops.object.camera_add(location=(x + pos[0], pos[1], pos[2]))
    camera = bpy.context.object
    camera.rotation_euler = (Vector((x, 0, 1.7)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 4.7
    camera.keyframe_insert("location", frame=start)
    camera.location.y += .18
    camera.keyframe_insert("location", frame=end)
    marker = scene.timeline_markers.new(f"shot-{index}", frame=start)
    marker.camera = camera
    if index == 0:
        scene.camera = camera
for host in hosts:
    if host.animation_data:
        for curve in host.animation_data.action.fcurves:
            if curve.data_path == "hide_render":
                for point in curve.keyframe_points:
                    point.interpolation = "CONSTANT"
bpy.ops.render.render(animation=True)
