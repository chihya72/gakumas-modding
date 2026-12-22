"""Optional local Blender test with a foreign MMD rig. No file is saved."""
from pathlib import Path
import sys
import bpy
import numpy as np

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
import gakumas_mi
from gakumas_mi import studio


def check():
    workspace = root.parent / "mod-workspace"
    model = workspace / "mods" / "work" / "秋栗" / "无标题.blend"
    if not model.is_file():
        print("SKIP local PMX scene unavailable")
        return
    gakumas_mi.register()
    bpy.ops.wm.open_mainfile(filepath=str(model), load_ui=False, use_scripts=False)
    ctx = bpy.context
    sc = ctx.scene
    sc.gmi_body_json_library_dir = str(workspace / "libraries" / "assetstudio-body-json")
    sc.gmi_profile_dir = ""
    sc.gmi_body_resource = "hski-cstm-0029"
    original = sc.gmi_author_object
    def weights(mesh):
        return [[(g.group,g.weight) for g in v.groups] for v in mesh.data.vertices]
    initial=weights(original)
    for mode in ("A", "T", "TARGET"):
        sc.gmi_pose_mode = mode
        sc.gmi_pose_fingers = mode == "TARGET"
        print(studio.apply_pose(ctx, sc.gmi_author_object))
        obj = sc.gmi_author_object
        arm = studio.rig_of(obj)
        rev, ref = studio.pose_map(sc, obj)
        for side in ("Left","Right"):
            keys = [side + k for k in ("Shoulder","Arm","ForeArm","Hand")]
            points = [arm.matrix_world @ arm.pose.bones[rev[k]].head for k in keys]
            if mode == "TARGET":
                for i in range(3):
                    a=(points[i+1]-points[i]).normalized()
                    b=(ref[keys[i+1]].translation-ref[keys[i]].translation).normalized()
                    assert a.dot(b)>.9999
            if mode == "T":
                assert np.ptp([p.z for p in points]) < 1e-5
            if mode == "A":
                assert points[3].z < points[1].z
    def evaluated():
        ctx.view_layer.update()
        return studio.positions(obj.evaluated_get(ctx.evaluated_depsgraph_get()).data.vertices)
    before = evaluated()
    studio.bake(ctx, obj)
    delta = abs(before-evaluated()).max()
    print("Baked pose max delta",delta)
    assert delta < 1e-5
    assert weights(obj)==initial==weights(original)
    studio.restore(ctx, obj)
    assert sc.gmi_author_object == original
    print("GMI_EXTERNAL_POSE_OK")


check()
