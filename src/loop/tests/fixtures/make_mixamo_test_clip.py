"""Makes tests/fixtures/mixamo-style-test.fbx: our own tiny clip on a skeleton with Mixamo's bone names (no Mixamo
content), so the clip loader (ui/anims.js) can be tested on a real FBX file. Its motion is known: the head turns
30 degrees about the vertical and holds; the right forearm bends 60 degrees and holds.
Run with Blender:  blender --background --python tests/fixtures/make_mixamo_test_clip.py"""
import math
from pathlib import Path

import bpy

OUT = Path(__file__).with_name("mixamo-style-test.fbx")
bpy.ops.wm.read_factory_settings(use_empty=True)
arm = bpy.data.armatures.new("Armature")
obj = bpy.data.objects.new("Armature", arm)
bpy.context.scene.collection.objects.link(obj)
bpy.context.view_layer.objects.active = obj
bpy.ops.object.mode_set(mode="EDIT")

# name: (parent, head, tail), metres, Z up, a T-pose
BONES = {
    "Hips": (None, (0, 0, 1.0), (0, 0, 1.1)),
    "Spine": ("Hips", (0, 0, 1.1), (0, 0, 1.2)),
    "Spine1": ("Spine", (0, 0, 1.2), (0, 0, 1.3)),
    "Spine2": ("Spine1", (0, 0, 1.3), (0, 0, 1.42)),
    "Neck": ("Spine2", (0, 0, 1.42), (0, 0, 1.5)),
    "Head": ("Neck", (0, 0, 1.5), (0, 0, 1.7)),
    "LeftShoulder": ("Spine2", (0.04, 0, 1.38), (0.15, 0, 1.38)),
    "LeftArm": ("LeftShoulder", (0.15, 0, 1.38), (0.42, 0, 1.38)),
    "LeftForeArm": ("LeftArm", (0.42, 0, 1.38), (0.66, 0, 1.38)),
    "LeftHand": ("LeftForeArm", (0.66, 0, 1.38), (0.74, 0, 1.38)),
    "RightShoulder": ("Spine2", (-0.04, 0, 1.38), (-0.15, 0, 1.38)),
    "RightArm": ("RightShoulder", (-0.15, 0, 1.38), (-0.42, 0, 1.38)),
    "RightForeArm": ("RightArm", (-0.42, 0, 1.38), (-0.66, 0, 1.38)),
    "RightHand": ("RightForeArm", (-0.66, 0, 1.38), (-0.74, 0, 1.38)),
    "LeftUpLeg": ("Hips", (0.09, 0, 0.95), (0.09, 0, 0.52)),
    "LeftLeg": ("LeftUpLeg", (0.09, 0, 0.52), (0.09, 0, 0.1)),
    "LeftFoot": ("LeftLeg", (0.09, 0, 0.1), (0.09, -0.12, 0.03)),
    "RightUpLeg": ("Hips", (-0.09, 0, 0.95), (-0.09, 0, 0.52)),
    "RightLeg": ("RightUpLeg", (-0.09, 0, 0.52), (-0.09, 0, 0.1)),
    "RightFoot": ("RightLeg", (-0.09, 0, 0.1), (-0.09, -0.12, 0.03)),
}
for name, (parent, head, tail) in BONES.items():
    b = arm.edit_bones.new("mixamorig:" + name)
    b.head, b.tail = head, tail
    if parent:
        b.parent = arm.edit_bones["mixamorig:" + parent]
        b.use_connect = False
bpy.ops.object.mode_set(mode="POSE")

scene = bpy.context.scene
scene.render.fps = 30
scene.frame_start, scene.frame_end = 1, 30
for pb in obj.pose.bones:
    pb.rotation_mode = "XYZ"
head = obj.pose.bones["mixamorig:Head"]
fore = obj.pose.bones["mixamorig:RightForeArm"]
for frame, turn, bend in ((1, 0, 0), (10, 30, 60), (30, 30, 60)):
    head.rotation_euler = (0, math.radians(turn), 0)   # The head bone points up: its own Y is the vertical
    head.keyframe_insert("rotation_euler", frame=frame)
    fore.rotation_euler = (0, 0, math.radians(bend))
    fore.keyframe_insert("rotation_euler", frame=frame)
for pb in obj.pose.bones:   # Every bone keyed, as Mixamo's files are
    if pb not in (head, fore):
        pb.keyframe_insert("rotation_euler", frame=1)
        pb.keyframe_insert("rotation_euler", frame=30)
obj.pose.bones["mixamorig:Hips"].keyframe_insert("location", frame=1)
obj.pose.bones["mixamorig:Hips"].keyframe_insert("location", frame=30)
bpy.ops.object.mode_set(mode="OBJECT")

bpy.ops.export_scene.fbx(filepath=str(OUT), object_types={"ARMATURE"}, add_leaf_bones=False, bake_anim=True,
                         bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False, bake_anim_simplify_factor=0)
print("wrote", OUT, OUT.stat().st_size)
