import json

import bpy
from bpy.types import Panel

from . import core, library


_STATE_ICONS = {"reject": "CANCEL", "undecided": "ERROR"}

_STAGE_INFO = {
    "TARGET": ("1 · 目标与参照", "告诉插件要替换谁，并把原版参考网格与骨架带进场景。"),
    "MODEL": ("2 · 作者模型", "明确指定成品网格；后续不再依赖碰巧激活的对象。"),
    "MATERIAL": ("3 · 材质与贴图", "先整理材质槽和描边数据，再由 t0 派生遮罩和暗面。"),
    "RIG": ("4 · 骨架与物理", "身体骨映射到游戏骨；装饰骨明确选择合并、跟随或自建物理。"),
    "EXPORT": ("5 · 检查与导出", "把所有阻断项集中到一个地方，确认后生成可安装的 bundle。"),
}


def _is_hair_package(scene):
    return scene.gmi_component_id == "hair"


def _active_component(scene, obj):
    return obj.get("gmi_component_id", scene.gmi_component_id) if obj else scene.gmi_component_id


def _author_object(scene, context):
    chosen = getattr(scene, "gmi_author_object", None)
    if chosen is not None and chosen.type == "MESH":
        return chosen
    active = context.active_object
    return (active if active is not None and active.type == "MESH"
            and not active.get("gmi_weighted_reference") else None)


# ---------------------------------------------------------------- 视觉层级
# Blender 侧栏能表达层级的手段就那么几种。这里把它们**绑死成四个角色**，全插件只用这四个
# 画东西 —— 以前标题和正文都是 `box.label()`，屏幕上完全等重，作者分不出哪个是标题、
# 哪句是说明、哪一项非填不可（2026-08-24 作者原话："根本没有主次"）。
#
#   小节标题 `_section()`  真正的可折叠子面板：有三角箭头 + 加粗底，Blender 用户一眼认得
#   必填输入 `_need()`     空着就整行变红，不用读说明也知道非填不可
#   主操作   `_go()`       放大的按钮，一个小节最多一个
#   说明正文 `_note()`     变灰（`active=False`），永远比上面三样轻

def _section(layout, key, title, *, closed=True, alert=False):
    """**可折叠的次要区**：诊断、可选、高级。必经之路不要用它，直接铺在面板上。

    只在 `alert` 时把标题整行变红 —— 颜色是 Blender 里唯一不会和折叠箭头混淆的信号。
    2026-08-24 试过给"完成"画 ✔：每行都有标记等于没有标记，而且 `CHECKMARK` 和折叠
    箭头同色同粗细，并排看不出区别（作者原话："完全分不清"）。**只标异常，不标正常。**
    """
    header, body = layout.panel(key, default_closed=closed)
    header.alert = alert
    header.label(text=title)
    return body


def _group(layout, title):
    """**必经之路的一段**：不可折叠。标题用一行分隔 + 文字，重量介于面板标题和正文之间。"""
    layout.separator()
    row = layout.row()
    row.label(text=title)
    return layout.column(align=True)


def _need(layout, scene, prop, **kwargs):
    """必填项：值为空就把这一行标红。"""
    row = layout.row()
    row.alert = not str(getattr(scene, prop, "") or "").strip()
    row.prop(scene, prop, **kwargs)


def _go(layout, operator, text, icon="PLAY", enabled=True):
    """这一小节的主操作。放大 = "该点的就是我"。"""
    row = layout.row()
    row.scale_y = 1.5
    row.enabled = enabled
    return row.operator(operator, text=text, icon=icon)


def _note(layout, text, icon="NONE"):
    """说明文字：一律变灰。它是"看不懂时才读"的东西，不该和标题抢注意力。"""
    column = layout.column()
    column.active = False
    column.label(text=text, icon=icon)


def _model_problems(obj):
    if obj is None:
        return ["还没有选择作者模型：在下面选择网格，或先在 3D 视图激活它。"]
    problems = []
    if not obj.vertex_groups:
        problems.append("作者模型没有顶点组：先完成骨架绑定与权重。")
    if obj.data.uv_layers.active is None:
        problems.append("作者模型没有活动 UV0：整理图集并把导出 UV 设为活动层。")
    if not obj.material_slots or all(slot.material is None for slot in obj.material_slots):
        problems.append("作者模型没有有效材质槽：先按皮肤、布料、金属等用途分材质。")
    armature = next((modifier.object for modifier in obj.modifiers
                     if modifier.type == "ARMATURE" and modifier.object), None)
    if armature is None:
        problems.append("作者模型没有 Armature 修改器：先绑定到作者骨架。")
    if any(abs(float(value) - 1.0) > 1e-4 for value in obj.scale):
        problems.append("对象缩放尚未应用：确认尺寸后执行 Ctrl+A → 缩放。")
    if any(abs(float(value)) > 1e-4 for value in obj.rotation_euler):
        problems.append("对象旋转尚未应用：确认朝向后执行 Ctrl+A → 旋转。")
    return problems


