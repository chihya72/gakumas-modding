"""Blender authoring operations. Source meshes and armatures are never baked in place."""
import json
import re
from . import wardrobe, library
from math import radians, pi
from pathlib import Path

import bpy
import numpy as np
from bpy.props import (StringProperty, IntProperty, FloatProperty, BoolProperty,
                       EnumProperty, PointerProperty, FloatVectorProperty)
from mathutils import Vector, Matrix, Quaternion

from . import core, operators as op, native_swing

C = op.C_UNITY
CI = C.inverted()


def author(ctx):
    obj = op._author_mesh(ctx)
    if not obj or obj.type != "MESH":
        raise ValueError("先指定作者网格")
    if ctx.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    return obj


def rig_of(obj):
    rig = next((m.object for m in obj.modifiers if m.type == 'ARMATURE' and m.object), None)
    if not rig:
        raise ValueError("作者模型需要骨架修改器")
    return rig


def activate(ctx, obj):
    if ctx.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for other in ctx.selected_objects:
        other.select_set(False)
    obj.hide_set(False)
    obj.select_set(True)
    ctx.view_layer.objects.active = obj


def duplicate(ctx, obj, label):
    rig = rig_of(obj)
    work, arm = obj.copy(), rig.copy()
    work.data, arm.data = obj.data.copy(), rig.data.copy()
    for item in (arm, work):
        ctx.collection.objects.link(item)
        item.name = label + " " + item.name
        item.hide_set(False)
    if obj.parent == rig:
        work.parent = arm
    for m in work.modifiers:
        if m.type == "ARMATURE" and m.object == rig:
            m.object = arm
    work["gmi_previous_mesh"] = obj
    work["gmi_previous_hidden"] = obj.hide_get()
    work["gmi_previous_rig_hidden"] = rig.hide_get()
    obj.hide_set(True)
    rig.hide_set(True)
    ctx.scene.gmi_author_object = work
    activate(ctx, work)
    ctx.view_layer.update()
    return work, arm


def restore(ctx, obj):
    source = obj.get("gmi_previous_mesh")
    if not source:
        raise ValueError("这个对象没有上一步副本")
    obj.hide_set(True)
    rig_of(obj).hide_set(True)
    ctx.scene.gmi_author_object = source
    activate(ctx, source)
    rig_of(source).hide_set(bool(obj.get("gmi_previous_rig_hidden", False)))
    return "已恢复原件，操作副本保留在大纲中"


def target(scene, obj):
    component = op._object_component_id(obj, scene)
    resolved = op._resolve_body_json_library(scene, component)
    path = Path(resolved["skeletonJson"])
    skeleton = core.load_json(path)
    return skeleton, core.skeleton_bone_map(skeleton)


def discover(sc, component=None, asset=None):
    """Locate an exact resource alongside an already chosen library."""
    from . import wardrobe
    component = component or ("hair" if asset and asset.endswith("_hair") else getattr(sc,"gmi_component_id","body"))
    suffix = "_body" if component == "body" else "_hair"
    if not asset:
        from . import library
        asset = library.profile_asset(sc)
        if asset and not asset.endswith(suffix):
            return "", {}
    if not asset:
        return "", {}
    asset = "mdl_chr_" + asset.removeprefix("mdl_chr_").removesuffix(suffix) + suffix
    roots = [bpy.path.abspath(getattr(sc,k)) for k in (
        "gmi_resource_root","gmi_body_json_library_dir","gmi_bundle_template",
        "gmi_donor","gmi_source_mesh_json") if getattr(sc,k,"")]
    return asset, wardrobe.local_resources(roots, asset)


def locate(ctx, obj=None):
    sc = ctx.scene
    asset, found = discover(sc, op._object_component_id(obj,sc))
    if not asset:
        raise ValueError("先指定目标资源或配置档")
    if 'template' in found:
        sc.gmi_bundle_template = str(found['template'].parent)
    if 'reference' in found:
        sc.gmi_body_json_library_dir = str(found['reference'].parent.parent)
    if 'donor' in found:
        sc.gmi_donor = str(found['donor'])
    missing = [n for k,n in [('reference','网格 JSON'),('template','模板'),('donor','可选物理 AB')]
               if k not in found]
    return asset + (' 缺少 ' + '、'.join(missing) if missing else ' 已定位网格、模板和物理参考')


def _material_settings(obj):
    return {s.material.name:dict(segment=s.material.gmi_prop_segment,
                                 alpha=s.material.gmi_alpha_mode,
                                 co=s.material.gmi_transparent_co_atlas)
            for s in obj.material_slots if s.material}


def _series_path(sc):
    if not sc.gmi_series_file.strip():
        raise ValueError("请选择系列配置 JSON 文件")
    return Path(bpy.path.abspath(sc.gmi_series_file))


def save_series(ctx, obj):
    sc = ctx.scene
    parents = op._source_bone_parents(obj)
    config = op.form_recipe(sc)
    config["parents"] = parents
    config["component"] = op._object_component_id(obj, sc)
    config["materials"] = _material_settings(obj)
    config["garments"] = [
        dict(paths=[[s.get("sourceName",s["name"]) for s in col[:-1]] for col in p["columns"]],
             donor=p["asset"], root=p["columns"][0][0]["source"], mount=p["mount"],
             host=p["host"], category=p.get("category","ribbon"),
             open=not any(x.get('around') for x in p["layers"]))
        for p in profiles(obj) if p.get("preserved")]
    # Recipes carry semantic decisions only, never another mesh's coordinates or weights.
    for p in profiles(obj):
        for col in p["columns"]:
            for b in col[:-1]:
                for key in ("bones","physics","swingCategories","swingAnchors"):
                    config[key].pop(b["name"],None)
    core._write_json(_series_path(sc), config)
    return f"系列配置已保存，{len(config['garments'])} 个部件、{len(config['materials'])} 个材质"


def load_series(ctx, obj):
    sc = ctx.scene
    data = core.load_json(_series_path(sc))
    if data.get("component") != op._object_component_id(obj,sc):
        raise ValueError("系列配置的部位与当前网格不一致")
    parents = op._source_bone_parents(obj)
    sk, targets = target(sc, obj)
    current = set(parents)
    compatible = {n for n in current if n in data["parents"] and parents[n]==data["parents"][n]}
    skipped = []
    proposals = []
    if data.get("garments") and not sc.gmi_donors:
        if not sc.gmi_donor:
            locate(ctx,obj)
        if Path(bpy.path.abspath(sc.gmi_donor)).is_file():
            import_chains(ctx)
    donors = [json.loads(r.payload) for r in sc.gmi_donors]
    for entry in data.get("garments",[]):
        p = next((p for p in donors if p['asset']==entry['donor'] and
                  any(c[0]['source']==entry['root'] for c in p['columns'])),None)
        if not p or entry["mount"] not in targets or entry["host"] not in op._target_rest_world(sk):
            skipped.append(entry["root"])
            continue
        for names in entry["paths"]:
            if (not set(names).issubset(compatible) or
                any(parents[k]!=j for j,k in zip(names,names[1:])) or
                any(parents[n]==names[-1] and n not in data["parents"] for n in parents)):
                skipped.append(names[0])
                continue
            proposals.append((names,entry["category"],p,entry["mount"],entry["host"],entry["open"]))
    if proposals:
        obj = adopt_paths(ctx,obj,proposals)
    else:
        obj,_ = duplicate(ctx,obj,"系列")
    # Per-object slots, not the shared source materials.
    for slot in obj.material_slots:
        mat = slot.material
        if mat and mat.name in data.get("materials",{}):
            desc = data["materials"][mat.name]
            slot.link='OBJECT'
            slot.material=mat.copy()
            slot.material.gmi_alpha_mode=desc["alpha"]
            slot.material.gmi_prop_segment=desc["segment"]
            slot.material.gmi_transparent_co_atlas=desc["co"]
    sc.gmi_bone_map.clear()
    bpy.ops.gmi.build_bone_map(only_unmapped=True)
    hit,ignored = op.apply_recipe(sc,data,compatible,targets)
    return f"复用 {hit} 根映射、{len(proposals)} 条源链，待复核 {len(skipped)+ignored} " + "、".join(skipped[:3])


