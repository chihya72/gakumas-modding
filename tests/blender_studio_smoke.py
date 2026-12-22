"""Run in Blender background mode. Uses local author assets when present, never saves them."""
import sys
import tempfile
from pathlib import Path
import json
import numpy as np
import bpy

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
w = root.parent/"mod-workspace"
import gakumas_mi as addon
from gakumas_mi import studio as st, operators as op, core
addon.register()
ctx = bpy.context
sc = ctx.scene
def verify_motion(geo, names, by_new):
    # Identical joint inputs, separate bind frames. This tests the skinning transfer,
    # not Unity's integration step or the motion of colliders.
    old = {names.index(k):names.index(v) for k,v in by_new.items()}
    inverse = np.array([np.array(op._bind_pose_matrix(b)) for b in geo["m_BindPose"]])
    rest = np.linalg.inv(inverse)
    indices = np.array([s["boneIndex"] for s in geo["m_Skin"]])
    weights = np.array([s["weight"] for s in geo["m_Skin"]])
    region = (np.isin(indices, list(old)) & (weights>0)).any(axis=1)
    points = np.array(geo["m_Vertices"]).reshape(-1,3)[region]
    points = np.c_[points, np.ones(len(points))]
    indices, weights = indices[region], weights[region]
    diff = np.zeros((len(names),4,4))
    worst = 0.
    for frame in range(300):
        phase = frame * 2*np.pi / 60 + np.arange(len(old)) * 0.13
        angle = np.sin(phase) * .35 + np.sin(phase*2.2)*.14
        rot = np.repeat(np.eye(4)[None],len(old),axis=0)
        rot[:,0,0] = rot[:,2,2] = np.cos(angle)
        rot[:,0,2] = np.sin(angle)
        rot[:,2,0] = -np.sin(angle)
        new_idx, old_idx = list(old),list(old.values())
        diff[new_idx] = rest[new_idx] @ rot @ inverse[new_idx] - rest[old_idx] @ rot @ inverse[old_idx]
        delta = np.einsum("ni,nijk,nk->nj",weights,diff[indices],points)
        worst = max(worst,float(np.linalg.norm(delta[:,:3],axis=1).max()))
    print("300 frames, identical prescribed rotations, max mm",worst*1000)
    assert worst < 1e-5