def _bone_problem(item, scene=None):
    target = _row_effective_target(item)
    strategy = item.strategy
    category = item.swing_category
    swing_anchor = item.swing_anchor
    if scene is not None and getattr(item, "is_group_child", False):
        from . import operators
        parent = operators._group_parent(scene, item)
        if parent is not None:
            decision = operators._row_member_decisions(parent).get(item.source) or {}
            target = decision.get("target") or decision.get("auto_target") or ""
            strategy = decision.get("strategy") or "auto"
            category = decision.get("category") or "auto"
            swing_anchor = bool(decision.get("swing_anchor"))
            state = core.row_state(target, strategy)
        else:
            state = _row_state(item)
    else:
        state = _row_state(item)
    if state == "undecided":
        return "这组骨还没决定：映射到游戏骨，或选择一种装饰骨处理。"
    if state == "reject":
        return "这组骨被标记为拒绝导出：删除相关权重或改成可执行的处理方式。"
    if not target and strategy == "integrate" and item.anchor_only and not swing_anchor:
        return "权重全在链根但链根不会摆：打开“链根参与摆动”，否则游戏里不会动。"
    if not target and strategy == "native_driver":
        resolved = category if category != "auto" else core.swing_category(item.source)
        if resolved not in core.DRIVER_CATEGORIES:
            return "所选部件类型没有原版布料驱动器：改为裙、披挂或袖，或换一种处理。"
    return ""


def _stage_problems(scene, context, stage):
    obj = _author_object(scene, context)
    if stage == "TARGET":
        problems = []
        if not library.profile_asset(scene):
            problems.append("请按角色或名称选择目标模型。")
        if problem := library.mesh_problem(scene):
            problems.append(problem)
        return problems
    if stage == "MODEL":
        return _model_problems(obj)
    if stage == "MATERIAL":
        problems = []
        if obj is None:
            problems.append("没有作者模型：回到阶段 2 选择网格。")
        elif not obj.material_slots or all(slot.material is None for slot in obj.material_slots):
            problems.append("作者模型没有有效材质槽：回到模型准备阶段分好材质。")
        if not str(scene.gmi_base_color_file or "").strip():
            problems.append("没有基础色 t0：游戏会沿用原贴图并导致颜色错乱。")
        if obj and not _is_hair_package(scene) and any(
                slot.material and getattr(slot.material, "gmi_alpha_mode", "") == "NATIVE_CO"
                for slot in obj.material_slots) and not str(scene.gmi_opacity_texture_file or "").strip():
            problems.append("存在“原生co”材质，但没有填写它自己的基础色贴图。")
        return problems
    if stage == "RIG":
        problems = []
        if obj is None or not obj.vertex_groups:
            problems.append("没有可处理的作者权重：回到阶段 2 选择已绑定网格。")
        if not scene.gmi_bone_map:
            problems.append("还没有扫描源骨骼：用本页主按钮建立处理队列。")
        else:
            problems.extend(filter(None, (_bone_problem(item, scene) for item in scene.gmi_bone_map
                                           if not getattr(item, "is_group_child", False))))
            if not scene.gmi_rig_report:
                problems.append("尚未量对齐和跨关节权重带：处理完队列后运行体检。")
        return problems
    return [message for _, message, _ in _export_issues(scene, context)]


def _export_issues(scene, context):
    """Return the owning stage and first affected row without parsing translated labels."""
    from . import operators
    obj = _author_object(scene, context)
    if not library.profile_asset(scene):
        yield "TARGET", "请先选择目标模型", -1
    for message in _model_problems(obj):
        yield "MODEL", message, -1
    if not scene.gmi_base_color_file.strip():
        yield "MATERIAL", "缺少基础颜色（t0）", -1
    if not scene.gmi_output_dir.strip():
        yield "EXPORT", "请选择上方的输出目录", -1
    if not scene.gmi_package_id.strip():
        yield "EXPORT", "请填写上方的模组标识", -1
    if not scene.gmi_bundle_template.strip() and not library.template_for_profile(scene):
        yield "TARGET", "未找到模板，请选择资源库或手动指定模板", -1
    groups = {}
    for index, item in enumerate(scene.gmi_bone_map):
        if getattr(item, "is_group_child", False):
            continue
        problem = _bone_problem(item, scene)
        if problem and not (scene.gmi_allow_undecided and _row_state(item) == "undecided"):
            groups.setdefault(problem, []).append(index)
    for problem, indices in groups.items():
        prefix = f"{len(indices)} 组 · " if len(indices) > 1 else ""
        yield "RIG", prefix + problem, indices[0]
    pending_bake = any(
        decision["strategy"] == "bake"
        for item in operators._mapping_rows(scene)
        for decision in operators._row_member_decisions(item).values())
    if pending_bake and obj and not obj.get("gmi_baked_rest_offset"):
        yield "RIG", "在手动烘焙中执行烘焙静止形变", -1


class GMI_OT_fix_issue(bpy.types.Operator):
    bl_idname = "gmi.fix_issue"
    bl_label = "前往处理"
    bl_description = "切换到问题所在阶段，骨骼问题会选中第一组"

    stage: bpy.props.EnumProperty(items=[(k, v[0], "") for k, v in _STAGE_INFO.items()])
    index: bpy.props.IntProperty(default=-1)

    def execute(self, context):
        scene = context.scene
        scene.gmi_workflow_stage = self.stage
        if self.stage == "RIG" and 0 <= self.index < len(scene.gmi_bone_map):
            if _row_state(scene.gmi_bone_map[self.index]) != "undecided":
                scene.gmi_bone_map_only_undecided = False
            scene.gmi_bone_map_index = self.index
        return {"FINISHED"}


