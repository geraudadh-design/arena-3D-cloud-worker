"""Create a tiny Zstandard-compressed Blender 5.0 project for inspector CI."""
from __future__ import annotations

import os
from pathlib import Path

import bpy
from mathutils import Vector

output_dir = Path(os.environ.get("ARENA_COMPRESSED_FIXTURE_OUTPUT", "/tmp/arena-compressed-fixture"))
output_dir.mkdir(parents=True, exist_ok=True)
blend_path = output_dir / "arena_synthetic_compressed.blend"

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
cube = bpy.context.object
cube.name = "ARENA_SMOKE_CUBE"
material = bpy.data.materials.new(name="ARENA_SMOKE_MATERIAL")
cube.data.materials.append(material)

bpy.ops.object.camera_add(location=(4.5, -6.0, 4.0))
camera = bpy.context.object
camera.name = "ARENA_SMOKE_CAMERA"
camera.rotation_euler = (Vector((0.0, 0.0, 0.0)) - camera.location).to_track_quat("-Z", "Y").to_euler()
scene.camera = camera

bpy.ops.object.light_add(type="AREA", location=(3.5, -4.0, 5.0))
light = bpy.context.object
light.name = "ARENA_SMOKE_LIGHT"

# Include a real armature so the same fixture can exercise the RIG domain.
bpy.ops.object.armature_add(location=(0.0, 0.0, 0.0))
rig = bpy.context.object
rig.name = "ARENA_SMOKE_RIG"
rig.data.name = "ARENA_SMOKE_ARMATURE"
bpy.ops.object.mode_set(mode="EDIT")
root_bone = rig.data.edit_bones[0]
root_bone.name = "ARENA_SMOKE_ROOT"
root_bone.head = (0.0, 0.0, 0.0)
root_bone.tail = (0.0, 0.0, 1.0)
bpy.ops.object.mode_set(mode="OBJECT")

# A named collection is required by the TEMPLATE structural profile.
template_collection = bpy.data.collections.new("ARENA_SMOKE_TEMPLATE")
scene.collection.children.link(template_collection)
for obj in (cube, camera, light, rig):
    for existing_collection in list(obj.users_collection):
        existing_collection.objects.unlink(obj)
    template_collection.objects.link(obj)

bpy.ops.wm.save_as_mainfile(filepath=str(blend_path), compress=True)
if not blend_path.is_file() or blend_path.stat().st_size <= 0:
    raise RuntimeError("Compressed Blender fixture was not created.")

with blend_path.open("rb") as stream:
    signature = stream.read(4)
if signature != b"\x28\xb5\x2f\xfd":
    raise RuntimeError("Fixture is not Zstandard-compressed as expected.")

print(f"ARENA_COMPRESSED_FIXTURE_BYTES={blend_path.stat().st_size}")
print(f"ARENA_COMPRESSED_FIXTURE_MAGIC={signature.hex()}")
print("ARENA_COMPRESSED_FIXTURE_RESULT=PASS")