def find_log(explicit, roots):
    if explicit:
        path = Path(explicit)
        return path if path.is_file() else None
    for root in roots:
        if not root:
            continue
        d = Path(root)
        game_log = d / 'gakumas-mod' / 'swing-compare.log'
        if game_log.is_file():
            return game_log
        for parent in (d, *list(d.parents)[:3]):
            path = parent / 'swing-compare.log'
            if path.is_file() and (parent == d or parent.name.lower() == 'gakumas-mod'):
                return path


def motion_path(sc):
    paths = [bpy.path.abspath(getattr(sc,k)) for k in
             ('gmi_output_dir','gmi_resource_root','gmi_profile_dir') if getattr(sc,k,'')]
    if bpy.data.filepath:
        paths.append(str(Path(bpy.data.filepath).parent))
    return find_log(bpy.path.abspath(sc.gmi_motion_log) if sc.gmi_motion_log else "",paths)


def motion_report(sc):
    path=motion_path(sc)
    if not path:
        raise ValueError("未找到 swing-compare.log，可放在工程或输出目录，或指定一次路径")
    with path.open(encoding="utf-8",errors="replace") as f:
        rows=wardrobe.motion_summary(f)
    latest=rows[-1]["capture"]
    group=[r for r in rows if r["capture"]==latest]
    worst=max(group,key=lambda r:r["angleError"][1])
    tip=max((r["positionErrorMm"][1] for r in group if r["role"]=="tip"),default=None)
    text=bpy.data.texts.get("GMI · 摇物对照") or bpy.data.texts.new("GMI · 摇物对照")
    text.clear()
    text.write("同帧对照，各误差按中位数、P95、最大值排列。位移和摆幅相对于首帧。\n")
    text.write(json.dumps(rows,ensure_ascii=False,indent=2))
    return (f"配对 {len(group)}/{worst['paired'][1]} · {worst['frames']} 帧 · "
            f"{worst['node']} 摆幅差 P95 {worst['angleError'][1]:.2f}°"
            + (f" · 尾端位移差 P95 {tip:.1f} mm" if tip is not None else ""))


def transition_risks(obj,reference=None):
    nodes={}
    for p in profiles(obj):
        for col in p["columns"]:
            names=[b.get("sourceName",b["name"]) for b in col[:-1]]
            for i,name in enumerate(names):
                nodes[name]=(names[0],i)
    active=set(dict(op._weighted_group_mass(obj)))
    multi={}
    for name,(root,i) in nodes.items():
        if name in active:
            multi.setdefault(root,[]).append(name)
    ratios=core.chain_blend_ratio(op._vertex_influences(obj),nodes)
    vanilla=None
    if reference:
        vanilla=core.chain_blend_ratio(op._vertex_influences(reference),
                                       op._vanilla_chain_node_map(op._armature_of(reference)))
    return {row["chain"]:multi[row["chain"]] for row in core.chain_blend_findings(ratios,vanilla)
            if len(multi.get(row["chain"],[]))>1}


def preview(ctx,obj):
    sc=ctx.scene
    component=op._object_component_id(obj,sc)
    notices=[]
    try:
        resolved=op._resolve_body_json_library(sc,component)
        n=op._resolve_target_scheme(resolved)
        _,_,_,used=op._transparent_segments(obj,component,n,[p.material_index for p in obj.data.polygons])
        alpha={i:"NATIVE_CO" if i==1 and component=="body" else None for i in used}
        for item in op._bundle_texture_sources(obj,sc,component,alpha):
            if not Path(bpy.path.abspath(item["source"])).is_file():
                notices.append(f"缺图 {item['filename']} · {item['source']}")
    except (ValueError,OSError,KeyError) as exc:
        notices.append(str(exc))
    issues=set()
    weights=review(ctx,obj,issues)
    strain=heat(ctx,obj,issues)
    risks=transition_risks(obj)
    lines=[weights,strain,"多节链过渡偏薄 " + ("、".join(risks) or "未发现"),*notices,"骨架、绑定或物理有改动时，请重进换装场景后比较。"]
    detail=bpy.data.texts.get("GMI · 导出预览") or bpy.data.texts.new("GMI · 导出预览")
    detail.clear()
    detail.write("\n".join(lines))
    return f"权重异常 {len(issues)} 点，材质问题 {len(notices)} 项 · {strain} · 见文本 GMI · 导出预览"


def review(ctx,obj,issues=None):
    sc=ctx.scene
    sk,targets=target(sc,obj)
    mapping,report=op._resolve_source_bone_remap(obj,targets,sc,sk)
    names={g.index:g.name for g in obj.vertex_groups if op._is_bone_group(g.name)}
    extra={b["name"] for b in report["newBones"]["newBones"]}
    stats=wardrobe.review_weights(obj.data.vertices,names,mapping,targets,extra)
    # Keep all native static colliders, including multiple shapes on one bone.
    # The solver owns their transforms. Only match masks here, never clone onto the body.
    asset,paths=discover(sc,op._object_component_id(obj,sc))
    matches={}
    if paths.get("donor") and profiles(obj):
        op.vendored_unitypy()
        reference=native_swing.read_profiles(paths["donor"])
        colliders=reference[0].get("colliders",[]) if reference else []
        donor_masks={b["source"]:b["swing"].get("collisionMask",0)
                     for p in reference for column in p["columns"] for b in column}
        inherited=[]
        for b in report["newBones"]["newBones"]+report["newBones"].get("extraSwingBones",[]):
            swing=b.get("swing",{})
            mask=swing.get("collisionMask",0)
            if mask:
                matches[b["name"]]=[i for i,c in enumerate(colliders) if mask & c["collisionMask"]]
                if not matches[b["name"]] and mask==donor_masks.get(b.get("donorBone")):
                    inherited.append(b["name"])
        result=bpy.data.texts.get("GMI · 碰撞配对") or bpy.data.texts.new("GMI · 碰撞配对")
        result.clear()
        result.write(json.dumps(dict(asset=asset,colliders=colliders,maskMatches=matches,alsoUnmatchedOnOriginal=inherited),ensure_ascii=False,indent=2))
    issue=set(stats['missing']+stats['unbound']+stats['truncated'])
    obj["gmi_weight_review"]=json.dumps({k:(len(v) if isinstance(v,list) else v) for k,v in stats.items()})
    if issues is not None:
        issues.update(issue)
    elif issue:
        activate(ctx,obj)
        for elements in (obj.data.polygons,obj.data.edges):
            for element in elements:
                element.select=False
        for v in obj.data.vertices:
            v.select=v.index in issue
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type='VERT')
    return (f"未绑 {len(stats['unbound'])}，缺映射 {len(stats['missing'])}，合并 {len(stats['merged'])}，"
            f"截断 {len(stats['truncated'])}，最大损失 {stats['maxLoss']:.2%}，新增骨 {len(extra)}"
            + (f"，静态掩码无匹配 {sum(not m for m in matches.values())}（原版相同 {len(inherited)}）" if matches else "")
            )


def _source_points(rig, path):
    bones = rig.data.bones
    mat = C @ rig.matrix_world
    return np.asarray([list(mat @ bones[k].head_local) for k in path] +
                      [list(mat @ bones[path[-1]].tail_local)])


def source_members(obj):
    return {b['sourceName']:b['name'] for p in profiles(obj) if p.get("preserved")
            for col in p['columns'] for b in col[:-1]}