def _draw_stage_header(layout, scene, context, stage):
    title, description = _STAGE_INFO[stage]
    problems = _stage_problems(scene, context, stage)
    box = layout.box()
    row = box.row()
    row.label(text=title)
    if problems:
        row.alert = True
        row.label(text=f"{len(problems)} 处待处理", icon="ERROR")
    _note(box, description)
    return problems


def _draw_problems(layout, problems):
    for message in problems:
        row = layout.row()
        row.alert = True
        row.label(text=message, icon="ERROR")


def draw_profile_step(layout, scene):
    is_hair = _is_hair_package(scene)
    target_name = "发型" if is_hair else "身体"
    column = _group(layout, "资源库")
    column.prop(scene, "gmi_resource_root", text="libraries 根目录")
    row = column.row(align=True)
    row.operator("gmi.refresh_library", text="重新扫描", icon="FILE_REFRESH")
    if scene.gmi_resource_root and library.preferences(bpy.context):
        row.operator("gmi.default_library", text="设为新工程默认")
    if scene.gmi_resource_root:
        bodies, hair, templates = library.inventory(scene)
        _note(column, f"身体 {bodies}   发型 {hair}   模板 {templates}")
    if (problem := library.mesh_problem(scene)):
        column.label(text=problem, icon="ERROR")
    elif not scene.gmi_resource_root and scene.gmi_body_json_library_dir:
        _note(column, f"{target_name}资源 {len(library.resources(scene))} 项")
    paths = _section(layout, "GMI_library_paths", "手动指定网格与模板")
    if paths:
        paths.prop(scene, "gmi_body_json_library_dir", text=f"{target_name} JSON 目录")
        paths.prop(scene, "gmi_bundle_template", text="模板目录或文件")
    column = _group(layout, "选择目标")
    column.prop(scene, "gmi_character_filter", text="角色筛选")
    column.operator("gmi.pick_model", text="按角色、名称或编号选择模型", icon="VIEWZOOM")
    column.prop(scene, "gmi_body_resource", text=f"{target_name}资源")
    resource = library.profile_asset(scene)
    if resource:
        column.label(text=library.caption(scene, resource))
        if resource not in library.resources(scene):
            _note(column, "当前网格库中未找到此目标，请核对目录或旧工程参考")
        elif not library.template_for_profile(scene):
            column.label(text="导出前请补齐同名模板", icon="ERROR")
    else:
        _note(column, "打开列表输入角色名或服装名，选择要替换的原版模型")
    _go(layout, "gmi.prepare_target", "从资源库导入目标参照", icon="ARMATURE_DATA")
    _note(layout, "请保留原版参考网格和骨架，用于取色、对齐和导出体检")


def draw_model_step(layout, scene, context):
    from . import studio
    obj = _author_object(scene, context)

    column = _group(layout, "要导出的作者网格")
    row = column.row()
    row.alert = obj is None
    row.prop(scene, "gmi_author_object", text="作者模型")
    if _is_hair_package(scene):
        column.prop(scene, "gmi_hairprop_object", text="配套发饰（可选）")
    _note(layout, "选择后，材质、骨架、体检和导出都会固定使用它，不再跟随临时激活对象")

    column = _group(layout, "建模准备清单")
    column.label(text="网格：完成镜像，删除不会导出的头部 / 身体内层与重复面")
    column.label(text="贴图：整理到一套正方形图集，导出用的 UV 必须是活动 UV0")
    column.label(text="绑定：全身对齐参考骨架，Armature 修改器与顶点权重都在作者网格上")
    column.label(text="对象：确认单位和朝向后应用旋转与缩放")

    problems = _model_problems(obj)
    if problems:
        column = _group(layout, "现在能检测到的问题")
        _draw_problems(column, problems)

    _go(layout, "gmi.activate_author_object", "确认并使用这个作者模型",
        icon="MESH_DATA", enabled=obj is not None)
    studio.draw(layout, scene, "MODEL", obj)


def _draw_material_slots(layout, obj, component, list_id, title, empty_hint):
    """一个部件的材质槽列表 + 选中槽的详情。发型和发饰各画一份，互不影响。

    `active_material_index` 是对象自己的属性，所以拿发饰对象画列表不需要动
    `gmi_author_object` —— 那一栏一改，整个第三步的上下文都跟着切过去了。
    """
    column = _group(layout, title)
    if not (obj and obj.type == "MESH" and obj.material_slots):
        row = column.row()
        row.alert = True
        row.label(text=empty_hint, icon="ERROR")
        return
    column.template_list("MATERIAL_UL_matslots", list_id, obj, "material_slots",
                         obj, "active_material_index", rows=5)
    material = obj.active_material
    if material is None:
        row = column.row()
        row.alert = True
        row.label(text="选中的材质槽为空：先指定 Blender 材质", icon="ERROR")
        return
    detail = column.box()
    detail.label(text=material.name)
    detail.prop(material, "gmi_material_class", text="材质类型")
    if component == "hairprop" and material.gmi_alpha_mode == "OPAQUE":
        detail.prop(material,"gmi_prop_segment")
        section = _section(layout,"GMI_prop_section","此段独立贴图（留空沿用发饰图集）")
        if section:
            for key in ("baseColor","packedMask","shadeColor"):
                section.prop(material,"gmi_section_"+key)
    # 发型主体没有透明路线（t0.A 是刘海覆盖率，不是半透明）；发饰可以走自建半透明，
    # 但没有 bdyco 段：原生co 和「co 图集」对它都不存在。
    if component != "hair":
        detail.prop(material, "gmi_alpha_mode", text="渲染方式")
    detail.prop(material, "gmi_material_toon", text="明暗范围")
    if component != "hair" and material.gmi_alpha_mode == "GMI_TRANSPARENT":
        detail.prop(material, "gmi_transparent_alpha")
        detail.prop(material, "gmi_transparent_toon")
        if component == "body":
            detail.prop(material, "gmi_transparent_co_atlas")
    if component == "hairprop" and material.gmi_alpha_mode == "NATIVE_CO":
        row = detail.row()
        row.alert = True
        row.label(text="发饰没有 bdyco 段：请改成不透明或自建半透明", icon="ERROR")