def check_chains():
    asset = "mdl_chr_hmsz-cstm-0059_body"
    profile = w/"mods"/"work"/"hmsz-cstm-0059_body_dress-2219-TEST"/"profile"
    path = w/"libraries"/"all_body"/asset
    if not (path.is_file() and profile.is_dir() and op.vendored_unitypy()):
        print("SKIP local donor AB / profile / vendor unavailable")
        return
    sc.gmi_body_json_library_dir = str(w/"libraries"/"assetstudio-body-json")
    sc.gmi_bundle_template = str(w/"libraries"/"templates")
    sc.gmi_profile_dir = str(profile)
    sc.gmi_output_dir = tempfile.mkdtemp(prefix="gmi-native-")
    sc.gmi_donor = str(path)
    sc.gmi_vertex_color_mode = "SOURCE"
    sc.gmi_measure_motion = "--trace" in sys.argv
    st.import_chains(ctx)
    original = op._import_weighted_reference_component(ctx,"body")
    del original["gmi_weighted_reference"]
    sc.gmi_author_object = original
    mesh = core.load_json(Path(sc.gmi_source_mesh_json))
    for i,s in enumerate(mesh["m_SubMeshes"]):
        mat = bpy.data.materials.new(f"native {i}")
        if i == 1:
            mat.gmi_alpha_mode = "NATIVE_CO"
        original.data.materials.append(mat)
        first = int(s["firstByte"]) // 6
        for poly in original.data.polygons[first:first+s["indexCount"]//3]:
            poly.material_index = i
    samples = {}
    for part in ["RightBackSkirt1_S", "RightBackRibbon1_S"]:
        obj = sc.gmi_author_object
        row = next(x for x in sc.gmi_donors if part in x.name)
        sc.gmi_profile_choice = row.name
        profile = json.loads(row.payload)
        current = {b["source"]:b for col in profile["columns"] for b in col}
        samples.update(current)
        # Build a test-only identity binding to the author's existing groups.
        # No operator may assign weights or generate a replacement rig.
        part_id=len(st.profiles(obj))
        profile.update(preserved=True,category='skirt' if profile['layers'] else 'ribbon')
        sk, targets=st.target(sc,obj)
        nodes={v['name']:v for v in sk['nodes']}
        mount=profile['host']
        while mount not in targets:
            mount=sk['nodes'][nodes[mount]['parent']]['name']
        profile['mount']=mount
        for i,col in enumerate(profile['columns']):
            for j,b in enumerate(col):
                b['name']=f"GmsKeep{part_id+1}_{i:03}_{j}"
                if j<len(col)-1 or b['source'] in st.rig_of(obj).data.bones:
                    b['sourceName']=b['source']
        obj,_=st.duplicate(ctx,obj,"Identity")
        obj["gmi_native_profiles"]=json.dumps(st.profiles(obj)+[profile])
    obj = sc.gmi_author_object
    skel, indices = st.target(sc,obj)
    ref = {n["name"]:n for n in skel["nodes"]}
    _, resolved, data = op._prepare_bundle_export_data(ctx,obj,sc)
    report = data["source_rig_report"]["newBones"]
    max_error = 0.
    for b in report["newBones"]:
        mat = op._bind_pose_matrix
        error = abs(np.array(mat(b["bindPose"]))-np.array(mat(ref[b["donorBone"]]["bindPose"]))).max()
        max_error = max(max_error,error)
    assert max_error < 1e-5, max_error
    print("max bind delta",max_error)
    name = "hmsz-native-skirt-ribbon"
    import UnityPy
    from PIL import Image
    # Read the matching native maps from this local sample's BC7 stream.
    old_version = UnityPy.config.FALLBACK_UNITY_VERSION
    try:
        UnityPy.config.FALLBACK_UNITY_VERSION = "2022.3.57f1"
        source_ab = UnityPy.load(str(path))
    finally:
        UnityPy.config.FALLBACK_UNITY_VERSION = old_version
    tex = {o.read_typetree()["m_Name"]:o.read_typetree() for o in source_ab.objects if o.type.name=="Texture2D"}
    textures = []
    stage = Path(sc.gmi_output_dir)/name/"bundle-src"
    stage.mkdir(parents=True)
    for i, part in enumerate(("bdy","bdyco")):
        for prop,suffix,socket in (("_BaseMap","col_alp" if i else "col",0),("_DefMap","def",1),("_ShadeMap","sdw",4)):
            t = tex[f"t_chr_hmsz-cstm-0059_{part}_{suffix}"]
            assert t["m_TextureFormat"] == 25
            stream = t["m_StreamData"]
            reader = source_ab.file.files[Path(stream["path"]).name]
            reader.Position = stream["offset"]
            width, height = t["m_Width"], t["m_Height"]
            image = Image.frombytes("RGBA",(width,height),reader.read(width*height),"bcn",7)
            filename = f"body_slot{i}_t{socket}.png"
            image.transpose(Image.Transpose.FLIP_TOP_BOTTOM).save(stage/filename)
            textures.append(dict(property=prop,filename=filename,materialSlot=i))
    folder = core.write_bundle_source(sc.gmi_output_dir,name,asset,"body",
        "HMSZ 0059 · 新裙摆和飘带对照","Local",data,
        resolved["meshJson"],resolved["skeletonJson"],textures,material_slot_count=2)
    out = folder.parent/(name+".bundle")
    op._run_bundle_patch(sc,folder,out,asset_id=asset)
    op._publish_runtime_manifest(folder,out)
    from tools.patch_unity_bundle import _object_by_container
    from tools.verify_ab_package import verify_package
    checked = verify_package(folder.parent)
    assert not checked["errors"], checked["errors"]
    env = UnityPy.load(str(out))
    entries = _object_by_container(env)[2]
    read = lambda suffix: json.loads(next(o.read().text for k,o in entries if k.endswith(suffix)))
    d = read("_bones.json.txt")
    geo = read(".geojson.txt")
    new = {x["name"]:x["donorBone"] for x in report["newBones"] + report["extraSwingBones"]}
    assert len(new)==len(samples)
    all_bones = {b["name"]:b for b in d["bones"]+d["extraSwingBones"]}
    for key, source in new.items():
        swing=dict(all_bones[key]["swing"])
        trace=swing.pop("trace",None)
        if sc.gmi_measure_motion:
            assert trace and trace["donor"]==source
        else:
            assert trace is None
        assert swing == samples[source]["swing"]
    chain, = d["swingChains"]
    donor = st.profiles(obj)[0]
    assert chain["layers"]==donor["layers"]
    assert chain["nativeHost"]==donor["host"]
    assert [new[n] for n in chain["rootBones"]] == [col[0]["source"] for col in donor["columns"]]
    assert all(all_bones[n]["nativeAnchor"]["name"]==samples[new[n]]["anchor"] for n in chain["rootBones"])
    # Verify every expanded triangle corner after the real four-weight remap.
    names = [b["name"] for b in d["bones"]]
    by_new = {name:old for name,old in new.items() if name in names}
    used = set()
    corners = (data["vertexIndices"][i] for tri in sorted(
        data["faces"],key=lambda face:data["materials"][face[0]]) for i in tri)
    for vertex,index in zip(corners,geo["m_Indices"],strict=True):
        skin = geo["m_Skin"][index]
        expected = {original.vertex_groups[g.group].name:g.weight for g in original.data.vertices[vertex].groups if g.weight>0}
        actual = {}
        for index,weight in zip(skin["boneIndex"],skin["weight"]):
            if weight:
                n = names[index]
                used.add(n)
                actual[new.get(n,n)] = weight
        assert all(abs(actual.get(k,0)-v)<1e-5 for k,v in expected.items()), (vertex,actual,expected)
    assert used.issuperset(by_new) and not used.intersection(by_new.values())
    verify_motion(geo,names,by_new)
    print("round trip",len(by_new),"new weighted bones",len(new),"swing records",len(geo["m_Skin"]),"vertices")
    print("package",out)

def check_preview():
    mat = bpy.data.materials.new("Preview test")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    textures = [nodes.new("ShaderNodeTexImage") for _ in range(3)]
    for i, tex in enumerate(textures):
        tex.image = bpy.data.images.new("Preview" + str(i), 4, 4)
    with tempfile.TemporaryDirectory() as tmp:
        sc.gmi_hhl = str(Path(tmp)/"hhl.png")
        textures[0].image.filepath_raw = sc.gmi_hhl
        textures[0].image.file_format = "PNG"
        textures[0].image.save()
        st.preview_material(mat, textures, sc, "hair", None)
        sc.gmi_hhl = ""
    shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    high = shader.inputs["Base Color"].links[0].from_node
    assert high.blend_type == 'MIX' and high.inputs[0].links[0].from_socket == textures[1].outputs["Alpha"]
    mix = high.inputs[1].links[0].from_node
    ramp = mix.inputs[0].links[0].from_node
    assert ramp.operation == 'MULTIPLY_ADD' and ramp.use_clamp
    dark = mix.inputs[1].links[0].from_node
    assert dark.blend_type == 'MULTIPLY' and dark.inputs[0].links[0].from_socket == textures[2].outputs["Alpha"]
    print("GMI_PREVIEW_OK")

check_preview()
check_chains()
addon.unregister()