def _candidate_paths(ctx, obj, selected):
    sc = ctx.scene
    sk, targets = target(sc,obj)
    rig = rig_of(obj)
    rest = op._target_rest_world(sk)
    parents = op._source_bone_parents(obj)
    weights = dict(op._weighted_group_mass(obj))
    remap,base = op._resolve_source_bone_remap(obj,targets,sc)
    uncategorized=set(base["accessoryBones"])-set(remap)
    inferred=core.geometric_swing_categories(uncategorized,parents,op._source_bone_positions(obj),remap)
    # Accept an unnamed ring only when multiple weighted strands surround the pelvis.
    arcs={}
    for strand in wardrobe.strand_paths(parents,uncategorized):
        if len(strand)<2 or not any(n in weights for n in strand) or inferred.get(strand[0])!="skirt":
            continue
        if any(wardrobe.family(k) for k in strand):
            continue
        coords=_source_points(rig,strand)
        if coords[0,1]-coords[-1,1]>.03:
            arcs.setdefault((parents[strand[0]],len(strand)),[]).append((strand,coords[0]))
    structural=set()
    for rows in arcs.values():
        angles=sorted(np.arctan2(v[2],v[0]) for _,v in rows)
        if len(rows)>=4 and np.max(np.diff(np.r_[angles,angles[0]+2*np.pi]))<np.pi:
            structural.update(n for strand,_ in rows for n in strand)
    chosen = {obj.vertex_groups[g.group].name for v in obj.data.vertices if selected and v.select
              for g in v.groups if g.weight>0}
    donors = [json.loads(row.payload) for row in sc.gmi_donors]
    if not donors:
        raise ValueError("先读取物理参考，或在资源库中选择目标服装")
    row = sc.gmi_donors.get(sc.gmi_profile_choice)
    specified = json.loads(row.payload) if selected and row else None
    keep = source_members(obj)
    protected = set(keep) | native_names(obj)
    decisions = {n:d for item in op._mapping_rows(sc)
                 for n,d in op._row_member_decisions(item).items()}
    # A source chain needs to be recognisable as a garment, or explicitly
    # selected by its author. Never reinterpret body, IK or driver helpers as cloth.
    pool=set()
    for n in parents:
        if n in protected or n.endswith(("_H","_A","_O","_I","_E")):
            continue
        mapped=remap.get(n)
        if n in targets and not wardrobe.family(n):
            continue
        if wardrobe.family(n) or n in structural or (selected and n in chosen and not mapped):
            pool.add(n)
    if selected:
        # Extend a click on a single segment to the whole unambiguous source strand.
        for strand in wardrobe.strand_paths(parents,uncategorized-protected):
            if chosen.intersection(strand) and not any(k.endswith(("_A","_H","_O","_I")) for k in strand):
                pool.update(strand)
    # Include unweighted intermediates, but never bridge across a branching junction.
    for n in list(pool):
        parent=parents[n]
        while parent and parent not in pool and parent not in targets and parent not in protected:
            if (parent in weights or len(rig.data.bones[parent].children)!=1
                    or not parents.get(parent)):
                break
            if parents[parent] in pool:
                pool.add(parent)
            parent=parents[parent]
    proposals=[]
    skipped=[]
    for path in wardrobe.strand_paths(parents,pool):
        if not any(k in weights for k in path) or (selected and not chosen.intersection(path)):
            continue
        if (any(decisions.get(k,{}).get('target') or
                decisions.get(k,{}).get('strategy','auto') not in ('auto','integrate') for k in path)
                or parents[path[0]] in pool or len(rig.data.bones[path[-1]].children)>1):
            skipped.append(path[0])
            continue
        # Keep the original terminal joint even when only one column weights it.
        if len(path)<2:
            skipped.append(path[0])
            continue
        family=wardrobe.family(path[0]) or ("skirt" if path[0] in structural else "ribbon")
        override=next((decisions[k]['category'] for k in path if k in decisions
                       and decisions[k]['category']!='auto'),None)
        family=override or family
        pos=_source_points(rig,path)
        candidates=[(p,c) for p in ([specified] if specified else donors)
                    for c in p["columns"] if len(c)>=3 and
                    (specified or wardrobe.family(c[0]['source'])==family or
                     (family=='ribbon' and 'BackCloth' in c[0]['source'] and not p['layers']))]
        if not candidates:
            skipped.append(path[0])
            continue
        ancestor=parents[path[0]]
        while ancestor and remap.get(ancestor,ancestor) not in targets:
            ancestor=parents.get(ancestor)
        mount=remap.get(ancestor,ancestor)
        if not mount:
            skipped.append(path[0])
            continue
        profile,_=wardrobe.choose_column(path,pos,candidates)
        host=sc.gmi_chain_host.strip() or (profile['host'] if profile['layers'] else mount)
        if host not in rest:
            host=mount
        proposals.append((path,family,profile,mount,host,sc.gmi_open_panel))
    return proposals,skipped


def adopt_paths(ctx,obj,proposals):
    rig=rig_of(obj)
    prior=profiles(obj)
    existing=set(source_members(obj))
    groups={}
    for path,category,donor,mount,host,opened in proposals:
        if existing.intersection(path):
            raise ValueError("该源链已保留，请在原件上应用系列设置")
        existing.update(path)
        points=_source_points(rig,path)
        hint=next((b for b in rig.data.bones[path[-1]].children
                   if re.search(r'(end|tip|先)$',b.name,re.I)),None)
        if hint:
            points[-1]=C @ rig.matrix_world @ hint.head_local
        if min(np.linalg.norm(np.diff(points,axis=0),axis=1))<1e-6:
            raise ValueError(f"{path[0]} 有重合关节，请先修复骨长")
        pair=wardrobe.choose_column(path,points,[(donor,c) for c in donor['columns'] if len(c)>=3])
        col=pair[1]
        key=(category,mount,host,donor['asset'],donor['columns'][0][0]['source'],len(path),opened)
        group=groups.setdefault(key,[])
        group.append((path,col,points,hint.name if hint else None,donor))
    batches=[]
    for key,group in groups.items():
        if len(group)<6 or not group[0][-1]['layers']:
            batches.append((key,group))
            continue
        # Rings sharing a pelvis can be distinct layers. Resolve connected
        # columns from the original weights, preserving every source influence.
        owners={obj.vertex_groups[n].index:i for i,item in enumerate(group)
                for n in item[0] if n in obj.vertex_groups}
        links=set()
        for v in obj.data.vertices:
            cols=sorted({owners[g.group] for g in v.groups if g.weight>1e-5 and g.group in owners})
            links.update(zip(cols,cols[1:]))
        islands=wardrobe.sections(range(len(group)),links)
        if len(islands)>1 and min(map(len,islands))>=3:
            batches.extend((key,[group[i] for i in island]) for island in islands)
        else:
            batches.append((key,group))
    for (category,mount,host,asset,_,size,opened),group in batches:
        layers=group[0][-1]['layers']
        if layers and len(group)>1:
            # Keep the donor winding. Cut an open panel at the largest angular gap.
            def angle(v):
                return np.arctan2(v[2],v[0])
            ref=[angle(c[0]['position']) for c in group[0][-1]['columns']]
            sign=-1 if np.sin(np.diff(ref)).sum()<0 else 1
            group.sort(key=lambda x:sign*angle(x[2][0]))
            theta=[sign*angle(v[2][0]) for v in group]
            gap=np.diff(np.r_[theta,theta[0]+2*np.pi])
            cut=int(gap.argmax())+1
            group=group[cut:]+group[:cut]
            # A partial arc must never be closed across a slit.
            opened=opened or len(group)<3 or gap.max()>np.pi
            layers=[dict(layers[round(j*(len(layers)-1)/size)],
                         around=bool(layers[round(j*(len(layers)-1)/size)]['around'] and not opened))
                    for j in range(size+1)]
        else:
            layers=[]
        columns=[]
        ring=None
        if layers and not opened:
            ring=wardrobe.ring_correspondence([v[2][0] for v in group],group[0][-1]["columns"])
        for i,(path,col,pts,tip,donor) in enumerate(group):
            if ring:
                col=ring[i]
            tag=f"GmsKeep{len(prior)+1}_{i:03}_"
            samples=wardrobe.adapt_column(path,col,tag+"end")
            for j,s in enumerate(samples[:-1]):
                s['sourceName']=path[j]
                s['name']=tag+str(j)
            if tip:
                samples[-1]['sourceName']=tip
            # Don't force a shoulder or skirt anchor on a differently mounted part.
            if host!=donor['host'] or (not layers and col[0].get('anchor')!=mount):
                samples[0].pop('anchor',None)
            columns.append(samples)
        prior.append(dict(asset=asset,category=category,preserved=True,mount=mount,host=host,donorHost=donor['host'],
                          columns=columns,layers=layers))
    work,_=duplicate(ctx,obj,"保留源链")
    work["gmi_native_profiles"]=json.dumps(prior)
    return work


def adopt(ctx,obj,selected=False):
    if not ctx.scene.gmi_donors:
        if not ctx.scene.gmi_donor:
            locate(ctx,obj)
        import_chains(ctx)
    proposals,skipped=_candidate_paths(ctx,obj,selected)
    if not proposals:
        raise ValueError("未找到可复用的独立链，请检查物理参考、选区和手工策略 " + "、".join(skipped[:4]))
    work=adopt_paths(ctx,obj,proposals)
    bpy.ops.gmi.build_bone_map(only_unmapped=True)
    return f"保留 {len(proposals)} 条源链、{len(source_members(work))} 个关节，权重不改。待核对 {len(skipped)} " + "、".join(skipped[:3])


