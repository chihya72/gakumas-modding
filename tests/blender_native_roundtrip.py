"""In-memory 0167 regression. Run in Blender background mode with local author assets."""
import sys
from pathlib import Path
import bpy
import numpy as np

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import gakumas_mi
from gakumas_mi import studio as st, operators as op, core, render_fit


def run():
    workspace=root.parent/'mod-workspace'
    scene=workspace/'mods/work/hmsz-cstm-0167_body_yuika-1819/authoring-r4.blend'
    if not scene.exists():
        print("SKIP local 0167 scene missing")
        return
    gakumas_mi.register()
    bpy.ops.wm.open_mainfile(filepath=str(scene),load_ui=False,use_scripts=False)
    ctx=bpy.context
    sc=ctx.scene
    obj=sc.gmi_author_object
    sc.gmi_donor=str(workspace/'libraries/all_body/mdl_chr_hmsz-cstm-0167_body')
    st.import_chains(ctx)
    sc.gmi_physics_source='REFERENCE'
    raw=obj['gmi_native_profiles']
    assert bpy.ops.gmi.edit_physics(damping=.3125)=={'FINISHED'}
    assert st.physics_record(sc)[2]['swing']['damping']==.3125
    assert obj['gmi_native_profiles']==raw
    sc.gmi_physics_source='BOUND'
    assert bpy.ops.gmi.edit_physics(damping=.4375)=={'FINISHED'}
    profiles=st.profiles(obj)
    assert profiles[0]['columns'][0][0]['swing']['damping']==.4375
    sc.gmi_measure_motion=False
    sk,ix=st.target(sc,obj)
    report=op._resolve_source_bone_remap(obj,ix,sc,sk)[1]['newBones']
    out={b['name']:b for b in report['newBones']+report['extraSwingBones']}
    for p in profiles:
        for col in p['columns']:
            for node in col:
                assert out[node['name']]['swing']==node['swing']
        if p['layers']:
            chain=next(c for c in report['swingChains'] if c['rootBones'][0]==p['columns'][0][0]['name'])
            assert chain['layers']==p['layers']
    print('PROFILE_EXACT',len(out))
    ref=next(o for o in sc.objects if o.get('gmi_weighted_reference'))
    sc.gmi_vertex_color_mode='NATIVE'
    sc.gmi_author_object=ref
    st.activate(ctx,ref)
    del ref['gmi_weighted_reference']
    mesh=core.load_json(Path(sc.gmi_source_mesh_json))
    for i,part in enumerate(mesh['m_SubMeshes']):
        if i>=len(ref.data.materials):
            mat=bpy.data.materials.new(f"native {i}")
            if i==1:
                mat.gmi_alpha_mode="NATIVE_CO"
            ref.data.materials.append(mat)
        first=int(part['firstByte'])//6
        for poly in ref.data.polygons[first:first+part['indexCount']//3]:
            poly.material_index=i
    _,resolved,data=op._prepare_bundle_export_data(ctx,ref,sc)
    assert not data['render_transfer']
    skeleton=core.load_json(Path(resolved["skeletonJson"]))
    geo,_=core._bundle_geojson(data,mesh,skeleton,len(mesh['m_SubMeshes']))
    corners=np.array(data['vertexIndices'])[geo['m_Indices']]
    render_fit.compact(geo)
    for key in ('m_Colors','m_Tangents'):
        a=np.asarray(geo[key]).reshape(-1,4)[geo['m_Indices']]
        b=np.asarray(mesh[key]).reshape(-1,4)[corners]
        if key=='m_Colors':
            assert np.array_equal(np.rint(a*255),np.rint(b*255))
        else:
            assert np.max(np.abs(a-b))<1e-6
        print('COMPACT',key,len(a),np.max(np.abs(a-b)))


run()
