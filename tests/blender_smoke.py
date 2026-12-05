"""Headless Blender smoke test: build and render a synthetic cube scene.

This test uses no private ARENA assets and performs no network operations.
Run with:
    ARENA_SMOKE_OUTPUT=/tmp/arena-smoke blender --background --factory-startup --python tests/blender_smoke.py
"""

from __future__ import annotations

import os
from pathlib import Path

import bpy
from mathutils import Vector


output_dir = Path(os.environ.get("ARENA_SMOKE_OUTPUT", "/tmp/arena-smoke"))
output_dir.mkdir(parents=True, exist_ok=True)
blend_path = output_dir / "arena_synthetic_smoke.blend"
render_path = output_dir / "arena_synthetic_smoke.png"

# Start from a deterministic empty scene.
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# Create a simple test object.
bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.object
cube.name = "ARENA_SMOKE_CUBE"

smoke_collection = bpy.data.collections.new(name="ARENA_SMOKE_COLLECTION")
scene.collection.children.link(smoke_collection)
for obj in (cube,):
    for existing_collection in list(obj.users_collection):
        existing_collection.objects.unlink(obj)
    smoke_collection.objects.link(obj)

material = bpy.data.materials.new(name="ARENA_SMOKE_MATERIAL")
material.diffuse_color = (0.12, 0.38, 0.72, 1.0)
cube.data.materials.append(material)

# Camera.
bpy.ops.object.camera_add(location=(4.5, -6.0, 4.0))
camera = bpy.context.object
camera.name = "ARENA_SMOKE_CAMERA"
direction = Vector((0.0, 0.0, 0.0)) - camera.location
camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
camera.data.lens = 50
scene.camera = camera

# Area light.
bpy.ops.object.light_add(type="AREA", location=(3.5, -4.0, 5.0))
light = bpy.context.object
light.name = "ARENA_SMOKE_LIGHT"
light.data.energy = 850
light.data.shape = "DISK"
light.data.size = 5.0
light_direction = Vector((0.0, 0.0, 0.0)) - light.location
light.rotation_euler = light_direction.to_track_quat("-Z", "Y").to_euler()
for obj in (camera, light):
    for existing_collection in list(obj.users_collection):
        existing_collection.objects.unlink(obj)
    smoke_collection.objects.link(obj)

# CPU render settings.
engine_ids = {
    item.identifier
    for item in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items
}
if "BLENDER_EEVEE_NEXT" in engine_ids:
    scene.render.engine = "BLENDER_EEVEE_NEXT"
elif "BLENDER_EEVEE" in engine_ids:
    scene.render.engine = "BLENDER_EEVEE"
else:
    scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = 320
scene.render.resolution_y = 180
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = str(render_path)
scene.render.film_transparent = False

scene.world = bpy.data.worlds.new(name="ARENA_SMOKE_WORLD")
scene.world.color = (0.08, 0.08, 0.08)
scene.render.image_settings.color_mode = "RGB"

bpy.ops.wm.save_as_mainfile(filepath=str(blend_path), compress=False)
bpy.ops.render.render(write_still=True)

if not blend_path.is_file() or blend_path.stat().st_size <= 0:
    raise RuntimeError("Blender did not create a valid .blend file.")
if not render_path.is_file() or render_path.stat().st_size <= 0:
    raise RuntimeError("Blender did not create a valid PNG render.")

print(f"ARENA_SMOKE_BLENDER_VERSION={bpy.app.version_string}")
print(f"ARENA_SMOKE_BLEND_BYTES={blend_path.stat().st_size}")
print(f"ARENA_SMOKE_RENDER_BYTES={render_path.stat().st_size}")
print("ARENA_SMOKE_RESULT=PASS")