def _draw_hair_texture_step(layout, scene, context):
    """已选择发饰时并排提供两份材质槽和各自的必填图。"""
    obj = _author_object(scene, context)
    prop_obj = getattr(scene, "gmi_hairprop_object", None)
    has_slots = bool(obj and obj.type == "MESH" and obj.material_slots)

    _need(layout, scene, "gmi_base_color_file", text="发型基础颜色（t0）")
    _draw_material_slots(layout, obj, "hair", "GMI_materials", "发型材质槽",
                         "作者模型没有有效材质槽：回到阶段 2 分好材质")
    if prop_obj is not None:
        _need(layout, scene, "gmi_hairprop_base_color_file", text="发饰基础颜色（t0）")
        _draw_material_slots(layout, prop_obj, "hairprop", "GMI_hairprop_materials", "发饰材质槽",
                             "发饰模型没有有效材质槽：回到阶段 2 分好材质")
        _note(layout, "发饰使用独立图集，自动匹配发饰参照")
    else:
        _note(layout, "沿用原发饰。需要替换时在阶段 2 选择配套发饰")
    _note(layout, "发型与发饰描边在导出时自动处理，保留原版着色数据")
    _note(layout, "遮罩和阴影可按材质生成，也可在下方手动指定")
    _go(layout, "gmi.bake_material_maps", "生成游戏材质贴图", icon="NODE_MATERIAL",
        enabled=bool(str(scene.gmi_base_color_file or "").strip()) and has_slots)

    column = _section(layout, "GMI_hair_highlight", "发丝高光与透明度" +
                      (" · 已指定高光" if scene.gmi_hhl else ""))
    if column:
        column.prop(scene, "gmi_hair_use_base_alpha", text="保留发丝透明信息（t0.A）")
        column.prop(scene, "gmi_hhl")
        if scene.gmi_hhl:
            column.prop(scene, "gmi_t1_a_file", text="高光显示范围（t1.A）")
    _manual_maps(layout, scene)
    if prop_obj:
        column = _section(layout, "GMI_prop_maps", "手动指定发饰贴图")
        if column:
            column.prop(scene, "gmi_hairprop_packed_mask_file", text="材质遮罩（t1）")
            column.prop(scene, "gmi_hairprop_shade_color_file", text="阴影颜色（t4）")

    body = _section(layout, "GMI_step3_preview", "在 Blender 里预览游戏材质")
    if body:
        body.operator("gmi.create_body_material_template", text="创建预览材质模板", icon="MATERIAL")

    body = _section(layout, "GMI_generate_material_advanced", "高级：t1 单通道覆盖")
    if body:
        body.prop(scene, "gmi_t1_r_file")
        body.prop(scene, "gmi_t1_g_file")
        body.prop(scene, "gmi_t1_b_file")
        body.prop(scene, "gmi_t1_a_file", text="t1.A HHL / 镜面可见性")
        _note(body, "填四张=整图合成；只填部分=生成后覆盖对应通道。只作用于发型")


def _manual_maps(layout, scene):
    column = _section(layout, "GMI_manual_maps", "手动贴图与生成选项")
    if column:
        column.prop(scene, "gmi_packed_mask_file", text="材质遮罩（t1）")
        column.prop(scene, "gmi_shade_color_file", text="阴影颜色（t4）")
        column.prop(scene, "gmi_neutral_material")
        if not _is_hair_package(scene):
            column.prop(scene, "gmi_skin_calibrate")
        column.prop(scene, "gmi_form_shading")
        if scene.gmi_form_shading:
            column.prop(scene, "gmi_form_strength")


def draw_texture_step(layout, scene, context):
    from . import studio
    if _is_hair_package(scene):
        _draw_hair_texture_step(layout, scene, context)
    else:
        _draw_body_texture_step(layout, scene, context)
    studio.draw(layout, scene, "MATERIAL", _author_object(scene, context))