def chain_tip(rig,col):
    frame=C @ rig.matrix_world
    if col[-1].get('sourceName'):
        return frame @ rig.data.bones[col[-1]['sourceName']].head_local
    # Weighted imports omit unweighted End nodes. Blender gives a leaf an
    # arbitrary display length, unrelated to the original physics segment.
    if all(b.get('sourceName')==b['source'] and
           (frame @ rig.data.bones[b['sourceName']].head_local-Vector(b['position'])).length<1.e-5
           for b in col[:-1]):
        return Vector(col[-1]['position'])
    return frame @ rig.data.bones[col[-2].get('sourceName',col[-2]['name'])].tail_local


def preserve_frame(rig, col, j):
    """Keep the source pivot and length. Rotate the donor limit axes onto its tangent."""
    frame=C @ rig.matrix_world
    bone=rig.data.bones[col[j].get('sourceName',col[j]['name'])]
    start=frame @ bone.head_local
    end=(frame @ rig.data.bones[col[j+1].get('sourceName',col[j+1]['name'])].head_local
         if j+2<len(col) else chain_tip(rig,col))
    rotation=Quaternion(col[j]['rotation'])
    align=(rotation @ Vector((-1,0,0))).rotation_difference(end-start)
    result=(align @ rotation).to_matrix().to_4x4()
    result.translation=start
    return result


def profiles(obj):
    return json.loads(obj.get("gmi_native_profiles", "[]"))


def native_names(obj):
    return {b["name"] for p in profiles(obj) for col in p["columns"] for b in col[:-1]}


def import_chains(ctx):
    op.vendored_unitypy()
    sc = ctx.scene
    if not sc.gmi_donor:
        _, found = discover(sc, sc.gmi_component_id)
        if "donor" in found:
            sc.gmi_donor = str(found["donor"])
    path = Path(bpy.path.abspath(sc.gmi_donor))
    if not path.is_file():
        raise ValueError("请选择原版资产包文件，例如 all_body 中的服装")
    ps = native_swing.read_profiles(path)
    if not ps:
        raise ValueError("没有可读取的完整原生链")
    sc.gmi_donors.clear()
    for i, p in enumerate(ps):
        row = sc.gmi_donors.add()
        cols = p["columns"]
        kind = "链" if p["layers"] else "逐骨"
        row.name = f'{i+1} · {cols[0][0]["source"]} · {kind} {len(cols)}×{len(cols[0])}'
        row.payload = json.dumps(p)
    sc.gmi_profile_choice = next((x.name for x in sc.gmi_donors if "skirt" in x.name.lower()),
                                 sc.gmi_donors[0].name)
    return f"已读取 {len(ps)} 套原生部件参数"


def apply_profiles(obj, report, skeleton, measure=False, scene=None):
    if not obj.get("gmi_native_profiles"):
        return
    rig = rig_of(obj)
    entries = {b["name"]: b for b in report["newBones"]}
    names = native_names(obj)
    active=profiles(obj)
    for p in active:
        if p.get("preserved"):
            for col in p["columns"]:
                for j,sample in enumerate(col[:-1]):
                    item=dict(name=sample['name'],sourceName=sample['sourceName'],
                              swingCategory=p["category"],swingRole="mid" if j else "root")
                    report['newBones'].append(item)
                    entries[item['name']]=item
    if names - entries.keys() or any(entries[n].get("driver") for n in names):
        raise ValueError("原生新链的骨已被改名或另作映射，请保留整条链的自建物理策略")
    report["swingChains"] = [dict(c, rootBones=[n for n in c["rootBones"] if n not in names])
                             for c in report["swingChains"] if any(n not in names for n in c["rootBones"])]
    report["extraSwingBones"] = [b for b in report["extraSwingBones"] if b["parentName"] not in names]
    rest = op._target_rest_world(skeleton)
    for p in active:
        if p["mount"] not in rest or p["host"] not in rest:
            raise ValueError("切换目标后缺少原生链宿主或挂点，请重新选择部件")
        roots = []
        refs={}
        for column in p["columns"]:
            for node in column:
                refs.setdefault(node["source"],[]).append(node["name"])
        for col in p["columns"]:
            parent = p["mount"]
            world = rest[parent]
            roots.append(col[0]["name"])
            for j, sample in enumerate(col):
                name = sample["name"]
                if j < len(col)-1:
                    bone = rig.data.bones[sample.get("sourceName",name)]
                    frame = rig.matrix_world @ bone.matrix_local @ Matrix.Rotation(pi/2, 4, 'Z')
                    # Bone lengths and pose can be edited. Discard object scale from rotation.
                    current = C @ Matrix.LocRotScale(frame.translation, frame.to_quaternion(), None) @ CI
                    if p.get("preserved") or p.get('fitted'):
                        current = preserve_frame(rig,col,j)
                    item = entries[name]
                    item["bindPose"] = op._matrix_json(current.inverted() @ C @ obj.matrix_world @ CI)
                else:
                    rel = Quaternion(col[-2]["rotation"]).inverted() @ Quaternion(sample["rotation"])
                    current = world @ rel.to_matrix().to_4x4()
                    current.translation = chain_tip(rig,col)
                    item = dict(name=name, swingRole="tip", swingCategory=entries[parent]["swingCategory"])
                    report["extraSwingBones"].append(item)
                ref=sample["swing"].get("referenceLimit")
                if sample.get("referenced") and not ref:
                    raise ValueError(f"{name} 缺少限位目标，请重新读取原版部件")
                if ref:
                    original=ref["bone"]
                    candidates=refs.get(original,[])
                    if len(candidates)==1 and candidates[0]!=name:
                        ref["bone"]=candidates[0]
                    elif original not in rest and not any(
                            c[0]['name']==original and original!=name
                            for q in active if q['category']=='skirt' for c in q['columns']):
                        raise ValueError(f"{name} 找不到跨骨限位目标 {original}，请更换同部位参考")
                local = world.inverted() @ current
                anchor = sample.get("anchor")
                if not j and anchor in rest and anchor != parent:
                    relative = rest[anchor].inverted() @ current
                    item["nativeAnchor"] = dict(name=anchor, position=list(relative.translation),
                        rotation=op._quaternion_xyzw(relative.to_quaternion()), scale=list(relative.to_scale()))
                item.update(parentName=parent, localPosition=list(local.translation),
                            localRotation=op._quaternion_xyzw(local.to_quaternion()),
                            localScale=[1., 1., 1.], swing=sample["swing"], donorBone=sample["source"])
                if measure:
                    item["swing"]["trace"]=dict(donor=sample["source"],depth=j+1,
                        role="tip" if j==len(col)-1 else "mid" if j else "root",
                        donorDepth=sample.get("donorDepth",j+1))
                world, parent = current, name
        if p["layers"]:
            # The mesh table can only refer to weighted parents. The actual
            # component may live on Pelvis or another unweighted transform.
            report["swingChains"].append(dict(host=p["mount"], nativeHost=p["host"],
                category=entries[roots[0]]["swingCategory"],
                rootBones=roots, chainLength=len(p["layers"]), layers=p["layers"], donor=p["asset"]))

def pose_map(sc, obj):
    rig = rig_of(obj)
    skeleton = None
    if sc.gmi_pose_mode == 'TARGET' or sc.gmi_pose_fingers:
        skeleton, targets = target(sc, obj)
    else:
        targets = {side + n: i for side in ('Left','Right')
                   for i, n in enumerate(('Shoulder','Arm','ForeArm','Hand'))}
    mapping = op._resolve_source_bone_remap(obj, targets, sc)[0]
    # Twist helpers frequently merge into the same semantic. Prefer the proximal joint.
    reverse = {}
    for b in sorted(rig.data.bones, key=lambda b:len(b.parent_recursive)):
        if mapping.get(b.name):
            reverse.setdefault(mapping[b.name], b.name)
    for side, prefix in (("Left", "左"), ("Right", "右")):
        for part, jp in zip(("Shoulder","Arm","ForeArm","Hand"), ("肩","腕","ひじ","手首")):
            key = side + part
            if key in rig.data.bones:
                reverse[key] = key
            if prefix + jp in rig.data.bones:
                reverse[key] = prefix + jp
            if jp+"."+side[0] in rig.data.bones:
                reverse[key] = jp+"."+side[0]
    manual = op._form_bone_map(sc)
    for k,v in manual.items():
        if k in rig.data.bones and list(manual.values()).count(v) == 1:
            reverse[v] = k
    return reverse, op.reference_rest_world_by_name(skeleton) if skeleton else {}


