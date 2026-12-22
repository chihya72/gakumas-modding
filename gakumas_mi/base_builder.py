"""Compose original same-actor physics before authoring. Mesh weights stay author-owned."""
import importlib.util
import json
from pathlib import Path
import re
import zlib

import bpy
import numpy as np

from . import operators as op, studio, library


def engine():
    if not op.vendored_unitypy():
        raise ValueError("请使用含 UnityPy 的完整版插件")
    path = Path(__file__).with_name("native_graft.py")
    if not path.exists():
        path = path.parents[1] / "tools" / path.name
    spec = importlib.util.spec_from_file_location("gmi_graft", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def target(sc):
    asset, paths = studio.discover(sc, "body")
    match = re.fullmatch(r"mdl_chr_([a-z0-9]+)-[a-z]+-[0-9]{4}_body", asset or "")
    if not match or "donor" not in paths:
        raise ValueError("先选目标服装，并指定含 all_body 的资源库根目录")
    return asset, Path(paths["donor"]), match[1]


def source(g, path, actor, code):
    donor = path.with_name(g.costume_key(actor, code.strip()))
    if donor == path or not donor.is_file():
        raise ValueError("请选择资源库中同角色的另一套服装")
    body = g.Body(donor)
    g.check(body.ab["m_Name"] == donor.name, "原版 AB 名称不匹配")
    return body


def compose(sc):
    g = engine()
    asset, path, actor = target(sc)
    dst = g.Body(path)
    g.check(dst.ab["m_Name"] == asset, "底模资源不匹配")
    res = bytearray(dst.res.bytes)
    groups = {}
    for row in sc.gmi_parts:
        g.check(row.asset == asset, "目标已变更，请清空并重新选择物理组件")
        groups.setdefault(row.code, []).append(row.name)
    g.check(groups, "先添加组件")
    extras = []
    stats = []
    weighted = {dst.name(i) for i in g.bone_ids(dst)}
    for code, names in groups.items():
        src = source(g, path, actor, code)
        palette = [src.name(i) for i in g.bone_ids(src)]
        result = g.combine(src, dst, names, res, "GMI_" + code + "_", False)
        stats.append(result)
        result["weightedReuse"] = []
        for j, original in enumerate(palette):
            if original not in result["nodes"]:
                continue
            name = result["renamed"].get(original, original)
            if name in weighted:
                result["weightedReuse"].append(name)
                continue
            weighted.add(name)
            g.check(len(name.encode()) <= 63, "骨名超过 Blender 长度限制")
            i = dst.tr[name]
            trail = []
            while dst.data[i]["m_Father"]["m_PathID"]:
                trail.append(dst.name(i))
                i = dst.data[i]["m_Father"]["m_PathID"]
            dst.skin["m_Bones"].append(g.ptr(dst.tr[name]))
            dst.mesh["m_BoneNameHashes"].append(zlib.crc32("/".join(reversed(trail)).encode()))
            for k in ("m_BindPose", "m_BonesAABB"):
                dst.mesh[k].append(src.mesh[k][j])
            extras.append(node(dst, name, src.mesh["m_BindPose"][j]))
    return g, dst, res, extras, stats


def node(body, name, bp):
    t = body.data[body.tr[name]]
    parent = t["m_Father"]["m_PathID"]
    return dict(name=name, parentName=body.name(parent) if parent else "",
                bindPose={f"M{j}{i}": bp[f"e{i}{j}"] for i in range(4) for j in range(4)} if bp else None,
                **{"local"+k: list(t["m_Local"+k].values()) for k in ("Position","Rotation","Scale")})


def preview(ctx, g, body):
    bones = [body.name(i) for i in g.bone_ids(body)]
    names = list(body.tr)
    nodes = []
    for name in names:
        j = bones.index(name) if name in bones else None
        item = node(body, name, body.mesh["m_BindPose"][j] if j is not None else None)
        item.update(weightedIndex=j, parent=names.index(item["parentName"]) if item["parentName"] else -1)
        nodes.append(item)
    x, _, skin = body.streams()
    verts = x.view("<f4")[:, [0,2,1]] * [-1,-1,1]
    faces = np.frombuffer(bytes(body.mesh["m_IndexBuffer"]), "<u2").reshape(-1,3)
    mesh = bpy.data.meshes.new("GMI_Base")
    mesh.from_pydata(verts.tolist(), [], faces[:, ::-1].tolist())
    mesh.update()
    ref = bpy.data.objects.new(mesh.name, mesh)
    ctx.collection.objects.link(ref)
    ref.display_type = 'WIRE'
    ref["gmi_native_reference"] = True
    ref.hide_render = True
    weights = [dict(boneIndex=i, weight=w) for i,w in
               zip(skin.view("<u4")[:,4:].tolist(), skin.view("<f4")[:,:4].tolist())]
    op._create_armature(ctx, ref, dict(name=mesh.name, skeleton=dict(nodes=nodes), skin=weights))
    ref.parent.show_in_front = True
    ref.parent.data.display_type = 'STICK'
    return ref


def extension(sc, component):
    if component != "body" or not getattr(sc, "gmi_use_base", False):
        return []
    if not sc.gmi_base_info:
        raise ValueError("请先生成组合底模")
    data = json.loads(sc.gmi_base_info)
    if data["asset"] != target(sc)[0]:
        raise ValueError("底模目标已变化，请重新生成")
    return data["bones"]


def publish(sc, folder, output):
    if not getattr(sc, "gmi_use_base", False):
        return
    path = Path(folder) / "mod.json"
    manifest = json.loads(path.read_text("utf8"))
    rows = [r for r in manifest["replacements"] if r.get("part") == "body"]
    if len(rows) != 1 or rows[0]["source"] != target(sc)[0]:
        raise ValueError("组合底模仅用于对应的服装包")
    g, dst, res, bones, _ = compose(sc)
    g.check(bones == extension(sc,"body"), "资源已变化，请重新生成底模")
    g.package(dst, res, "assets/gmi/native/base.prefab", manifest["id"]+".native",
              Path(str(output)+".native.bundle"))
    rows[0]["nativeBase"] = True
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf8")


class GMI_Part(bpy.types.PropertyGroup):
    code: bpy.props.StringProperty()
    asset: bpy.props.StringProperty()


class GMI_OT_base(bpy.types.Operator):
    bl_idname = "gmi.native_base"
    bl_label = "原生物理底模"
    bl_options = {"UNDO"}
    action: bpy.props.StringProperty()

    def execute(self, ctx):
        sc = ctx.scene
        try:
            if self.action == "clear":
                sc.gmi_parts.clear()
                sc.gmi_base_info = ""
                sc.gmi_use_base = False
                return {"FINISHED"}
            asset, path, actor = target(sc)
            code = sc.gmi_base_code.strip()
            if self.action == "scan":
                g = engine()
                src = source(g,path,actor,code)
                names = sorted({src.name(i) for i in src.ids("MonoBehaviour")
                                if set(src.data[i]) & {"rootBones","dynamicCollider","setting","staticCollider"}})
                sc.gmi_choices.clear()
                for name in names:
                    row = sc.gmi_choices.add()
                    row.name, row.code, row.asset = name, code, asset
                sc.gmi_choice = ""
                self.report({"INFO"}, f"已读取 {len(names)} 个原生物理节点")
            elif self.action == "add":
                choice = sc.gmi_choices.get(sc.gmi_choice)
                if not choice or choice.code != code or choice.asset != asset:
                    raise ValueError("请读取来源并选择物理节点")
                if not any(r.name == choice.name and r.code == code for r in sc.gmi_parts):
                    row = sc.gmi_parts.add()
                    row.name, row.code, row.asset = choice.name, code, asset
                    sc.gmi_base_info = ""
                    sc.gmi_use_base = True
            elif self.action == "build":
                if ctx.mode != "OBJECT":
                    raise ValueError("请先切换到物体模式")
                g, dst, res, bones, stats = compose(sc)
                preview(ctx,g,dst)
                reuse = sorted({n for part in stats for n in part["weightedReuse"]})
                sc.gmi_base_info = json.dumps(dict(asset=asset,bones=bones,reused=reuse))
                sc.gmi_use_base = True
                self.report({"INFO"}, f"蒙皮骨复用 {len(reuse)} 根，新增 {len(bones)} 根。组件替换 {sum(s['replaced'] for s in stats)} 个，补入 {sum(s['merged'] for s in stats)} 个")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class GMI_PT_native_base(bpy.types.Panel):
    bl_label = "原生物理底模 · 实验性 RC4"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GakumasMI"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, ctx):
        sc, col = ctx.scene, self.layout
        col.prop(sc,"gmi_resource_root",text="资源库")
        asset, _ = studio.discover(sc, "body")
        col.label(text="当前目标  " + (library.caption(sc, asset) or "未选择"))
        if library.profile_asset(sc) == asset and asset and (
                (sc.gmi_body_resource and sc.gmi_body_resource != asset) or
                not library.matches_actor(sc, asset[8:].split("-")[0])):
            col.label(text="请核对当前目标，请先导入新目标", icon="INFO")
        col.label(text="同角色服装 · 自动带入关联控制器和碰撞体")
        col.operator("gmi.pick_model", text="按名称选择同角色来源服装", icon="VIEWZOOM").donor = True
        if asset and sc.gmi_base_code:
            code = sc.gmi_base_code.strip()
            key = code if "-" in code else "cstm-" + code
            col.label(text=library.caption(sc, asset.split("-")[0] + "-" + key + "_body"))
        row = col.row()
        row.prop(sc,"gmi_base_code",text="来源编号")
        row.operator("gmi.native_base",text="读取").action = "scan"
        col.prop_search(sc,"gmi_choice",sc,"gmi_choices",text="物理节点")
        row = col.row()
        row.operator("gmi.native_base",text="添加组件").action = "add"
        row.operator("gmi.native_base",text="清空").action = "clear"
        for r in sc.gmi_parts:
            col.label(text=r.code+"  "+r.name)
        col.operator("gmi.native_base",text="生成组合底模").action = "build"
        col.label(text="实验性功能，换装稳定性待验证", icon="INFO")
        col.prop(sc,"gmi_use_base",text="导出时使用组合底模")
        if sc.gmi_use_base and not sc.gmi_base_info:
            col.label(text="组件已变化，请生成组合底模", icon="INFO")
        if sc.gmi_base_info:
            info = json.loads(sc.gmi_base_info)
            if info.get("reused"):
                box = col.box()
                box.label(text="复用目标骨名，沿用原绑定姿势")
                for name in info["reused"]:
                    box.label(text=name, icon="BONE_DATA")
            if info["bones"]:
                col.label(text="新增骨骼请手动赋权或映射")
            col.label(text="安装时一并复制 .bundle.native.bundle")
            for b in json.loads(sc.gmi_base_info)["bones"]:
                col.label(text=b["name"], icon="BONE_DATA")


classes = (GMI_Part,GMI_OT_base,GMI_PT_native_base)
def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    for k in ("parts","choices"):
        setattr(bpy.types.Scene,"gmi_"+k,bpy.props.CollectionProperty(type=GMI_Part))
    for k in ("choice","base_code","base_info"):
        setattr(bpy.types.Scene,"gmi_"+k,bpy.props.StringProperty())
    bpy.types.Scene.gmi_use_base = bpy.props.BoolProperty(default=False)


def unregister():
    for k in ("parts","choices","choice","base_code","base_info","use_base"):
        delattr(bpy.types.Scene,"gmi_"+k)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