def _draw_body_texture_step(layout, scene, context):
    from . import operators
    obj = _author_object(scene, context)
    has_slots = bool(obj and obj.type == "MESH" and obj.material_slots)
    needs_co = has_slots and any(
        slot.material and getattr(slot.material, "gmi_alpha_mode", "") == "NATIVE_CO"
        for slot in obj.material_slots)

    _need(layout, scene, "gmi_base_color_file", text="基础颜色（t0）")
    _note(layout, "遮罩和阴影可按材质生成，也可在下方手动指定")
    _draw_material_slots(layout, obj, "body", "GMI_materials", "材质槽",
                         "作者模型没有有效材质槽：回到阶段 2 分好材质")
    if needs_co:
        _need(layout, scene, "gmi_opacity_texture_file", text="原生 co 独立基础颜色")
    column = _group(layout, "身体描边")
    if obj:
        _note(column, "沿用网格逐点 COLOR 和原版切线" if operators.has_native_body_streams(obj)
              else "导出时自动生成描边颜色、宽度和方向")
    _go(layout, "gmi.bake_material_maps", "生成游戏材质贴图", icon="NODE_MATERIAL",
        enabled=bool(str(scene.gmi_base_color_file or "").strip()) and has_slots)
    _manual_maps(layout, scene)

    body = _section(layout, "GMI_step3_co", "原生 co 贴图")
    if body:
        if not needs_co:
            body.prop(scene, "gmi_opacity_texture_file")
        body.prop(scene, "gmi_opacity_packed_mask_file")
        body.prop(scene, "gmi_opacity_shade_color_file")
        _note(body, "只有材质槽设成「原生co」时才需要")

    body = _section(layout, "GMI_step3_preview", "在 Blender 里预览游戏材质")
    if body:
        body.operator("gmi.create_body_material_template", text="创建预览材质模板", icon="MATERIAL")

    body = _section(layout, "GMI_generate_material_advanced", "高级：t1 单通道覆盖")
    if body:
        body.prop(scene, "gmi_t1_r_file")
        body.prop(scene, "gmi_t1_g_file")
        body.prop(scene, "gmi_t1_b_file")
        active_component = _active_component(scene, _author_object(scene, context))
        a_label = (
            "t1.A HHL / 镜面可见性" if active_component == "hair"
            else "t1.A 材质可见性（通常 0）" if active_component == "hairprop"
            else "t1.A AO / 间接光"
        )
        body.prop(scene, "gmi_t1_a_file", text=a_label)
        _note(body, "填四张=整图合成；只填部分=生成后覆盖对应通道")