def apply_pose(ctx, obj):
    sc = ctx.scene
    reverse, ref = pose_map(sc, obj)
    chains = []
    for side, sign in (("Left", 1), ("Right", -1)):
        keys = [side + k for k in ("Shoulder","Arm","ForeArm","Hand")]
        missing = [k for k in keys if k not in reverse or (sc.gmi_pose_mode == 'TARGET' and k not in ref)]
        if missing:
            raise ValueError("缺少骨映射 " + ", ".join(missing))
        chains.append((keys, sign))
    if not obj.get("gmi_pose_preview"):
        obj, rig = duplicate(ctx, obj, "姿势预览")
        obj["gmi_pose_preview"] = True
        rig.animation_data_clear()
        for b in rig.pose.bones:
            for constraint in b.constraints:
                constraint.mute = True
    else:
        rig = rig_of(obj)
    for b in rig.pose.bones:
        b.matrix_basis = Matrix.Identity(4)
    ctx.view_layer.update()
    world = rig.matrix_world
    inv = world.inverted()
    bones = rig.pose.bones
    def point(key):
        return world @ bones[reverse[key]].head
    def rotate(key, pivot, q, amount):
        pb = bones[reverse[key]]
        rot = Quaternion().slerp(q, amount).to_matrix().to_4x4()
        transform = Matrix.Translation(pivot) @ rot @ Matrix.Translation(-pivot)
        pb.matrix = inv @ transform @ world @ pb.matrix
        ctx.view_layer.update()
    errors = []
    for keys, sign in chains:
        for i, (start, end) in enumerate(zip(keys, keys[1:])):
            a = point(start)
            v = point(end) - a
            if v.length < 1e-7:
                raise ValueError(f"{start} 与 {end} 重合")
            if sc.gmi_pose_mode == 'TARGET':
                goal = ref[end].translation - ref[start].translation
            else:
                pitch = radians(sc.gmi_a_angle * (0.45 if i == 0 else 1)) if sc.gmi_pose_mode == 'A' else 0.
                goal = Matrix.Rotation(pitch*sign, 3, 'Y') @ Vector((sign,0,0))
            if goal.length < 1e-7:
                raise ValueError("目标骨方向无效 " + start)
            rotate(start, a, v.rotation_difference(goal),
                   sc.gmi_pose_amount * (sc.gmi_shoulder if not i else 1.))
        wrist = keys[-1]
        axis = point(wrist) - point(keys[-2])
        rotate(wrist, point(wrist), Quaternion(axis, sign*radians(sc.gmi_roll)), sc.gmi_pose_amount)
        if ref:
            errors.append(f"{wrist} {(point(wrist)-ref[wrist].translation).length*1000:.1f} mm")
        if sc.gmi_pose_fingers:
            # Align anatomical rays, not bone-local Euler channels. Keep author bone lengths.
            side = keys[0][:-len("Shoulder")]
            fingers = {b for b in reverse if b.startswith(side) and b in ref and b != wrist
                       and any(k in b.lower() for k in ("thumb","index","middle","ring","little","pinky"))}
            # Determine palm roll from the index/little knuckle line projected
            # perpendicular to the forearm. Do not infer axial roll from a tail.
            palm = [wrist + x for x in ("Index1", "Little1")]
            if palm[-1] not in fingers:
                palm[-1] = wrist + "Pinky1"
            if all(k in fingers for k in palm):
                n = axis.normalized()
                p = point(palm[0])-point(palm[1])
                q = ref[palm[0]].translation-ref[palm[1]].translation
                p -= n*p.dot(n)
                q -= n*q.dot(n)
                if min(p.length,q.length)>1e-6:
                    from math import atan2
                    angle = atan2(n.dot(p.cross(q)),p.dot(q))
                    rotate(wrist,point(wrist),Quaternion(n,angle),sc.gmi_pose_amount)
            for k in sorted(fingers, key=lambda n:len(bones[reverse[n]].parent_recursive)):
                pb = bones[reverse[k]]
                nxt = next((j for j in fingers if bones[reverse[j]].parent == pb), None)
                if nxt:
                    goal = ref[nxt].translation - ref[k].translation
                    v = point(nxt) - point(k)
                else:
                    # Terminal phalanges can have arbitrary display tails. Use the parent segment.
                    continue
                if v.length > 1e-6 and goal.length > 1e-6:
                    rotate(k, point(k), v.rotation_difference(goal), sc.gmi_pose_amount)
    return "姿势预览 " + "  ".join(errors)


def positions(data):
    a = np.empty(len(data)*3, dtype=np.float32)
    data.foreach_get("co", a)
    return a.reshape(-1,3).astype(float)


def lbs(obj, matrices):
    n = len(obj.data.vertices)
    result = np.zeros((n,3,4))
    sums = np.zeros(n)
    lookup = {g.index: np.array(matrices[g.name])[:3] for g in obj.vertex_groups if g.name in matrices}
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group in lookup and g.weight > 0:
                result[v.index] += lookup[g.group] * g.weight
                sums[v.index] += g.weight
    result[sums==0] = np.eye(4)[:3]
    result /= np.where(sums>0,sums,1)[:,None,None]
    return result


def posed_matrices(obj):
    rig = rig_of(obj)
    a = obj.matrix_world.inverted() @ rig.matrix_world
    return lbs(obj, {b.name: a @ b.matrix @ b.bone.matrix_local.inverted() @ a.inverted()
                     for b in rig.pose.bones if b.bone.use_deform})


def transform(mats, pts):
    return np.einsum("nij,nj->ni", mats[:,:,:3], pts) + mats[:,:,3]


def bake(ctx, obj):
    if not obj.get("gmi_pose_preview"):
        raise ValueError("先生成姿势预览")
    rig = rig_of(obj)
    mats = posed_matrices(obj)
    mesh = obj.data
    for key in mesh.shape_keys.key_blocks if mesh.shape_keys else ():
        out = transform(mats, positions(key.data))
        key.data.foreach_set("co", out.astype(np.float32).ravel())
    out = transform(mats, positions(mesh.vertices))
    mesh.vertices.foreach_set("co", out.astype(np.float32).ravel())
    for name in ("GMI_TANGENT", "GMI_TANGENT_W", "GMI_NORMAL"):
        if mesh.attributes.get(name):
            mesh.attributes.remove(mesh.attributes[name])
    if mesh.has_custom_normals:
        mesh.normals_split_custom_set([(0,0,0)]*len(mesh.loops))
    mesh.update()
    activate(ctx, rig)
    bpy.ops.object.mode_set(mode='POSE')
    try:
        bpy.ops.pose.armature_apply(selected=False)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    activate(ctx, obj)
    del obj["gmi_pose_preview"]
    return "静止姿势已应用到副本，导出时重建绑定矩阵和切线"


