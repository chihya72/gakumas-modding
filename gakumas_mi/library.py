"""Library selection and resource suggestions for the Blender sidebar."""
from functools import lru_cache
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from bpy.props import StringProperty, EnumProperty, BoolProperty
import json


def path(raw):
    return Path(bpy.path.abspath(raw)).expanduser()


def preferences(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


@lru_cache(maxsize=12)
def catalog(folder, kind):
    try:
        return tuple(sorted(p.name for p in folder.iterdir()
                            if p.name.startswith("mdl_chr_") and p.name.endswith("_" + kind)
                            and p.is_dir()))
    except OSError:
        return ()


def resources(sc):
    if not sc.gmi_body_json_library_dir.strip():
        return ()
    return catalog(path(sc.gmi_body_json_library_dir), sc.gmi_component_id)


@lru_cache(maxsize=16)
def _profile_asset(file, modified):
    from . import core
    return core.load_json(file).get("target", {}).get("bodyResource", "")


def profile_asset(sc):
    selected = sc.gmi_body_resource.strip()
    if selected:
        suffix = "_" + sc.gmi_component_id
        if selected.endswith(("_hair", "_body")) and not selected.endswith(suffix):
            return ""
        key = selected.removeprefix("mdl_chr_").removesuffix(suffix)
        return "mdl_chr_" + key + suffix if "-" in key else ""
    if not sc.gmi_profile_dir.strip():
        return ""
    try:
        file = path(sc.gmi_profile_dir) / "profile.json"
        asset = _profile_asset(file, file.stat().st_mtime_ns)
        return asset if isinstance(asset, str) and asset.endswith(("_body", "_hair")) else ""
    except (ValueError, OSError, AttributeError, TypeError):
        return ""


def template_for_profile(sc):
    """Use the packer's resolver, without reading a multi-MB mesh during redraw."""
    from . import operators
    asset = profile_asset(sc)
    if not asset.endswith("_" + sc.gmi_component_id):
        return None
    try:
        return Path(operators._resolve_bundle_template(sc, asset))
    except (ValueError, OSError, AttributeError, TypeError):
        return None


ACTORS = {
    "amao":"有村麻央", "andk":"蓝井抚子", "atbm":"雨夜燕", "fktn":"藤田琴音",
    "hkne":"冰渡香名江", "hmsz":"秦谷美铃", "hrnm":"姬崎莉波", "hski":"花海咲季",
    "hume":"花海佑芽", "jkno":"十王邦夫", "jsna":"十王星南", "kcna":"仓本千奈",
    "kllj":"葛城莉莉娅", "krnh":"贺阳燐羽", "ktko":"黑井崇男", "myu0":"真城优",
    "nasr":"根绪亚纱里", "prkr":"贺阳燐羽", "sgka":"白草月花", "shro":"筱泽广",
    "ssmk":"紫云清夏", "sson":"白草四音", "trda":"舞蹈训练员", "trvi":"视觉训练员",
    "trvo":"歌唱训练员", "ttmr":"月村手毬", "bdnc":"伴舞", "cmmn":"通用",
}


@lru_cache(maxsize=18)
def _table(file):
    try:
        rows = json.loads(file.read_text(encoding="utf-8-sig"))["data"]
        if not isinstance(rows, list):
            return {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        name = row.get("name")
        if isinstance(name, str) and name.strip():
            result[row["id"].removeprefix("costume_head_")] = name.strip()
    return result


def names(sc, kind):
    root = sc.gmi_resource_root.strip()
    file = {"body":"Costume.json", "hair":"CostumeHead.json"}[kind]
    return _table(path(root) / file) if root else {}


def caption(sc, asset):
    key, _, kind = asset.removeprefix("mdl_chr_").rpartition("_")
    if kind not in ("body", "hair") or "-" not in key:
        return asset
    actor = key.split("-")[0]
    return "  ·  ".join(filter(None, (ACTORS.get(actor), names(sc, kind).get(key), key)))


def character_search(sc, context, text):
    actors = {n[8:].split("-")[0] for n in resources(sc)}
    labels = ACTORS
    return sorted(a for a in actors if actor_code(text) in a or text.strip() in labels.get(a, ""))


def matches_actor(sc, actor):
    query = actor_code(sc.gmi_character_filter)
    return not query or query == actor or query in ACTORS.get(actor, "")


def actor_code(text):
    query = text.strip().lower().replace("鈴","铃")
    hits = [code for code, name in ACTORS.items() if query and query in name]
    return hits[0] if len(hits) == 1 else query


def resource_search(sc, context, text):
    labels = names(sc, sc.gmi_component_id)
    query = text.strip().lower().replace("搖","摇").replace("籃","篮")
    if sc.gmi_component_id=="body" and (query == "海奏ララバイ" or
            (not labels and query in {"海奏", "海奏摇篮曲"})):
        query = "hmsz-cstm-0167"
    elif query.isdecimal():
        query = query.zfill(4)
    return [n for n in resources(sc) if matches_actor(sc, n[8:].split("-")[0])
            and (query in n.lower() or query in labels.get(n[8:-5], "").lower())]


def filter_changed(sc, context):
    actor = actor_code(sc.gmi_character_filter)
    if actor and sc.gmi_body_resource.startswith("mdl_chr_") and not matches_actor(
            sc, sc.gmi_body_resource[8:].split("-")[0]):
        sc.gmi_body_resource = ""


def root_changed(sc, context):
    clear_cache()
    if not sc.gmi_resource_root.strip():
        return
    root = path(sc.gmi_resource_root)
    sc.gmi_body_json_library_dir = str(root / f"assetstudio-{sc.gmi_component_id}-json")
    sc.gmi_bundle_template = str(root / "templates")


@lru_cache(maxsize=8)
def template_names(folder):
    try:
        return frozenset(p.stem[9:] for p in folder.glob("template_mdl_chr_*.bundle") if p.is_file())
    except OSError:
        return frozenset()


def inventory(sc):
    root = path(sc.gmi_resource_root)
    counts = [len(catalog(root / f"assetstudio-{k}-json", k)) for k in ("body", "hair")]
    return (*counts, len(template_names(root / "templates")))


def clear_cache():
    _table.cache_clear()
    catalog.cache_clear()
    template_names.cache_clear()
    _profile_asset.cache_clear()


def component_changed(sc, context):
    kind = sc.gmi_component_id
    if sc.gmi_body_resource.endswith("_hair" if kind == "body" else "_body"):
        sc.gmi_body_resource = ""
    raw = sc.gmi_body_json_library_dir
    if raw and path(raw).name in ("assetstudio-body-json", "assetstudio-hair-json"):
        sc.gmi_body_json_library_dir = str(path(raw).with_name(f"assetstudio-{kind}-json"))
    elif not raw and sc.gmi_resource_root:
        sc.gmi_body_json_library_dir = str(path(sc.gmi_resource_root) / f"assetstudio-{kind}-json")


def mesh_problem(sc):
    raw = sc.gmi_body_json_library_dir.strip()
    if not raw:
        return "请选择 libraries 或手动指定网格 JSON 目录。"
    folder = path(raw)
    other = "body" if sc.gmi_component_id == "hair" else "hair"
    if folder.name == f"assetstudio-{other}-json":
        return "网格目录与制作目标不符，请切换资源库。"
    if not folder.is_dir():
        return "找不到网格目录，请检查资源库路径。"
    return ""


@persistent
def apply_defaults(_unused=None):
    clear_cache()
    prefs = preferences(bpy.context)
    if not prefs or not prefs.root:
        return
    for sc in bpy.data.scenes:
        if sc.library or sc.gmi_resource_root:
            continue
        if not sc.is_property_set("gmi_body_json_library_dir") and not sc.gmi_bundle_template:
            sc.gmi_resource_root = prefs.root


def _preference_changed(self, context):
    sc = context.scene
    if (sc and self.root and not sc.gmi_resource_root and not sc.gmi_bundle_template
            and not sc.is_property_set("gmi_body_json_library_dir")):
        sc.gmi_resource_root = self.root


class GMI_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    root: StringProperty(name="新工程默认资源库", subtype="DIR_PATH", update=_preference_changed)

    def draw(self, context):
        self.layout.prop(self, "root")


class GMI_OT_refresh_library(bpy.types.Operator):
    bl_idname = "gmi.refresh_library"
    bl_label = "重新扫描资源库"
    bl_description = "按 libraries 根目录重新定位网格与模板，并刷新资源编号"
    bl_options = {"UNDO"}

    def execute(self, context):
        sc = context.scene
        root_changed(sc, context)
        problem = mesh_problem(sc)
        if problem:
            self.report({"WARNING"}, problem)
        else:
            items = resources(sc)
            labels = names(sc, sc.gmi_component_id)
            count = sum(a[8:-5] in labels for a in items)
            self.report({"INFO"}, f"当前类型共 {len(items)} 项，名称匹配 {count} 项")
        return {"FINISHED"}


class GMI_OT_default_library(bpy.types.Operator):
    bl_idname = "gmi.default_library"
    bl_label = "设为新工程默认"
    bl_description = "保存到插件偏好设置，不覆盖其他工程已选的资源路径"

    def execute(self, context):
        prefs = preferences(context)
        raw = context.scene.gmi_resource_root
        if not prefs or not raw or not path(raw).is_dir() or mesh_problem(context.scene):
            self.report({"ERROR"}, "请先选择有效的 libraries 根目录")
            return {"CANCELLED"}
        prefs.root = str(path(raw).resolve())
        self.report({"INFO"}, "已设置默认资源库。若关闭了自动保存，请保存 Blender 偏好设置")
        return {"FINISHED"}


def picker_rows(sc, donor):
    if donor:
        from . import base_builder
        current, file, actor = base_builder.target(sc)
        assets = sorted(p.name for p in file.parent.glob(f"mdl_chr_{actor}-*_body")
                        if p.is_file() and p.name != current)
    else:
        assets = resource_search(sc, None, "")
    return [(a, caption(sc, a), a) for a in assets]


class GMI_OT_pick_model(bpy.types.Operator):
    bl_idname = "gmi.pick_model"
    bl_label = "搜索角色、模型名称或编号"
    bl_property = "model"
    bl_options = {"UNDO"}
    # Keep the enum strings alive for the lifetime of Blender's search popup.
    rows = []
    donor: BoolProperty(options={"SKIP_SAVE"})
    model: EnumProperty(items=lambda self, ctx: GMI_OT_pick_model.rows, options={"SKIP_SAVE"})

    def invoke(self, context, event):
        try:
            GMI_OT_pick_model.rows = picker_rows(context.scene, self.donor)
        except (ValueError, OSError) as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        if not GMI_OT_pick_model.rows:
            self.report({"WARNING"}, "没有匹配模型，请检查资源库、目标或角色筛选")
            return {"CANCELLED"}
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        sc = context.scene
        asset = self.model
        if not asset:
            return {"CANCELLED"}
        if self.donor:
            code = asset[8:-5].split("-", 1)[1]
            sc.gmi_base_code = code.removeprefix("cstm-")
            sc.gmi_choices.clear()
            sc.gmi_choice = ""
        else:
            sc.gmi_body_resource = asset
        return {"FINISHED"}


CLASSES = (GMI_Preferences, GMI_OT_refresh_library, GMI_OT_default_library, GMI_OT_pick_model)