def draw_rig_step(layout, scene, context):
    from . import operators
    obj = _author_object(scene, context)
    from . import studio
    undecided = [item for item in scene.gmi_bone_map
                 if not getattr(item, "is_group_child", False)
                 and _row_state(item) == "undecided"]

    column = _group(layout, "骨骼处理队列")
    if not scene.gmi_bone_map:
        _note(column, "扫描会先套用已知骨架预设；只把无法自动决定的身体骨和装饰骨列出来")
        op = _go(layout, "gmi.build_bone_map", "扫描源骨骼", icon="VIEWZOOM",
                 enabled=bool(obj and obj.vertex_groups))
        op.only_unmapped = True
    else:
        row = column.row(align=True)
        op = row.operator("gmi.build_bone_map", text="重新扫描待处理", icon="FILE_REFRESH")
        op.only_unmapped = True
        op = row.operator("gmi.build_bone_map", text="列出全部", icon="OUTLINER")
        op.only_unmapped = False
        row.operator("gmi.clear_bone_map", text="重置映射", icon="LOOP_BACK")
        if undecided:
            todo = column.row(align=True)
            todo.alert = True
            todo.label(text=f"{len(undecided)} 组还没决定处理方式", icon="ERROR")
            # 单向进入待处理视图。不能画成可取消的 toggle：取消后的效果与「列出全部」
            # 完全相同，却绕过了那个按钮的重新扫描，用户无法判断自己看到的是新结果还是旧列表。
            # 退出待处理视图统一走上面的「列出全部」。
            if not scene.gmi_bone_map_only_undecided:
                op = todo.operator("wm.context_set_boolean", text="只看这些")
                op.data_path = "scene.gmi_bone_map_only_undecided"
                op.value = True
            else:
                todo.label(text="当前仅显示待处理")
        column.template_list("GMI_UL_bone_map", "GMI_bones", scene, "gmi_bone_map",
                             scene, "gmi_bone_map_index", rows=7)

        index = min(max(scene.gmi_bone_map_index, 0), len(scene.gmi_bone_map) - 1)
        item = scene.gmi_bone_map[index]
        detail = _group(layout, "选中骨组的处理方式")
        members = _row_bones(item)
        header = detail.row(align=True)
        is_child = bool(getattr(item, "is_group_child", False))
        parent = operators._group_parent(scene, item) if is_child else None
        if is_child and parent is not None:
            override = operators._override_active({
                "target": item.target,
                "strategy": item.strategy,
                "category": item.swing_category,
                "swing_anchor": item.swing_anchor,
            })
            header.label(text=f"↳ {item.source}（{'单独设置' if override else '继承整组'}）")
            if override:
                reset = header.operator(
                    "gmi.reset_bone_member_override", text="恢复跟随整组", icon="LOOP_BACK")
                reset.index = index
            else:
                _note(detail, "当前只是选中查看，没有修改映射。实际改下面任一字段后，"
                              "这根骨才使用单独设置；保持空白 / 自动就继续继承父组。")
            parent_target = parent.target.strip()
            parent_summary = (f"映射到 {parent_target}" if parent_target
                              else f"装饰处理：{parent.strategy}")
            _note(detail, f"父组当前设置：{parent_summary}")
        else:
            header.label(text=(item.group_label or item.source) +
                         (f"（整组 {len(members)} 根）" if len(members) > 1 else ""))
        problem = _bone_problem(item, scene)
        if problem:
            _draw_problems(detail, [problem])
        auto = item.auto_target.strip()
        row = detail.row()
        row.enabled = False
        origin = "" if item.target else item.origin      # 填了覆盖就不必再说自动判定的来路
        row.label(text=f"自动判定：{auto or '（无，需要你指定）'}"
                       + ("　来自预设" if origin == "preset"
                          else "　按手腕与指链识别" if origin == "finger_chain"
                          else "　按骨架结构推断（骨名不认识）" if origin == "topology"
                          else "　按位置匹配" if auto and not item.target else ""))
        if origin == "finger_chain":
            _note(detail, "这根骨沿父链归属于已识别的左手 / 右手，并由指型与节号匹配目标指骨。")
        if origin == "topology":
            _note(detail, "这一行的骨名不在已知骨架预设里，目标骨是按骨架形状推出来的——"
                          "请核对一遍，不对就在下面填覆盖")
        detail.prop_search(item, "target", scene, "gmi_bone_targets",
                           text="单独覆盖为" if is_child else "覆盖为")
        if item.target:
            _note(detail, "手填的覆盖压过自动判定，装饰处理选项已隐藏；点右边 ✕ 回到自动判定")
        else:
            _note(detail, ("选择非自动值后只覆盖这根子骨；自动 = 继续继承父组"
                           if is_child else "不属于身体骨时，在下面选择一种装饰骨处理"))
            detail.prop(item, "strategy", text="单独装饰处理" if is_child else "装饰处理")
            if item.strategy in {"integrate", "native_driver"}:
                detail.prop(item, "swing_category", text="部件类型")
            if item.strategy == "integrate":
                detail.prop(item, "swing_anchor")
        row = detail.row(align=True)
        inspect = row.operator(
            "gmi.show_bone_weights", text="查看这根权重" if is_child else "查看这组权重",
            icon="BRUSH_DATA")
        inspect.source = item.source

        _go(layout, "gmi.report_rig_alignment", "量对齐与跨关节权重带", icon="DRIVER_DISTANCE")
        draw_rig_report(layout, scene, context, show_action=False)

    studio.draw(layout, scene, "RIG", obj)
    body = _section(layout, "GMI_rig_repairs", "手动烘焙静止形变")
    if body:
        row = body.row(align=True)
        row.operator("gmi.bake_rest_offset", text="烘焙静止形变", icon="RENDER_STILL")
        revert = row.operator("gmi.bake_rest_offset", text="回退烘焙", icon="LOOP_BACK")
        revert.revert = True
        _note(body, "烘焙会改网格坐标，但会把原坐标存在对象上供回退")

    body = _section(layout, "GMI_rig_files", "高级 / 映射文件与骨架预设")
    if body:
        body.prop(scene, "gmi_source_rig")
        body.prop(scene, "gmi_bone_remap_file")
        body.prop(scene, "gmi_physics_override_file")
        row = body.row(align=True)
        row.operator("gmi.save_bone_map", text="存为 JSON", icon="FILE_TICK")
        row.operator("gmi.load_bone_map", text="从 JSON 读入", icon="IMPORT")
        _note(body, "外部 JSON 与上面的处理队列等价；队列里手动填写的内容优先")


