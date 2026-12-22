"""Run in background Blender with -- <libraries> <scratch> [addon parent]."""
import sys
from pathlib import Path
import bpy
import json

args = sys.argv[sys.argv.index("--")+1:]
sys.path.insert(0,args[2] if len(args)>2 else str(Path(__file__).resolve().parents[1]))
import gakumas_mi
gakumas_mi.register()
from gakumas_mi import base_builder as bb

sc = bpy.context.scene
sc.gmi_resource_root = args[0]
sc.gmi_body_resource = "mdl_chr_hmsz-cstm-0181_body"
sc.gmi_base_code = "0011"
sc.gmi_output_dir = args[1]
author = sc.gmi_author_object or bpy.context.active_object
print("test",bb.target(sc),author,sc.gmi_profile_dir)
def run(action):
    assert bpy.ops.gmi.native_base(action=action) == {"FINISHED"}
run("scan")
for side in ("Left","Right"):
    sc.gmi_choice = side+"Furisode1_S"
    run("add")
run("build")
bones = bb.extension(sc,"body")
ref = bpy.context.active_object
assert len(bones)==8 and all(b["name"] in ref.vertex_groups and b["name"] in ref.parent.data.bones for b in bones)
folder = Path(args[1])
folder.mkdir(exist_ok=True,parents=True)
if bpy.data.filepath:
    sc.gmi_author_object = author
    bpy.context.view_layer.objects.active = author
    for v in range(8):
        for group in list(author.data.vertices[v].groups):
            author.vertex_groups[group.group].remove([v])
        author.vertex_groups.new(name=bones[v]["name"]).add([v],1.0,'REPLACE')
    assert bpy.ops.gmi.export_bundle_source(also_patch=True)=={"FINISHED"}
    folder = folder / sc.gmi_package_id
    geo = json.loads(next((folder/"bundle-src").glob("*.geojson.txt")).read_text("utf8"))
    weighted = {i for v in geo["m_Skin"] for i,w in zip(v["boneIndex"],v["weight"]) if w > 0}
    assert set(range(160,168)) <= weighted
    import importlib.util
    script = bb.op._resolve_patch_script().with_name("verify_ab_package.py")
    spec = importlib.util.spec_from_file_location("verify",script)
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    result = verifier.verify_bundle(folder/(sc.gmi_package_id+".bundle"),json.loads((folder/"mod.json").read_text("utf8")))
    assert not result["errors"], result["errors"]
else:
    (folder/"mod.json").write_text(json.dumps(dict(id="test",replacements=[dict(source=bb.target(sc)[0],part="body")])))
    bb.publish(sc,folder,folder/"test.bundle")
assert json.loads((folder/"mod.json").read_text("utf8"))["replacements"][0]["nativeBase"]
g = bb.engine()
body = g.Body(next(folder.glob("*.native.bundle")))
assert len(g.bone_ids(body))==168
run("clear")
assert not bb.extension(sc,"body")
gakumas_mi.unregister()
print("RC3 PASS")