def heat(ctx, obj, issues=None):
    sc = ctx.scene
    pts = positions(obj.data.vertices)
    if sc.gmi_test_pose == "SOURCE":
        deformed = transform(posed_matrices(obj), pts)
    else:
        skeleton, indices = target(sc, obj)
        remap, report = op._resolve_source_bone_remap(obj, indices, sc, skeleton)
        op._extend_bundle_skeleton(skeleton, indices, {}, report.get('newBones', {}))
        nodes = skeleton["nodes"]
        bind = op.reference_rest_world(nodes)
        active = {side+sc.gmi_test_pose for side in ('Left','Right')}
        if sc.gmi_test_pose=="UpLeg":
            active={"LeftUpLeg"}
        elif sc.gmi_test_pose=="Spine":
            active={"Spine"}
        deform = {}
        xform = obj.matrix_world
        for i, node in enumerate(nodes):
            j = i
            while j >= 0 and nodes[j]["name"] not in active:
                j = int(nodes[j].get("parent", -1))
            if j >= 0:
                pivot = bind[j].translation
                sign = 1 if nodes[j]["name"].startswith("Left") else -1
                rot = Matrix.Rotation(radians(sc.gmi_test_angle)*sign,4,
                    {"Hand":"X", "ForeArm":"Z", "Arm":"Y","UpLeg":"X","Spine":"Z"}[sc.gmi_test_pose])
                mat = Matrix.Translation(pivot) @ rot @ Matrix.Translation(-pivot)
                deform[node["name"]] = xform.inverted() @ mat @ xform
        if not deform:
            raise ValueError("未找到目标关节")
        # Match export: merge remapped groups before retaining four influences.
        names = {v:k for k,v in indices.items()}
        groups = {g.index:indices.get(remap.get(g.name, g.name)) for g in obj.vertex_groups}
        skin, rows = [], []
        for v in obj.data.vertices:
            inf = [(groups[g.group],g.weight) for g in v.groups
                   if groups[g.group] is not None and g.weight>0]
            if inf:
                rows.append(v.index)
                skin.append(inf)
        table = core._bundle_skin(skin, {i:i for i in names}, max(names)+1)
        mats = np.repeat(np.eye(4)[None], max(names)+1, axis=0)
        for i, name in names.items():
            if name in deform:
                mats[i] = np.array(deform[name])
        deformed = pts.copy()
        if rows:
            m = mats[np.array([v["boneIndex"] for v in table])]
            mix = np.einsum("ni,nijk->njk",np.array([v["weight"] for v in table]),m)
            deformed[rows] = transform(mix[:,:3,:],pts[rows])
    edges = np.empty(len(obj.data.edges)*2, dtype=np.int32)
    obj.data.edges.foreach_get("vertices", edges)
    a,b = edges.reshape(-1,2).T
    length = lambda p: np.linalg.norm(p[a]-p[b], axis=1)
    old = length(pts)
    ratio = np.abs(length(deformed) / np.maximum(old,1e-8) - 1)
    ratio[old<1e-8] = 0
    score = np.zeros(len(pts))
    np.maximum.at(score,a,ratio)
    np.maximum.at(score,b,ratio)
    result = sc.gmi_heat_object
    if result and result.get("gmi_preview_only"):
        previous = result.get("gmi_source")
        if previous:
            previous.hide_set(False)
        bpy.data.objects.remove(result,do_unlink=True)
    mesh = bpy.data.meshes.new("GMI 形变检查")
    mesh.from_pydata(deformed.tolist(),[],[tuple(p.vertices) for p in obj.data.polygons])
    overlay = bpy.data.objects.new(mesh.name,mesh)
    ctx.collection.objects.link(overlay)
    overlay.matrix_world = obj.matrix_world
    overlay["gmi_preview_only"] = True
    overlay["gmi_source"] = obj
    sc.gmi_heat_object = overlay
    obj.hide_set(True)
    color = mesh.color_attributes.new(name="Stretch",type="FLOAT_COLOR",domain="POINT")
    x = np.minimum(score / sc.gmi_heat_scale,1.)
    rgba = np.stack([x,1-x,0.15*(1-x),np.ones_like(x)],axis=1)
    marked=x>=1
    if issues:
        rgba[list(issues)]=(1.,0.,1.,1.)
        marked[list(issues)]=True
    color.data.foreach_set("color",rgba.astype(np.float32).ravel())
    mesh.color_attributes.active_color = color
    mesh.vertices.foreach_set("select",marked)
    if ctx.space_data and ctx.space_data.type == 'VIEW_3D':
        shade = ctx.space_data.shading
        overlay["gmi_shade"] = shade.type + "|" + shade.color_type
        shade.type = "SOLID"
        shade.color_type = "VERTEX"
    return f"边长变化 P95 {np.percentile(ratio,95):.1%}，最大 {ratio.max():.1%}，高亮 {int((x>=1).sum())} 点"

def close_heat(ctx, select=False):
    overlay = ctx.scene.gmi_heat_object
    if not overlay or not overlay.get("gmi_preview_only"):
        raise ValueError("没有形变检查副本")
    obj = overlay.get("gmi_source")
    if obj:
        activate(ctx, obj)
        if select and len(obj.data.vertices) == len(overlay.data.vertices):
            for p in obj.data.polygons:
                p.select = False
            for e in obj.data.edges:
                e.select = False
            for a,b in zip(obj.data.vertices, overlay.data.vertices):
                a.select = b.select
    if "gmi_shade" in overlay and ctx.space_data and ctx.space_data.type == 'VIEW_3D':
        shade = ctx.space_data.shading
        shade.type, shade.color_type = overlay["gmi_shade"].split("|")
    mesh = overlay.data
    bpy.data.objects.remove(overlay,do_unlink=True)
    if not mesh.users:
        bpy.data.meshes.remove(mesh)
    return "已返回作者模型"


def paint(ctx, obj):
    sc = ctx.scene
    mesh = obj.data
    mask = mesh.attributes.get("GMI_COLOR_MASK")
    if mask is None:
        mask = mesh.attributes.new("GMI_COLOR_MASK", 'INT', 'POINT')
    ink = mesh.color_attributes.get("GMI_PACKED")
    if ink is None:
        ink = mesh.color_attributes.new(name="GMI_PACKED",type='FLOAT_COLOR',domain='POINT')
    mask = mesh.attributes["GMI_COLOR_MASK"]
    count = 0
    for v in mesh.vertices:
        if not v.select:
            continue
        i = v.index
        r,g,b = [round(x*15) for x in sc.gmi_ink_rgb]
        values = (16*r+g, 16*b+sc.gmi_band, sc.gmi_width, sc.gmi_rim*16)
        field = sc.gmi_ink_field
        if field == "RESET":
            mask.data[i].value = 0
        else:
            flags = int(field)
            old = ink.data[i].color
            ink.data[i].color = core.merge_packed_color(old, [n/255 for n in values], flags)
            mask.data[i].value |= flags
        count += 1
    return f"已编辑 {count} 个顶点"


def apply_ink(obj, data):
    attr = obj.data.attributes.get("GMI_COLOR_MASK")
    ink = obj.data.color_attributes.get("GMI_PACKED")
    if attr and ink:
        for j,i in enumerate(data["vertexIndices"]):
            flags = attr.data[i].value
            if flags:
                data["colors"][j] = core.merge_packed_color(data["colors"][j],ink.data[i].color,flags)


def preview_material(material, nodes, scene, component, source):
    """Material Preview approximation, not a replacement for the game's lighting."""
    tree = material.node_tree
    def node(kind,x,y):
        item = tree.nodes.new(kind)
        item.location = (x,y)
        return item
    link = tree.links.new
    shader = next((n for n in tree.nodes if n.type=='BSDF_PRINCIPLED'),None)
    if not shader or not nodes[0].image:
        return
    base, mask, shade = nodes[:3]
    for n,y in zip((base,mask,shade),(550,180,-240)):
        n.location = (-1350,y)
    rgb = base.outputs["Color"]
    if mask.image:
        mask.image.colorspace_settings.name="Non-Color"
        mask.image.alpha_mode = 'CHANNEL_PACKED'
        split = node("ShaderNodeSeparateColor",-1010,80)
        link(mask.outputs["Color"],split.inputs[0])
        inverse = node("ShaderNodeMath",-780,-115)
        inverse.operation='SUBTRACT'
        inverse.inputs[0].default_value=1.
        link(split.outputs[1],inverse.inputs[1])
        link(inverse.outputs[0],shader.inputs["Roughness"])
        link(split.outputs[2],shader.inputs["Metallic"])
        if shade.image:
            shade.image.alpha_mode = 'CHANNEL_PACKED'
            geom = node("ShaderNodeNewGeometry",-1330,850)
            dot = node("ShaderNodeVectorMath",-1040,820)
            dot.operation = 'DOT_PRODUCT'
            dot.inputs[1].default_value=(.35,-.45,.82)
            link(geom.outputs["Normal"],dot.inputs[0])
            # Neutral MatCap offset and a linear ramp when the stage LUT is unavailable.
            ramp = node("ShaderNodeMath",-790,820)
            ramp.operation='MULTIPLY_ADD'
            ramp.use_clamp=True
            link(dot.outputs["Value"],ramp.inputs[0])
            ramp.inputs[1].default_value=.5
            link(split.outputs[0],ramp.inputs[2])
            dark=node("ShaderNodeMixRGB",-770,430)
            dark.blend_type='MULTIPLY'
            link(shade.outputs["Alpha"],dark.inputs[0])
            link(shade.outputs["Color"],dark.inputs[1])
            link(rgb,dark.inputs[2])
            mix=node("ShaderNodeMixRGB",-520,530)
            link(ramp.outputs[0],mix.inputs[0])
            link(dark.outputs[0],mix.inputs[1])
            link(rgb,mix.inputs[2])
            rgb=mix.outputs[0]
        if component=="hair" and scene.gmi_hhl:
            tex=node("ShaderNodeTexImage",-790,-420)
            tex.image=bpy.data.images.load(bpy.path.abspath(scene.gmi_hhl),check_existing=False)
            bright=node("ShaderNodeMixRGB",-260,570)
            bright.blend_type='MIX'
            link(mask.outputs["Alpha"],bright.inputs[0])
            link(rgb,bright.inputs[1])
            link(tex.outputs[0],bright.inputs[2])
            rgb=bright.outputs[0]
    link(rgb,shader.inputs["Base Color"])
    if source and source.gmi_alpha_mode != "OPAQUE":
        alpha=node("ShaderNodeMath",-280,-160)
        alpha.operation='MULTIPLY' if source.gmi_alpha_mode=='GMI_TRANSPARENT' else 'GREATER_THAN'
        alpha.inputs[1].default_value=source.gmi_transparent_alpha if alpha.operation=='MULTIPLY' else .33
        link(base.outputs["Alpha"],alpha.inputs[0])
        link(alpha.outputs[0],shader.inputs["Alpha"])
        if hasattr(material,"surface_render_method"):
            material.surface_render_method='BLENDED'