def draw_export_step(layout, scene, context):
    obj = _author_object(scene, context)
    has_bundle_weights = bool(obj and obj.vertex_groups)
    if obj and obj.get("gmi_native_profiles"):
        layout.operator("gmi.studio",text="检查摇物约束、碰撞与权重",icon="VIEWZOOM").action="REVIEW"
    problems = list(_export_issues(scene, context))

    column = _group(layout, "模组信息")
    _need(column, scene, "gmi_package_id")
    column.prop(scene, "gmi_package_name")
    column.prop(scene, "gmi_author")

    column = _group(layout, "成品位置与模板")
    _need(column, scene, "gmi_output_dir")
    template = library.template_for_profile(scene)
    if template and template.name == f"template_{library.profile_asset(scene)}.bundle":
        _note(column, f"模板已匹配 · {template.stem.removeprefix('template_mdl_chr_')}")
    elif template:
        _note(column, f"手动模板 · {template.name}")
    elif target := library.profile_asset(scene):
        if not target.endswith("_" + scene.gmi_component_id):
            column.label(text="资源类型与制作目标不同，请核对阶段 1", icon="ERROR")
            column.operator("gmi.fix_issue", text="前往 1 · 目标与参照").stage = "TARGET"
        elif scene.gmi_bundle_template:
            column.label(text="目录中找不到目标模板，请核对路径", icon="ERROR")
            column.operator("gmi.fix_issue", text="前往 1 · 资源库").stage = "TARGET"
    if not template or not scene.gmi_resource_root or (scene.gmi_bundle_template and
                                                       library.path(scene.gmi_bundle_template).is_file()):
        column.prop(scene, "gmi_bundle_template", text="模板目录或文件")
    else:
        _note(column, "如需更换模板，请在阶段 1 手动指定")
    if _is_hair_package(scene):
        column.prop(scene, "gmi_hairprop_object")
    from . import operators
    vendored = operators.vendored_unitypy()
    if not vendored:
        column.prop(scene, "gmi_bundle_python")
    if scene.gmi_output_dir and scene.gmi_package_id:
        _note(layout, f"成品将写入：{scene.gmi_package_id} / {scene.gmi_package_id}.bundle")

    column = _group(layout, "导出前检查")
    if problems:
        by_stage = {}
        for stage, message, index in problems:
            by_stage.setdefault((stage, index), []).append(message)
        for (stage, index), messages in by_stage.items():
            _draw_problems(column, messages)
            if stage != "EXPORT":
                op = column.operator("gmi.fix_issue", text="前往 " + _STAGE_INFO[stage][0], icon="FORWARD")
                op.stage, op.index = stage, index
    else:
        _note(column, "导出时将继续检查骨架、权重和模板")

    row = layout.row()
    row.scale_y = 2.0
    row.enabled = not problems
    op = row.operator("gmi.export_bundle_source", text="导出并打包 bundle", icon="PACKAGE")
    op.also_patch = True

    body = _section(layout, "GMI_export_source_only", "只导出 bundle 源（诊断）")
    if body:
        row = body.row()
        row.enabled = has_bundle_weights
        row.operator("gmi.export_bundle_source", text="导出 bundle 源", icon="PACKAGE")
        if vendored:
            _note(body, f"已内置打包器（UnityPy {vendored}），正常制作不需要外部 Python")

    body = _section(layout, "GMI_export_risk", "高级 / 风险放行")
    if body:
        body.prop(scene, "gmi_allow_undecided")
        body.prop(scene, "gmi_unmapped_bone_fallback")
        _note(body, "风险放行只用于定位问题；成品应回阶段 4 把每组骨处理清楚")


def _row_bones(item):
    members = [name for name in str(item.members or "").split("\n") if name]
    return members or ([item.source] if item.source else [])


def _row_effective_target(item):
    """这一行**实际生效**的目标骨：作者覆盖优先，没覆盖就用扫描时算出的自动判定。
    面板判档必须用它 —— 只看覆盖的话，自动判定已经给出结果的行会全被标成「未决定」。
    """
    manual = item.target.strip()
    automatic = item.auto_target.strip()
    if manual:
        return manual
    return "" if automatic == "逐骨不同" else automatic


def _row_state(item):
    from . import operators
    return operators._row_state(item)


def draw_rig_report(layout, scene, context=None, show_action=True):
    """P2 的尺子：逐骨关节位置差 / 静止朝向差 + 跨关节权重带。作者自查不到朝向,所以必须逐骨报。"""
    raw = scene.gmi_rig_report
    box = _section(layout, "GMI_rig_report", "对齐体检结果（只读）", closed=not bool(raw))
    if box is None:
        return
    if show_action:
        _go(box, "gmi.report_rig_alignment", "量对齐与跨关节权重带", icon="DRIVER_DISTANCE")
    if not raw:
        _note(box, "朝向差静止截图看不出来：转身之后手臂会转到身后、手指拉成面条")
        return
    try:
        data = json.loads(raw)
    except ValueError:
        return
    icons = {"yellow": "ERROR", "red": "CANCEL"}
    # 左右反了要排在逐骨清单**前面**：底下那串 175~177° 全是它的症状，先看到清单的作者
    # 会跑去逐骨摆朝向，摆的是错的东西。
    mirrored = data.get("mirrored") or []
    if mirrored:
        box.label(text=f"左右装反 {len(mirrored)} 对："
                       + "、".join(f"{pair[0]}/{pair[1]}" for pair in mirrored[:4])
                       + "　→ 先沿 X 镜像整副模型，别逐骨摆朝向", icon="CANCEL")
    rows = data.get("alignment") or []
    bad = [row for row in rows if row.get("grade") != "green"]
    box.label(text=f"逐骨对齐：量了 {data.get('measured', 0)} 根，"
                   f"{len(bad)} 根不合格（朝向 {core.ORIENTATION_WARN_DEG:.0f}° 黄 / "
                   f"{core.ORIENTATION_FAIL_DEG:.0f}° 红；位置最高判黄）")
    for row in bad[:8]:
        box.label(text=f"{row['bone']}   朝向 {core.format_degrees(row.get('deg'))}"
                       f"（对 {row.get('child') or '-'}）   位置 {row['mm']:.1f}mm",
                  icon=icons.get(row.get("grade"), "ERROR"))
    if len(bad) > 8:
        box.label(text=f"…还有 {len(bad) - 8} 根，看操作日志", icon="INFO")
    if not rows:
        box.label(text="没有可量的 direct 映射骨：先在骨骼映射表里指定身体骨", icon="ERROR")
    states = data.get("states") or {}
    if states:
        total = sum(states.values()) or 1.0
        box.label(text="权重去处：" + "  ".join(
            f"{core.ROW_STATE_LABELS.get(state, state)} {mass / total:.0%}"
            for state, mass in sorted(states.items(), key=lambda item: -item[1])))
        if states.get("undecided"):
            box.label(text="「未决定」= 这些骨还没有目标骨也没选策略，导出会被拦下",
                      icon="ERROR")
    collapsed = data.get("collapsed") or []
    if collapsed:
        box.label(text=f"节数不同、被塌进同一根目标骨的链 {len(collapsed)} 处"
                       "（塌是安全的，塌错是「有值但错」，闸门抓不到——请人眼核一下）",
                  icon="ERROR")
        for row in collapsed[:5]:
            box.label(text=f"  {row['target']} ← {'、'.join(row['sources'][:4])}"
                           f"（{row['mass']:.1f}% 权重）")
    bands = data.get("bands") or []
    if bands:
        box.label(text=f"跨关节权重带（基线：{data.get('baseline', '')}）——"
                       "唯一能预判「肩膀会不会崩」的数字")
        for band in bands:
            box.label(text=f"{band['joint']}   {band['share']:.1%}   "
                           f"（原版 {band['vanilla']:.1%}）",
                      icon=icons.get(band.get("grade"), "DOT"))
        box.label(text="肩明显低于原版 = A→T 之后肩膀会崩；只能在 Blender 里补权重", icon="INFO")


