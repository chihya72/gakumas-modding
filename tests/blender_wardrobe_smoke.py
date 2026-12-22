"""Optional local asset integration: two legacy rigs, exact weights, native limits and AB."""
import sys
import json
import tempfile
from pathlib import Path

import bpy

g=Path(__file__).resolve().parents[1]
w=g.parent/"mod-workspace"
sys.path.insert(0,str(g))
import gakumas_mi as addon
from gakumas_mi import studio as st,operators as op
from tools.verify_ab_package import verify_bundle,verify_package


def source_weights(obj,names):
    indices={group.index for group in obj.vertex_groups if group.name in names}
    return [(v.index,a.group,a.weight) for v in obj.data.vertices for a in v.groups
            if a.group in indices and a.weight>0]


def run(folder):
    base=w/"mods/work/hmsz-cstm-0059_body_dress-2219-TEST"
    path=w/"mods/work"/folder/"blend/authoring.blend"
    if not path.exists() or not (base/"profile").exists() or not (w/"libraries/all_body/mdl_chr_hmsz-cstm-0059_body").is_file():
        print("SKIP local garment",folder)
        return
    bpy.ops.wm.open_mainfile(filepath=str(path),load_ui=False,use_scripts=False)
    ctx=bpy.context
    sc=ctx.scene
    obj=max((o for o in sc.objects if o.type=="MESH" and op._armature_of(o)
             and not o.get("gmi_weighted_reference")),key=lambda o:len(o.data.vertices))
    sc.gmi_author_object=obj
    sc.gmi_profile_dir=str(base/"profile")
    sc.gmi_resource_root=str(w/"libraries")
    sc.gmi_component_id="body"
    sc.gmi_body_resource="hmsz-cstm-0059"
    sc.gmi_physics_override_file=sc.gmi_bone_remap_file=""
    sc.gmi_output_dir=tempfile.mkdtemp(prefix="gmi-keep-")
    sc.gmi_package_id="hmsz-icu-keep"
    sc.gmi_series_file=str(Path(sc.gmi_output_dir)/"series.json")
    print(st.locate(ctx,obj))
    print(st.import_chains(ctx))
    # The legacy fixture was saved before the coordinate convention changed.
    sk,targets=st.target(sc,obj)
    mapped,report=op._resolve_source_bone_remap(obj,targets,sc)
    if op._mirrored_side_error(obj,sk,mapped,report):
        from mathutils import Matrix
        mirror=Matrix.Diagonal((-1.,1.,1.,1.))
        obj,arm=st.duplicate(ctx,obj,"Fixture")
        for item in (arm,obj):
            item.data.transform(item.matrix_world.inverted() @ mirror @ item.matrix_world)
        obj.data.flip_normals()
        ctx.view_layer.update()
    src=sc.gmi_author_object
    print(st.adopt(ctx,src))
    work=sc.gmi_author_object
    members=st.source_members(work)
    expected=source_weights(obj,members)
    assert members and expected and expected==source_weights(work,members)
    if "chs-sucu" in folder:
        print("secondary source chains preserved",len(members))
        return
    print(st.save_series(ctx,work))
    st.restore(ctx,work)
    print(st.load_series(ctx,src))
    work=sc.gmi_author_object
    assert st.source_members(work)==members
    assert source_weights(work,members)==expected
    print(st.review(ctx,work))
    review=json.loads(work["gmi_weight_review"])
    assert not (review["unbound"] or review["truncated"] or review["missing"])
    for pose in ("UpLeg","Spine"):
        sc.gmi_test_pose=pose
        print(st.preview(ctx,work))
        assert bpy.data.texts.get("GMI · 导出预览")
        st.close_heat(ctx)
    reference=op._import_weighted_reference_component(ctx,"body")
    sc.gmi_author_object=work
    st.activate(ctx,work)
    sc.gmi_measure_motion=True
    assert bpy.ops.gmi.export_bundle_source(also_patch=True)=={"FINISHED"}
    root=Path(sc.gmi_output_dir)/sc.gmi_package_id
    v=verify_package(root)
    # The saved 0059 project predates author-owned twist weights. Confirm the
    # original fails specifically on that omission, then exercise a second,
    # in-memory author fixture. Do not change any garment group or source file.
    if not v["ok"]:
        assert len(v["errors"])==1 and "*_H 矫正骨一份权重都没拿到" in v["errors"][0],v["errors"]
        # Author-provided mapping of the source rig's existing twist groups.
        # The other two upper-arm groups must still drive the primary Arm.
        twist={side+"Arm3_rot_1":side+"Arm_Roll_H" for side in ("Left","Right")}
        for row in op._mapping_rows(sc):
            values=op._member_overrides(row)
            for name in op.row_bones(row):
                if name in twist:
                    values[name]={"target":twist[name]}
            row.member_overrides=json.dumps(values)
        assert op._form_bone_map(sc)["LeftArm3_rot_1"]=="LeftArm_Roll_H"
        assert op._form_bone_map(sc)["LeftArm1_rot_1"]=="LeftArm"
        assert source_weights(work,members)==expected
        assert bpy.ops.gmi.export_bundle_source(also_patch=True)=={"FINISHED"}
        v=verify_package(root)
    assert v["ok"],v["errors"]
    packed=verify_bundle(next(root.glob("*.bundle")))
    assert packed["ok"],packed
    s=json.loads(next((root/"bundle-src").glob("*bones.json.txt")).read_text())
    assert any(len(c["rootBones"])==10 and c["layers"][-1]["around"] for c in s["swingChains"])
    assert all("trace" in b["swing"] for b in s["bones"] if b["name"] in members.values())
    geo=json.loads(next((root/"bundle-src").glob("*.geojson.txt")).read_text())
    names=[b["name"] for b in s["bones"]]
    actual_members=set(members.values())
    worst=0.
    checked=0
    assigned, _, _, _ = op._transparent_segments(work,"body",op._resolve_target_scheme(
        op._prepare_bundle_export_data(ctx,work,sc)[1]),[poly.material_index for poly in work.data.polygons])
    corners = (work.data.loops[i] for poly in sorted(work.data.polygons,key=lambda p:assigned[p.index])
               for i in reversed(list(poly.loop_indices)))
    for loop,index in zip(corners,geo["m_Indices"],strict=True):
        skin=geo["m_Skin"][index]
        weights={work.vertex_groups[a.group].name:a.weight for a in work.data.vertices[loop.vertex_index].groups
                 if a.weight>0 and op._is_bone_group(work.vertex_groups[a.group].name)}
        by_name={members[k]:v/sum(weights.values()) for k,v in weights.items() if k in members}
        exported={names[i]:v for i,v in zip(skin["boneIndex"],skin["weight"]) if v and names[i] in actual_members}
        assert by_name.keys()==exported.keys(),(loop.vertex_index,by_name,exported)
        for k,v in by_name.items():
            worst=max(worst,abs(v-exported[k]))
            checked+=1
    assert worst<1e-5 and checked>0
    # Inspect a native cross-bone limit without fitting any mesh.
    sc.gmi_profile_choice=next(r.name for r in sc.gmi_donors if "OutsideCorsageString1_S" in r.name)
    ref=json.loads(sc.gmi_donors[sc.gmi_profile_choice].payload)
    assert len(ref["colliders"])>len({c["host"] for c in ref["colliders"]})
    assert ref["columns"][0][0]["swing"]["referenceLimit"]["bone"]=="CenterFrontPoncho1_S"
    before=source_weights(work,members)
    sc.gmi_physics_source='BOUND'
    assert bpy.ops.gmi.edit_physics(damping=.3125)=={'FINISHED'}
    assert st.profiles(work)[0]['columns'][0][0]['swing']['damping']==.3125
    assert source_weights(work,members)==before
    print("GMI_WARDROBE_OK")


addon.register()
if op.vendored_unitypy():
    for case in ("chs-sucu-00_body_ab-2026-08-21","hmsz-cstm-0059_body_dress-2219-TEST"):
        run(case)
else:
    print("SKIP local UnityPy not installed")