def setup_pbr(ctx, obj):
    sc = ctx.scene
    material = obj.active_material
    if not material or not material.use_nodes:
        raise ValueError("请选中使用节点的材质")
    p = next((n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'),None)
    if not p:
        raise ValueError("找不到 Principled BSDF")
    def texture(socket):
        links = p.inputs[socket].links
        image = getattr(links[0].from_node,"image",None) if links else None
        if image and image.filepath and not image.packed_file:
            return bpy.path.abspath(image.filepath, library=image.library)
        return ""
    base = texture("Base Color")
    if not base:
        raise ValueError("请把外部基础色图直接接到 Principled 的基础色输入")
    sc.gmi_base_color_file = base
    sc.gmi_roughness = texture("Roughness")
    sc.gmi_t1_b_file = texture("Metallic")
    sc.gmi_t1_g_file = ""
    return "已读入当前图集，确认后使用生成游戏材质贴图"


def original_material(ctx, obj):
    if not obj.active_material or not obj.active_material.get("gmi_original"):
        raise ValueError("当前材质没有预览前的原件")
    obj.active_material = obj.active_material["gmi_original"]
    return "已恢复原材质"


class GMI_Donor(bpy.types.PropertyGroup):
    payload: StringProperty()


class GMI_OT_studio(bpy.types.Operator):
    bl_idname = "gmi.studio"
    bl_label = "模型制作工具"
    bl_options = {'REGISTER','UNDO'}
    action: StringProperty()

    def execute(self, context):
        try:
            if self.action == "MOTION":
                msg=motion_report(context.scene)
            elif self.action == "READ":
                msg = import_chains(context)
            elif self.action in {"CLOSE","SELECT"}:
                msg = close_heat(context,self.action=="SELECT")
            else:
                if context.scene.gmi_heat_object:
                    close_heat(context)
                obj = author(context)
                if obj.get("gmi_pose_preview") and self.action in {"ADOPT","PICK","LOAD_SERIES"}:
                    raise ValueError("请先应用姿势或恢复原件")
                msg = {"POSE":apply_pose, "BAKE":bake, "RESTORE":restore, "HEAT":heat,
                       "PAINT":paint, "PBR":setup_pbr, "LOCATE":locate,
                       "ADOPT":adopt,"PICK":lambda ctx,o:adopt(ctx,o,True),
                       "REVIEW":review,"PREVIEW":preview,"SAVE_SERIES":save_series,"LOAD_SERIES":load_series,
                       "ORIGINAL":original_material}[self.action](context,obj)
            context.scene.gmi_studio_result = msg
            self.report({'INFO'},msg)
            return {'FINISHED'}
        except (ValueError, KeyError, IndexError, RuntimeError, OSError, ImportError, LookupError) as e:
            self.report({'ERROR'},str(e))
            return {'CANCELLED'}


def physics_record(sc):
    """Resolve an explicit, 1-based selection without modifying either source."""
    obj=sc.gmi_author_object
    if sc.gmi_physics_source=='REFERENCE':
        row=sc.gmi_donors.get(sc.gmi_profile_choice)
        if not row:
            raise ValueError("请先选择原版物理部件")
        data=[json.loads(row.payload)]
        part=data[0]
    else:
        row=None
        data=profiles(obj) if obj else []
        if sc.gmi_physics_part>len(data):
            raise ValueError(f"当前网格有 {len(data)} 个已绑定部件")
        part=data[sc.gmi_physics_part-1]
    if sc.gmi_physics_column>len(part["columns"]):
        raise ValueError(f"该部件有 {len(part['columns'])} 列")
    col=part["columns"][sc.gmi_physics_column-1]
    j=sc.gmi_physics_node-1
    if j>=len(col):
        raise ValueError(f"该列有 {len(col)} 个节点")
    layer=part["layers"][j] if j<len(part["layers"]) else None
    return row,data,col[j],layer


class GMI_OT_edit_physics(bpy.types.Operator):
    bl_idname="gmi.edit_physics"
    bl_label="编辑原生物理参数"
    bl_options={'UNDO'}

    damping:FloatProperty(name="阻尼",precision=5)
    stiffness:FloatProperty(name="刚度",precision=5)
    spring:FloatProperty(name="弹簧",precision=5)
    mass:FloatProperty(name="质量",min=0)
    wind:FloatProperty(name="风力")
    rootWeight:FloatProperty(name="根运动权重")
    colliderRadius:FloatProperty(name="碰撞半径",min=0,precision=5)
    collisionMask:IntProperty(name="碰撞掩码")
    useLimit:BoolProperty(name="启用角度限位")
    limitX:bpy.props.IntVectorProperty(name="X 最小 / 最大",size=2)
    limitY:bpy.props.IntVectorProperty(name="Y 最小 / 最大",size=2)
    limitZ:bpy.props.IntVectorProperty(name="Z 最小 / 最大",size=2)
    radius:FloatProperty(name="该层半径（整列组）",min=0,precision=5)
    around:BoolProperty(name="该层首尾相连")
    active:BoolProperty(name="启用该层")
    smoothing:FloatProperty(name="该层平滑",precision=5)
    layer_fields=('active','around','radius','smoothing')
    fields=('damping','stiffness','spring','mass','wind','rootWeight','colliderRadius',
            'collisionMask','useLimit','limitX','limitY','limitZ')

    def invoke(self,context,event):
        try:
            _,_,node,layer=physics_record(context.scene)
        except ValueError as e:
            self.report({'ERROR'},str(e))
            return {'CANCELLED'}
        for key in self.fields:
            if key in node['swing']:
                value=node['swing'][key]
                if key.startswith('limit'):
                    value=[int(x) for x in value]
                setattr(self,key,bool(value) if key=='useLimit' else value)
        if layer:
            for key in self.layer_fields:
                if key in layer:
                    setattr(self,key,layer[key])
        return context.window_manager.invoke_props_dialog(self,width=400)

    def draw(self,context):
        row,_,node,layer=physics_record(context.scene)
        self.layout.label(text=node.get('sourceName',node['source']))
        self.layout.label(text="仅修改工程中的参考，已绑定的链保持原值" if row else "修改当前作者网格的已绑定链")
        for key in self.fields:
            if key in node['swing']:
                self.layout.prop(self,key)
        if layer:
            for key in self.layer_fields:
                if key in layer:
                    self.layout.prop(self,key)

    def execute(self,context):
        sc=context.scene
        try:
            row,data,node,layer=physics_record(sc)
            swing=node['swing']
            for key in self.fields:
                if key not in swing or not self.properties.is_property_set(key):
                    continue
                value=getattr(self,key)
                if key.startswith('limit'):
                    value=list(value)
                    if value[0]>value[1]:
                        raise ValueError("限位最小值不能超过最大值")
                if key=='useLimit':
                    value=int(value)
                if isinstance(value,float) and np.float32(swing[key])==value:
                    continue
                swing[key]=value
            if layer:
                for key in self.layer_fields:
                    if key in layer and self.properties.is_property_set(key):
                        layer[key]=getattr(self,key)
            if row:
                row.payload=json.dumps(data[0])
            else:
                sc.gmi_author_object['gmi_native_profiles']=json.dumps(data)
            return {'FINISHED'}
        except ValueError as e:
            self.report({'ERROR'},str(e))
            return {'CANCELLED'}


CLASSES = (GMI_Donor,GMI_OT_studio,GMI_OT_edit_physics)


def properties():
    return {
        'pose_mode':EnumProperty(name="目标姿势",items=[("T","T Pose",""),("A","A Pose",""),("TARGET","目标骨架","")]),
        'pose_amount':FloatProperty(name="转换量",min=0,max=1,default=1),
        'a_angle':FloatProperty(name="A 角度",min=0,max=85,default=39),
        'shoulder':FloatProperty(name="肩部参与",min=0,max=1,default=1),
        'roll':FloatProperty(name="手腕滚转 °",min=-180,max=180),
        'pose_fingers':BoolProperty(name="沿目标骨架对齐手指"),
        'test_pose':EnumProperty(name="形变测试",items=[("SOURCE","当前姿势",""),("Arm","抬落臂",""),("ForeArm","屈肘",""),("Hand","拧腕",""),("UpLeg","左抬腿",""),("Spine","转身","")]),
        'test_angle':FloatProperty(name="测试角度 °",min=-150,max=150,default=45),
        'heat_scale':FloatProperty(name="红色对应边长变化",default=.2,min=.001,max=5,subtype="FACTOR"),
        'heat_object':PointerProperty(type=bpy.types.Object),
        'donor':StringProperty(name="原版服装或发型 AB",subtype='FILE_PATH'),
        'donors':bpy.props.CollectionProperty(type=GMI_Donor),
        'profile_choice':StringProperty(name="部件"),
        'resource_root':StringProperty(name="资源库 libraries",subtype='DIR_PATH',update=library.root_changed),
        'series_file':StringProperty(name="系列配置 JSON",subtype='FILE_PATH'),
        'measure_motion':BoolProperty(name="导出带短时动作诊断的测试包",description="Runtime 对手臂、手指和已配对的摇物骨记录 300 帧，发布时关闭"),
        'physics_source':EnumProperty(name="编辑对象",items=[("REFERENCE","原版参考副本",""),("BOUND","当前网格已绑定链","")]),
        'physics_part':IntProperty(name="部件序号",min=1,default=1),
        'physics_column':IntProperty(name="列号",min=1,default=1),
        'physics_node':IntProperty(name="节点序号",min=1,default=1),
        'motion_log':StringProperty(name="实机日志（可选）",subtype='FILE_PATH',
            description="可指定一次 swing-compare.log，留空时查找工程、输出目录和附近的 gakumas-mod"),
        'open_panel':BoolProperty(name="开衩 / 开放面片",description="取消首尾闭环，按开口分片"),
        'chain_host':StringProperty(name="目标宿主",description="默认沿用样本的宿主骨"),
        'studio_result':StringProperty(),
        'hhl':StringProperty(name="发丝高光 t6",subtype='FILE_PATH'),
        'roughness':StringProperty(name="粗糙度 → 1−R 写入 t1.G",subtype='FILE_PATH'),
        'ink_field':EnumProperty(name="编辑字段",items=[("1","描边色",""),("2","LUT 行",""),("4","描边宽度",""),("8","边缘光",""),("15","全部已知字段",""),("RESET","恢复默认","")]),
        'ink_rgb':FloatVectorProperty(name="描边色",subtype='COLOR',min=0,max=1,size=3),
        'band':IntProperty(name="LUT 行",min=0,max=15),
        'width':IntProperty(name="宽度",min=0,max=15,default=4),
        'rim':IntProperty(name="边缘光",min=0,max=15),
    }


def register():
    for key,value in properties().items():
        setattr(bpy.types.Scene,"gmi_"+key,value)
    bpy.types.Material.gmi_prop_segment = IntProperty(name="目标原生段",min=0,default=0)
    for key, title in (("baseColor","基础色"),("packedMask","混合遮罩"),("shadeColor","暗面色")):
        setattr(bpy.types.Material,"gmi_section_"+key,StringProperty(name=title,subtype='FILE_PATH'))


def unregister():
    for key in properties():
        delattr(bpy.types.Scene,"gmi_"+key)
    for key in ("prop_segment","section_baseColor","section_packedMask","section_shadeColor"):
        delattr(bpy.types.Material,"gmi_"+key)


def draw(layout, sc, stage, obj):
    from .ui import _section
    def button(box,label,action):
        box.operator("gmi.studio",text=label).action=action
    def props(box,*keys):
        for key in keys:
            box.prop(sc,"gmi_"+key)
    if stage == "MODEL":
        box = _section(layout,"GMI_pose_tools","高级 A/T Pose 转换")
        if box:
            props(box,"pose_mode","pose_amount","shoulder")
            if sc.gmi_pose_mode == "A":
                props(box,"a_angle")
            props(box,"roll","pose_fingers")
            box.label(text="以静止骨架为起点，预览副本暂停约束与动作")
            button(box,"在副本预览 / 刷新","POSE")
            button(box,"应用为静止姿势","BAKE")
        box = _section(layout,"GMI_stretch_tools","形变热图 · 原姿势 / 目标四权重")
        if box:
            props(box,"test_pose","test_angle","heat_scale")
            button(box,"显示形变热图","HEAT")
            if sc.gmi_heat_object:
                button(box,"选出红色区域并返回","SELECT")
                button(box,"关闭热图","CLOSE")
    if stage == "RIG":
        box = _section(layout,"GMI_preserve_tools","保留外模已有物理")
        if box:
            button(box,"定位当前目标的物理参考","LOCATE")
            button(box,"批量保留已有服装链和权重","ADOPT")
            button(box,"选区源链使用所选物理参考","PICK")
        box = _section(layout,"GMI_weight_review","权重检查与变形预览")
        if box:
            button(box,"检查权重损失并选中问题点","REVIEW")
            props(box,"test_pose","test_angle")
            button(box,"预览变形、权重和缺图","PREVIEW")
            if sc.gmi_heat_object:
                button(box,"选出红色变形和紫色权重问题","SELECT")
                button(box,"关闭预览","CLOSE")
        box = _section(layout,"GMI_series","同系列设置")
        if box:
            props(box,"series_file")
            button(box,"保存同系列设置","SAVE_SERIES")
            button(box,"匹配系列设置并在副本应用","LOAD_SERIES")
        box = _section(layout,"GMI_diagnostics","实机诊断（只读）")
        if box:
            props(box,"measure_motion","motion_log")
            button(box,"分析实机摇物对照","MOTION")
        box = _section(layout,"GMI_new_chain","原版物理读取与编辑")
        if box:
            props(box,"donor")
            button(box,"从原版 AB 读取物理部件","READ")
            if sc.gmi_donors:
                box.prop_search(sc,"gmi_profile_choice",sc,"gmi_donors")
                row = sc.gmi_donors.get(sc.gmi_profile_choice)
                if row:
                    p = json.loads(row.payload)
                    box.label(text=f'{p["asset"]} · {p["host"]}')
                    hosts=[c["host"] for c in p.get("colliders",[])]
                    count=sum(1 for c in p["columns"] for b in c if b["referenced"])
                    box.label(text=f"碰撞体 {len(hosts)} 个 / {len(set(hosts))} 骨 · 跨骨限位 {count} 处")
                    if p["layers"]:
                        box.label(text="各层半径 mm  " + " / ".join(f'{l["radius"]*1000:.1f}' for l in p["layers"]))
            props(box,"chain_host","open_panel")
            props(box,"physics_source")
            if sc.gmi_physics_source=='BOUND':
                props(box,"physics_part")
            props(box,"physics_column","physics_node")
            try:
                _,_,node,_=physics_record(sc)
                box.label(text=node.get('sourceName',node['source'])+" ← "+node['source'])
                box.operator("gmi.edit_physics")
            except ValueError as e:
                box.label(text=str(e))
    if stage == "MATERIAL":
        if obj and obj.active_material and obj.active_material.get("gmi_original"):
            button(layout,"退出材质预览","ORIGINAL")
        box = _section(layout,"GMI_ink_tools","外部贴图")
        if box:
            button(box,"读当前 Principled 图集","PBR")
            props(box,"roughness")
    if stage != "MATERIAL" and obj and obj.get("gmi_previous_mesh"):
        button(layout,"返回上一步原件","RESTORE")
    if sc.gmi_studio_result:
        layout.label(text=sc.gmi_studio_result)