class GMI_PT_main(Panel):
    bl_label = "GakumasMI 工具"
    bl_idname = "GMI_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GakumasMI"

    def draw_header(self, context):
        from . import bl_info
        self.layout.label(text="v%d.%d.%d" % bl_info["version"])

    def draw(self, context):
        scene = context.scene
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        workflow = layout.box()
        workflow.prop(scene, "gmi_component_id", text="当前制作目标")
        if _is_hair_package(scene):
            _note(workflow, "发型与可选发饰会在同一个包里导出")

        navigation = layout.row(align=True)
        navigation.scale_y = 1.25
        navigation.prop(scene, "gmi_workflow_stage", expand=True)
        stage = scene.gmi_workflow_stage
        _draw_stage_header(layout, scene, context, stage)
        if stage == "TARGET":
            draw_profile_step(layout, scene)
        elif stage == "MODEL":
            draw_model_step(layout, scene, context)
        elif stage == "MATERIAL":
            draw_texture_step(layout, scene, context)
        elif stage == "RIG":
            draw_rig_step(layout, scene, context)
        else:
            draw_export_step(layout, scene, context)


_MASS_WIDTH = 2.2


class GMI_UL_bone_map(bpy.types.UIList):
    """一行 = 一组结构上同类的源骨（锚点 + 链 + 链长）。左边代表骨名 + 组内根数 + 权重占比。"""

    def filter_items(self, context, data, propname):
        """「只看未决定」过滤：未决定的组通常散在几十行里，靠搜索框手打骨名找不现实。"""
        items = getattr(data, propname)
        flags = [self.bitflag_filter_item] * len(items)
        parents = {item.group_id: item for item in items
                   if not getattr(item, "is_group_child", False) and item.group_id}
        if getattr(context.scene, "gmi_bone_map_only_undecided", False):
            for index, item in enumerate(items):
                parent = parents.get(item.parent_group_id) if getattr(
                    item, "is_group_child", False) else item
                if parent is None or _row_state(parent) != "undecided":
                    flags[index] = 0
        for index, item in enumerate(items):
            if getattr(item, "is_group_child", False):
                parent = parents.get(item.parent_group_id)
                if parent is None or not parent.expanded:
                    flags[index] = 0
        if self.filter_name:
            needle = self.filter_name.lower()
            for index, item in enumerate(items):
                if (needle not in item.source.lower()
                        and needle not in (item.group_label or "").lower()
                        and needle not in (item.members or "").lower()):
                    flags[index] = 0
        return flags, []

    def draw_item(self, context, layout, data, item, icon, active_data, active_prop, index):
        row = layout.row(align=True)
        members = _row_bones(item)
        is_child = bool(getattr(item, "is_group_child", False))
        if is_child:
            from . import operators
            parent = operators._group_parent(context.scene, item)
            decision = (operators._row_member_decisions(parent).get(item.source)
                        if parent is not None else None) or {}
            state = core.row_state(
                decision.get("target") or decision.get("auto_target") or "",
                decision.get("strategy") or "auto")
        else:
            state = _row_state(item)
        problem = _bone_problem(item, context.scene)
        if len(members) > 1 and not is_child:
            toggle = row.operator(
                "gmi.toggle_bone_group", text="",
                icon="TRIA_DOWN" if item.expanded else "TRIA_RIGHT", emboss=False)
            toggle.index = index
        if is_child:
            override = operators._override_active({
                "target": item.target, "strategy": item.strategy,
                "category": item.swing_category, "swing_anchor": item.swing_anchor})
            label = f"    ↳ {item.source}" + ("  [单独]" if override else "")
        else:
            label = (item.group_label or item.source) + (
                f"  +{len(members) - 1}" if len(members) > 1 else "")
        row.alert = bool(problem)
        row.label(text=label, icon=_STATE_ICONS.get(state, "NONE") if problem else "NONE")
        if problem:
            row.label(text="未决定" if state == "undecided" else "异常")
        mass = row.row()
        mass.ui_units_x = _MASS_WIDTH
        mass.alignment = "RIGHT"
        mass.label(text=f"{item.mass:.0f}%" if item.mass >= 0.5 else "")


CLASSES = (
    GMI_OT_fix_issue,
    GMI_UL_bone_map,
    GMI_PT_main,
)
