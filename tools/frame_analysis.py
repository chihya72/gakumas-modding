"""Developer-only frame inspection. No Blender or installed add-on required."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import struct
import textwrap
import math
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "authoring_core", Path(__file__).resolve().parents[1] / "gakumas_mi" / "core.py")
_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_core)
load_json = _core.load_json
component_mesh_name = _core.component_mesh_name
component_by_id = _core.component_by_id
_mesh_summary = _core._mesh_summary
build_bone_name_hierarchy_template = _core.build_bone_name_hierarchy_template
_synthesize_skeleton_from_mesh = _core._synthesize_skeleton_from_mesh
inverse_skin_config = _core.inverse_skin_config
scan_body_json_library = _core.scan_body_json_library
summarize_bind_mesh = _core.summarize_bind_mesh
_parse_body_target = _core._parse_body_target
_group = _core._group
_write_json = _core._write_json
flip_winding = _core.flip_winding

def load_profile_set(profile_dir):
    root = Path(profile_dir)
    required = ("profile.json", "drawcall_map.json", "texture_map.json")
    missing = [name for name in required if not (root / name).is_file()]
    if missing:
        raise ValueError(f"Profile is missing: {', '.join(missing)}")
    return {
        "root": root,
        "profile": load_json(root / "profile.json"),
        "drawcalls": load_json(root / "drawcall_map.json"),
        "textures": load_json(root / "texture_map.json"),
    }


def _capture_timestamp_from_name(name):
    match = re.search(r"FrameAnalysis-(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})(\d{2})", name)
    if not match:
        return None
    year, month, day, hour, minute, second = match.groups()
    return f"{year}-{month}-{day}T{hour}:{minute}:{second}+08:00"


def _resource_key_pattern(binding, resource_hash):
    return re.compile(rf"(?:^|[-_]){re.escape(binding)}={re.escape(resource_hash)}(?:[-_.]|$)", re.I)


def _resource_files(capture_dir, binding, resource_hash, suffix=None):
    capture = Path(capture_dir)
    if not resource_hash:
        return []
    pattern = _resource_key_pattern(binding, resource_hash)
    files = []
    for path in capture.rglob("*"):
        if not path.is_file():
            continue
        if suffix and path.suffix.lower() != suffix.lower():
            continue
        if pattern.search(path.name):
            files.append(path)
    return sorted(files)


def _resource_files_by_draw(capture_dir, draw, binding, suffix=None):
    capture = Path(capture_dir)
    files = []
    for path in capture.glob(f"{int(draw):06d}-{binding}*"):
        if not path.is_file():
            continue
        if suffix and path.suffix.lower() != suffix.lower():
            continue
        files.append(path)
    return sorted(files)


def _capture_resource_entry(capture_dir, binding, resource_hash, suffix=None, fallback_draws=None):
    matches = _resource_files(capture_dir, binding, resource_hash, suffix)
    fallback_matches = []
    if not matches:
        for draw in fallback_draws or []:
            fallback_matches.extend(_resource_files_by_draw(capture_dir, draw, binding, suffix))
        fallback_matches = sorted(set(fallback_matches))
    all_matches = matches or fallback_matches
    return {
        "binding": binding,
        "hash": resource_hash,
        "files": [path.name for path in all_matches[:16]],
        "matchCount": len(all_matches),
        "matchMode": "hash" if matches else ("drawNumberFallback" if fallback_matches else "none"),
        "missing": len(all_matches) == 0,
    }


def inspect_frame_dump_for_profile(profile_dir, capture_dir):
    """Inspect whether a 3DMigoto FrameAnalysis directory contains a Profile's resources."""
    profile_set = load_profile_set(profile_dir)
    root = profile_set["root"]
    profile = profile_set["profile"]
    texture_map = profile_set["textures"]
    drawcalls = profile_set["drawcalls"]
    capture = Path(capture_dir)
    if not capture.is_dir():
        raise FileNotFoundError(f"FrameAnalysis 目录不存在：{capture}")

    files = [path for path in capture.rglob("*") if path.is_file()]
    report = {
        "profile": profile.get("id"),
        "captureDir": str(capture),
        "timestamp": _capture_timestamp_from_name(capture.name),
        "fileCount": len(files),
        "bytes": sum(path.stat().st_size for path in files),
        "components": {},
        "textures": {},
        "missing": [],
    }

    for component in profile.get("components", []):
        component_id = component.get("id", "unknown")
        draw_component = drawcalls.get("components", {}).get(component_id, {})
        fallback_draws_by_binding = {}
        for pass_data in draw_component.get("passBindings", {}).values():
            draw = pass_data.get("draw")
            streams = pass_data.get("streams", {})
            if draw is None:
                continue
            for binding in ("ib", "vb0", "vb1", "vb2", "vb3"):
                if binding in streams:
                    fallback_draws_by_binding.setdefault(binding, []).append(draw)
        entries = {}
        bindings = [
            ("ib", component.get("ibHash"), ".buf"),
            ("vb0", component.get("vbHashes", {}).get("positionNormalTangent"), ".buf"),
            ("vb1", component.get("vbHashes", {}).get("colorUv"), ".buf"),
        ]
        for binding, resource_hash, suffix in bindings:
            if not resource_hash:
                continue
            entry = _capture_resource_entry(
                capture, binding, resource_hash, suffix,
                fallback_draws=fallback_draws_by_binding.get(binding),
            )
            entries[binding] = entry
            if entry["missing"]:
                report["missing"].append(f"{component_id}.{binding}={resource_hash}")
        report["components"][component_id] = entries

    for texture_key, texture in texture_map.get("textures", {}).items():
        slot = texture.get("slot")
        resource_hash = texture.get("hash")
        if not slot or not resource_hash:
            continue
        entry = _capture_resource_entry(capture, slot, resource_hash)
        entry["pixelShader"] = texture.get("pixelShader")
        report["textures"][texture_key] = entry
        if entry["missing"]:
            report["missing"].append(f"{texture_key}.{slot}={resource_hash}")

    report["ok"] = not report["missing"]
    report["reportFile"] = str(root / "profile-capture-update-report.json")
    return report


def update_profile_capture_from_frame_dump(profile_dir, capture_dir):
    """Update profile.json capture metadata after validating a FrameAnalysis directory."""
    profile_set = load_profile_set(profile_dir)
    root = profile_set["root"]
    profile = profile_set["profile"]
    capture = Path(capture_dir)
    report = inspect_frame_dump_for_profile(root, capture)

    capture_block = profile.setdefault("capture", {})
    capture_block["directory"] = str(capture)
    if report.get("timestamp"):
        capture_block["timestamp"] = report["timestamp"]
    capture_block["files"] = report["fileCount"]
    capture_block["bytes"] = report["bytes"]
    stable = capture_block.setdefault("stableSignatureCaptures", [])
    capture_text = str(capture)
    if capture_text not in stable:
        stable.append(capture_text)

    _write_json(root / "profile.json", profile)
    _write_json(root / "profile-capture-update-report.json", report)
    return report


_FRAME_RESOURCE_RE = re.compile(
    r"^(?P<draw>\d{6})-"
    r"(?P<binding>ib|vb\d+|(?:vs|ps)-t\d+)"
    r"(?:=(?P<hash>[0-9a-fA-F]+))?"
    r"(?:-vs=(?P<vs>[0-9a-fA-F]+))?"
    r"(?:-ps=(?P<ps>[0-9a-fA-F]+))?"
    r"\.(?P<ext>buf|dsc|dds|png|jpg|jpeg)$",
    re.I,
)


def _parse_descriptor(path):
    data = {}
    if not path or not Path(path).is_file():
        return data
    for line in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines():
        for key, raw_value in re.findall(r"([A-Za-z_]+)=((?:\"[^\"]*\")|\S+)", line):
            value = raw_value.strip('"')
            if value.lstrip("-").isdigit():
                value = int(value)
            data[key] = value
    return data


def _scan_frame_resources(capture_dir):
    resources = {}
    capture = Path(capture_dir)
    for path in capture.rglob("*"):
        if not path.is_file():
            continue
        match = _FRAME_RESOURCE_RE.match(path.name)
        if not match:
            continue
        info = match.groupdict()
        draw = int(info["draw"])
        binding = info["binding"].lower()
        entry = resources.setdefault((draw, binding), {
            "draw": draw,
            "binding": binding,
            "hash": None,
            "vs": None,
            "ps": None,
            "buf": None,
            "dsc": None,
            "texture": None,
            "byteWidth": None,
        })
        if info.get("hash"):
            entry["hash"] = info["hash"].lower()
        if info.get("vs"):
            entry["vs"] = info["vs"].lower()
        if info.get("ps"):
            entry["ps"] = info["ps"].lower()
        ext = info["ext"].lower()
        if ext == "buf":
            entry["buf"] = path
        elif ext == "dsc":
            entry["dsc"] = path
        else:
            entry["texture"] = path
    for entry in resources.values():
        desc = _parse_descriptor(entry.get("dsc"))
        byte_width = desc.get("byte_width")
        if byte_width is None and entry.get("buf") and entry["buf"].is_file():
            byte_width = entry["buf"].stat().st_size
        entry["descriptor"] = desc
        entry["byteWidth"] = byte_width
    return resources


def _parse_frame_log(capture_dir):
    log = Path(capture_dir) / "log.txt"
    if not log.is_file():
        return {}
    current = {"vs": None, "ps": None, "ibHash": None}
    draws = {}
    line_re = re.compile(r"^(?P<draw>\d{6})\s+(?P<body>.*)$")
    draw_re = re.compile(
        r"DrawIndexed(?:Instanced)?\(IndexCountPerInstance:(?P<indices>\d+),\s*"
        r"InstanceCount:(?P<instances>\d+),\s*StartIndexLocation:(?P<start>-?\d+),\s*"
        r"BaseVertexLocation:(?P<base>-?\d+),\s*StartInstanceLocation:(?P<start_instance>-?\d+)\)"
    )
    for line in log.read_text(encoding="utf-8", errors="ignore").splitlines():
        match = line_re.match(line)
        if not match:
            continue
        draw = int(match.group("draw"))
        body = match.group("body")
        if "VSSetShader" in body:
            shader = re.search(r"hash=([0-9a-fA-F]+)", body)
            if shader:
                current["vs"] = shader.group(1).lower()
        elif "PSSetShader" in body:
            shader = re.search(r"hash=([0-9a-fA-F]+)", body)
            if shader:
                current["ps"] = shader.group(1).lower()
        elif "IASetIndexBuffer" in body:
            ib_hash = re.search(r"hash=([0-9a-fA-F]+)", body)
            if ib_hash:
                current["ibHash"] = ib_hash.group(1).lower()
        elif "DrawIndexed" in body:
            draw_match = draw_re.search(body)
            if draw_match:
                draws[draw] = {
                    "draw": draw,
                    "vs": current["vs"],
                    "ps": current["ps"],
                    "ibHash": current["ibHash"],
                    "indexCount": int(draw_match.group("indices")),
                    "instanceCount": int(draw_match.group("instances")),
                    "startIndex": int(draw_match.group("start")),
                    "baseVertex": int(draw_match.group("base")),
                    "startInstance": int(draw_match.group("start_instance")),
                }
    return draws


def _infer_vertex_stream_layout(vb0_bytes, vb1_bytes):
    primary = (40, 12)
    if vb0_bytes and vb1_bytes and vb0_bytes % primary[0] == 0:
        vertices = vb0_bytes // primary[0]
        if vertices > 0 and vb1_bytes == vertices * primary[1]:
            return {
                "positionNormalTangentStride": primary[0],
                "colorUvStride": primary[1],
                "vertices": vertices,
                "confidence": "known-gakumas-body-layout",
            }
    for vb0_stride in (40, 48, 44, 36, 32):
        if not vb0_bytes or vb0_bytes % vb0_stride:
            continue
        vertices = vb0_bytes // vb0_stride
        for vb1_stride in (12, 16, 20, 24, 28, 32):
            if vb1_bytes == vertices * vb1_stride:
                return {
                    "positionNormalTangentStride": vb0_stride,
                    "colorUvStride": vb1_stride,
                    "vertices": vertices,
                    "confidence": "inferred-by-matching-byte-width",
                }
    if vb0_bytes and vb0_bytes % 40 == 0:
        return {
            "positionNormalTangentStride": 40,
            "colorUvStride": 12,
            "vertices": vb0_bytes // 40,
            "confidence": "partial-vb0-only-assumption",
        }
    return None


def _component_resource_files(resources, draw):
    files = {}
    for binding in ("ib", "vb0", "vb1"):
        entry = resources.get((draw, binding))
        if entry and entry.get("buf"):
            files[binding] = entry["buf"].name
    return files


def _build_frame_candidates(resources, draw_records):
    candidates = []
    for draw, record in draw_records.items():
        ib = resources.get((draw, "ib"))
        vb0 = resources.get((draw, "vb0"))
        vb1 = resources.get((draw, "vb1"))
        if not (ib and vb0):
            continue
        layout = _infer_vertex_stream_layout(vb0.get("byteWidth"), (vb1 or {}).get("byteWidth"))
        if not layout:
            continue
        ib_indices = int((ib.get("byteWidth") or 0) // 2)
        draw_indices = int(record.get("indexCount") or ib_indices)
        score = 0.0
        reasons = []
        if ib and vb0 and vb1:
            score += 50
            reasons.append("ib/vb0/vb1 同 draw 齐全")
        if layout["positionNormalTangentStride"] == 40 and layout["colorUvStride"] == 12:
            score += 30
            reasons.append("符合 Gakumas Body 常见 40+12 双 VB 布局")
        score += min(draw_indices / 1000.0, 120)
        score += min(layout["vertices"] / 1000.0, 80)
        if record.get("instanceCount") == 1:
            score += 5
        candidates.append({
            "draw": draw,
            "score": round(score, 3),
            "reasons": reasons,
            "vs": record.get("vs") or (vb0 or {}).get("vs"),
            "ps": record.get("ps") or (vb0 or {}).get("ps"),
            "ibHash": (ib or {}).get("hash") or record.get("ibHash"),
            "vbHashes": {
                "positionNormalTangent": (vb0 or {}).get("hash"),
                "colorUv": (vb1 or {}).get("hash"),
            },
            "resourceFiles": _component_resource_files(resources, draw),
            "vertices": int(layout["vertices"]),
            "indices": draw_indices,
            "ibByteWidth": ib.get("byteWidth"),
            "vb0ByteWidth": vb0.get("byteWidth"),
            "vb1ByteWidth": (vb1 or {}).get("byteWidth"),
            "textureBindingCount": sum(
                1
                for (resource_draw, binding), entry in resources.items()
                if resource_draw == draw and binding.startswith("ps-t")
                and (entry.get("texture") or entry.get("dsc"))
            ),
            "layout": layout,
            "drawCall": record,
        })
    repeat_counts = {}
    for candidate in candidates:
        key = (candidate.get("ibHash"), candidate["indices"], candidate["vertices"])
        repeat_counts[key] = repeat_counts.get(key, 0) + 1
    for candidate in candidates:
        key = (candidate.get("ibHash"), candidate["indices"], candidate["vertices"])
        repeats = repeat_counts.get(key, 1)
        candidate["score"] = round(candidate["score"] + repeats * 8, 3)
        if repeats > 1:
            candidate["reasons"].append(f"同一资源组在 {repeats} 个 pass 中重复出现")
    return sorted(candidates, key=lambda item: (item["score"], item["indices"], item["draw"]), reverse=True)


def _select_main_candidate(candidates, requested_draw=None, expected_vertex_count=None,
                           expected_vertex_counts=None):
    if not candidates:
        raise ValueError("抓帧中没有找到可作为 Body 的 IB/VB0/VB1 候选")
    if requested_draw is not None:
        for candidate in candidates:
            if candidate["draw"] == int(requested_draw):
                return candidate
        raise ValueError(f"指定 Draw {int(requested_draw):06d} 没有可用 Body 候选")
    complete = [
        item for item in candidates
        if item.get("vb1ByteWidth") and item["vertices"] >= 1000
    ]
    # Tiny repeated helper meshes can outscore the real body by pass count alone.
    # Body draws have both streams; if such candidates exist, choose only among them.
    pool = complete or candidates
    expected_counts = {
        int(value)
        for value in (expected_vertex_counts or [])
        if value
    }
    if expected_vertex_count:
        expected_counts.add(int(expected_vertex_count))
    if expected_counts:
        expected_pool = [
            item for item in pool
            if int(item.get("vertices") or 0) in expected_counts
        ]
        if not expected_pool:
            # 上面那道「≥1000 顶点」是 body 时代的假设：发饰常在 900 上下
            # （hski 的 Geo_HairProp 954 / 872），会被整支砍掉，于是发饰误选成发型本体
            # （实测 16345 顶点的 Geo_Hair）。调用方既然给了确切顶点数，就该在**全部**
            # 候选里找 —— 顶点数是比"够不够大"强得多的判据。
            expected_pool = [
                item for item in candidates
                if int(item.get("vertices") or 0) in expected_counts
                and item.get("vb1ByteWidth")
            ]
        if expected_pool:
            pool = expected_pool
    best = pool[0]
    group = [
        item for item in pool
        if item.get("ibHash") == best.get("ibHash")
        and item["indices"] == best["indices"]
        and item["vertices"] == best["vertices"]
    ]
    surfaces = [i for i in group if i.get("shaderRole") == "surface"]
    if surfaces:
        return max(surfaces,key=lambda i:(i.get("textureBindingCount",0),i["draw"]))
    if len(group) >= 3:
        visible = [item for item in group if int(item.get("textureBindingCount") or 0) > 0]
        if visible:
            return sorted(
                visible,
                key=lambda item: (int(item.get("textureBindingCount") or 0), int(item["draw"])),
            )[-1]
        return sorted(group, key=lambda item: item["draw"])[len(group) // 2]
    return best


def _shader_roles(candidates, capture):
    """Use matching disassembly when present. Never infer an outline from draw order alone."""
    known = {}
    for item in candidates:
        for stage in ("vs","ps"):
            key = item.get(stage)
            if not key or not re.fullmatch(r'[0-9a-fA-F]{16}', key):
                continue
            if (key,stage) not in known:
                filename = f"{key}-{stage}.txt"
                src = next((path.read_text(encoding="utf-8",errors="replace") for path in
                            (capture/filename,capture/"ShaderCache"/filename,capture.parent/"ShaderCache"/filename)
                            if path.is_file()),"")
                role = None
                if stage=="vs" and "15.937500" in src and "0.06666667" in src and re.search(
                        r'// TANGENT\s+0\s+xyzw\s+2\s+NONE\s+float\s+xyz',src):
                    role = "outline_or_aux"
                if stage=="ps" and re.search(r'\bt0\.',src) and re.search(r'\bt1\.',src) and re.search(
                        r'\bt4\.',src) and "sample" in src:
                    role = "surface"
                known[key,stage] = role
            if known[key,stage]:
                item["shaderRole"] = known[key,stage]
                break


def _role_for_group(draw, main_draw, ordered_draws):
    if draw == main_draw:
        return "main"
    if draw < main_draw:
        return "shadow_or_depth"
    if ordered_draws and draw == ordered_draws[-1]:
        return "outline_or_aux"
    return "aux"


def _texture_semantic(slot, bindings=None):
    return {
        "ps-t0": "baseColor",
        "ps-t1": "packedMask",
        "ps-t4": "shadeColor",
        "ps-t5": "ramp",
        "ps-t7": "rampAdd",
    }.get(slot, slot.replace("ps-", ""))


def _same_body_streams(candidate, selected):
    return (
        candidate.get("ibHash") == selected.get("ibHash")
        and candidate["vertices"] == selected["vertices"]
        and candidate.get("vbHashes", {}).get("positionNormalTangent")
        == selected.get("vbHashes", {}).get("positionNormalTangent")
        and candidate.get("vbHashes", {}).get("colorUv")
        == selected.get("vbHashes", {}).get("colorUv")
    )


def _section_texture_slots(resources, draw, component_id, key_prefix):
    slots = []
    textures = {}
    draw_bindings = {
        binding for (resource_draw, binding), entry in resources.items()
        if resource_draw == draw and binding.startswith("ps-t")
    }
    for (resource_draw, binding), entry in sorted(resources.items()):
        if resource_draw != draw or not binding.startswith("ps-t"):
            continue
        semantic = _texture_semantic(binding, draw_bindings)
        texture_key = f"{key_prefix}.{semantic}"
        texture_file = entry.get("texture")
        textures[texture_key] = {
            "slot": binding,
            "semantic": semantic,
            "hash": entry.get("hash") or f"draw:{draw:06d}:{binding}",
            "pixelShader": entry.get("ps"),
            "file": texture_file.name if texture_file else None,
            "descriptor": entry.get("descriptor", {}),
            "component": component_id,
        }
        slots.append({
            "key": texture_key,
            "slot": binding,
            "semantic": semantic,
            "hash": textures[texture_key]["hash"],
        })
    return textures, slots


def extract_profile_from_frame_dump(capture_dir, output_dir, component_id="body",
                                    main_draw=None, expected_vertex_count=None,
                                    expected_vertex_counts=None, body_resource=None):
    """Generate a runtime-only Profile from a 3DMigoto FrameAnalysis directory.

    Frame dumps expose runtime GPU resources, draw calls and texture bindings. They do not
    contain full Unity skeleton names, bind poses or authoring weights, so this profile is
    suitable for object/material discovery and GPU replacement binding, not as an AssetStudio
    skeleton substitute.
    """
    capture = Path(capture_dir)
    if not capture.is_dir():
        raise FileNotFoundError(f"FrameAnalysis 目录不存在：{capture}")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    resources = _scan_frame_resources(capture)
    draw_records = _parse_frame_log(capture)
    if not draw_records:
        # Resource file names still carry draw numbers; synthesize minimal draw records.
        for (draw, binding), entry in resources.items():
            if binding == "ib":
                draw_records.setdefault(draw, {
                    "draw": draw,
                    "vs": entry.get("vs"),
                    "ps": entry.get("ps"),
                    "ibHash": entry.get("hash"),
                    "indexCount": int((entry.get("byteWidth") or 0) // 2),
                    "instanceCount": 1,
                    "startIndex": 0,
                    "baseVertex": 0,
                    "startInstance": 0,
                })
    candidates = _build_frame_candidates(resources, draw_records)
    _shader_roles(candidates,capture)
    selected = _select_main_candidate(
        candidates,
        main_draw if main_draw else None,
        expected_vertex_count=expected_vertex_count,
        expected_vertex_counts=expected_vertex_counts,
    )
    same_group = [
        item for item in candidates
        if item.get("ibHash") == selected.get("ibHash")
        and item["indices"] == selected["indices"]
        and item["vertices"] == selected["vertices"]
    ]
    ordered_draws = sorted(item["draw"] for item in same_group)
    section_group = [
        item for item in candidates
        if _same_body_streams(item, selected)
    ]

    # 同一 body IB 的各段 StartIndexLocation:主体段 + 尾部小段(原版配件)。
    # 生成器据此 match_first_index + drawindexed 主体、skip 尾部,避免叠图/漏出。
    body_ib = selected.get("ibHash")
    main_first_index = int((selected.get("drawCall") or {}).get("startIndex") or 0)
    section_starts = {
        int(rec.get("startIndex") or 0)
        for rec in draw_records.values()
        if rec.get("ibHash") == body_ib
    }
    tail_first_indices = sorted(s for s in section_starts if s != main_first_index)
    section_items = {}
    for item in section_group:
        start = int((item.get("drawCall") or {}).get("startIndex") or 0)
        section_items.setdefault(start, []).append(item)
    material_sections = []
    for section_index, (first_index, items) in enumerate(sorted(section_items.items())):
        representative = sorted(
            items,
            key=lambda value: (
                abs(int(value["draw"]) - int(selected["draw"])),
                int(value["draw"]) > int(selected["draw"]),
                int(value["draw"]),
            ),
        )[0]
        role = "main" if int(first_index) == main_first_index else "secondary"
        section_id = f"{component_id}.section{section_index}"
        material_sections.append({
            "id": section_id,
            "role": role,
            "firstIndex": int(first_index),
            "indexCount": int(representative["indices"]),
            "draws": sorted(int(item["draw"]) for item in items),
            "representativeDraw": int(representative["draw"]),
            "vertexShader": representative.get("vs"),
            "pixelShader": representative.get("ps"),
            "textureKeyPrefix": component_id if role == "main" else section_id,
            "pixelShaders": sorted({item.get("ps") for item in items if item.get("ps")}),
        })

    layout = selected["layout"]
    vb0_hash = selected["vbHashes"].get("positionNormalTangent")
    vb1_hash = selected["vbHashes"].get("colorUv")
    component = {
        "id": component_id,
        "kind": "body",
        "source": "frame-analysis-runtime",
        "confidence": (
            "manual-draw-selected" if main_draw
            else "body-resource-vertex-selected" if expected_vertex_count
            else "auto-selected"
        ),
        "ibHash": selected.get("ibHash") or f"draw:{selected['draw']:06d}:ib",
        "vbHashes": {
            "positionNormalTangent": vb0_hash or f"draw:{selected['draw']:06d}:vb0",
            "colorUv": vb1_hash or f"draw:{selected['draw']:06d}:vb1",
        },
        "resourceFiles": selected["resourceFiles"],
        "vertices": selected["vertices"],
        "indices": selected["indices"],
        "mainFirstIndex": main_first_index,
        "tailFirstIndices": tail_first_indices,
        "materialSections": material_sections,
        "draws": ordered_draws,
        "mainDraw": selected["draw"],
        "hashNotes": {
            "positionNormalTangent": "filename" if vb0_hash else "missing-in-frame-filename; resourceFiles fallback required",
            "colorUv": "filename" if vb1_hash else "missing-in-frame-filename; resourceFiles fallback required",
        },
    }
    profile_id = f"frame-{capture.name}-{component_id}-{component['ibHash']}".replace(":", "-")
    profile = {
        "schemaVersion": 1,
        "id": profile_id,
        "status": "runtime-only-frame-extracted",
        "target": {
            "actorId": "unknown",
            "costumeId": "unknown",
            "bodyResource": body_resource or "unknown",
            "note": "从 FrameAnalysis 推断；骨骼名/BindPose/权重由 Body JSON资源库自动匹配补全。",
        },
        "capture": {
            "directory": str(capture),
            "timestamp": _capture_timestamp_from_name(capture.name),
            "files": len([path for path in capture.rglob("*") if path.is_file()]),
            "bytes": sum(path.stat().st_size for path in capture.rglob("*") if path.is_file()),
            "stableSignatureCaptures": [str(capture)],
        },
        "layout": {
            "topology": "trianglelist",
            "indexFormat": "R16_UINT",
            "positionNormalTangentStride": layout["positionNormalTangentStride"],
            "colorUvStride": layout["colorUvStride"],
            "inference": layout["confidence"],
        },
        "skinning": {
            "drawInput": "CPU-skinned or runtime-skinned final vertex buffer",
            "status": "runtime-only; frame dump does not include complete skeleton names, weights or bind poses",
            "inverseSkin": {
                "meshJson": None,
                "skeletonJson": None,
                "note": "稍后可由插件导入 AssetStudio JSON 作为权重源补全。",
            },
        },
        "components": [component],
    }

    passes = {}
    for item in sorted(same_group, key=lambda value: value["draw"]):
        role = _role_for_group(item["draw"], selected["draw"], ordered_draws)
        if item["draw"] != selected["draw"] and item.get("shaderRole"):
            role = "outline_or_aux" if item["shaderRole"]=="outline_or_aux" else "aux"
        passes[f"draw_{item['draw']:06d}"] = {
            "role": role,
            "draw": item["draw"],
            "vertexShader": item.get("vs"),
            "pixelShader": item.get("ps"),
            "firstIndex": int((item.get("drawCall") or {}).get("startIndex") or 0),
            "indexCount": item["indices"],
            "vertexCount": item["vertices"],
            "streams": {
                "ib": item.get("ibHash") or f"draw:{item['draw']:06d}:ib",
                "vb0": item["vbHashes"].get("positionNormalTangent") or f"draw:{item['draw']:06d}:vb0",
                "vb1": item["vbHashes"].get("colorUv") or f"draw:{item['draw']:06d}:vb1",
            },
            "streamFiles": item["resourceFiles"],
        }
    section_bindings = {}
    for section in material_sections:
        bindings = {}
        for item in sorted(
            section_items.get(int(section["firstIndex"]), []),
            key=lambda value: value["draw"],
        ):
            bindings[f"draw_{item['draw']:06d}"] = {
                "role": section["role"],
                "draw": item["draw"],
                "vertexShader": item.get("vs"),
                "pixelShader": item.get("ps"),
                "firstIndex": int((item.get("drawCall") or {}).get("startIndex") or 0),
                "indexCount": item["indices"],
                "vertexCount": item["vertices"],
                "streams": {
                    "ib": item.get("ibHash") or f"draw:{item['draw']:06d}:ib",
                    "vb0": item["vbHashes"].get("positionNormalTangent") or f"draw:{item['draw']:06d}:vb0",
                    "vb1": item["vbHashes"].get("colorUv") or f"draw:{item['draw']:06d}:vb1",
                },
                "streamFiles": item["resourceFiles"],
            }
        section_bindings[section["id"]] = {
            "role": section["role"],
            "firstIndex": section["firstIndex"],
            "indexCount": section["indexCount"],
            "representativeDraw": section["representativeDraw"],
            "passBindings": bindings,
        }
    drawcall_map = {
        "schemaVersion": 1,
        "capture": str(capture),
        "generatedFrom": capture.name,
        "components": {
            component_id: {
                "mainDraw": selected["draw"],
                "passBindings": passes,
                "sectionBindings": section_bindings,
            }
        },
    }

    textures = {}
    material_slots = []
    material_section_slots = []
    for section in material_sections:
        section_textures, slots = _section_texture_slots(
            resources,
            int(section["representativeDraw"]),
            component_id,
            section["textureKeyPrefix"],
        )
        for key, value in section_textures.items():
            value["pixelShader"] = value.get("pixelShader") or section.get("pixelShader")
            textures[key] = value
        section_entry = dict(section)
        section_entry["textureSlots"] = slots
        material_section_slots.append(section_entry)
        if section["role"] == "main":
            material_slots = slots
    texture_map = {
        "schemaVersion": 1,
        "capture": str(capture),
        "textures": textures,
    }
    material_map = {
        "schemaVersion": 1,
        "materials": {
            component_id: {
                "source": "frame-analysis-runtime",
                "mainDraw": selected["draw"],
                "pixelShader": selected.get("ps"),
                "textureSlots": material_slots,
                "materialSections": material_section_slots,
                "note": "t0/t1/t4 语义按 Gakumas Body 模板命名；未识别槽位保留原 slot。",
            }
        },
    }
    report = {
        "ok": True,
        "captureDir": str(capture),
        "outputDir": str(output),
        "selected": selected,
        "expectedVertexCount": int(expected_vertex_count) if expected_vertex_count else None,
        "expectedVertexCounts": sorted({
            int(value)
            for value in (expected_vertex_counts or [])
            if value
        }),
        "bodyResourceHint": body_resource or None,
        "candidateCount": len(candidates),
        "candidates": candidates[:32],
        "warnings": [
            "这是 runtime-only profile：帧数据不能单独还原完整 Unity 骨架名、权重和 BindPose。",
            "若 VB 文件名没有 hash，已写入 resourceFiles 作为读取兜底。",
        ],
    }

    _write_json(output / "profile.json", profile)
    _write_json(output / "drawcall_map.json", drawcall_map)
    _write_json(output / "texture_map.json", texture_map)
    _write_json(output / "material_map.json", material_map)
    _write_json(output / "extraction-report.json", report)
    return report


def body_json_vertex_hints(json_dir, body_resource, mesh_name="Geo_Body"):
    """Return candidate vertex counts from the body library for a user hint.

    A full body name should resolve to one exact mesh. A short actor code such as
    "shro" intentionally resolves to all matching bodies so frame extraction can
    choose the matching runtime draw before the later AssetStudio completion step.
    """
    body_resource = (body_resource or "").strip()
    if not body_resource or body_resource == "unknown":
        return {
            "bodyResource": body_resource,
            "entries": [],
            "vertexCounts": [],
            "exact": None,
        }
    entries = scan_body_json_library(json_dir, name_filter=body_resource, mesh_name=mesh_name)
    exact = [entry for entry in entries if entry["body"] == body_resource]
    pool = exact if len(exact) == 1 else entries
    return {
        "bodyResource": body_resource,
        "entries": [dict(entry) for entry in pool],
        "vertexCounts": sorted({int(entry["vertexCount"]) for entry in pool}),
        "exact": dict(exact[0]) if len(exact) == 1 else None,
    }


def _capture_vertex_counts(capture_dir):
    """Vertex counts of every drawable candidate in a FrameAnalysis dir."""
    capture = Path(capture_dir)
    if not capture.is_dir():
        return set()
    candidates = _build_frame_candidates(_scan_frame_resources(capture), _parse_frame_log(capture))
    return {int(item["vertices"]) for item in candidates if item.get("vertices")}


def _disambiguate_hair_by_hairprop(profile, pool):
    """Pick the hair candidate whose bundle's Geo_HairProp is drawn in the same
    capture. A shared base hair (same verts/indices) is bound to different
    skeletons per bundle → different inverse operator, so the paired hairprop
    (the crown/accessory the user captured) is the discriminant. Returns one
    entry, or None if it can't be uniquely resolved."""
    capture_dir = (profile.get("capture") or {}).get("directory") or ""
    if not capture_dir:
        return None
    present = _capture_vertex_counts(capture_dir)
    if not present:
        return None
    hits = []
    for entry in pool:
        prop_json = Path(entry["meshJson"]).with_name(f"{component_mesh_name('hairprop')}.json")
        if not prop_json.is_file():
            continue
        try:
            if int(_mesh_summary(prop_json)["vertexCount"]) in present:
                hits.append(entry)
        except Exception:
            continue
    return hits[0] if len({e["body"] for e in hits}) == 1 else None


def resolve_body_json_resource(profile_dir, json_dir, component_id="body"):
    """Resolve a profile component's Mesh/Skeleton JSON from its resource library."""
    profile_set = load_profile_set(profile_dir)
    profile = profile_set["profile"]
    component = component_by_id(profile, component_id)

    # body_resource 既可填完整 body 名，也可只填角色代号(如 "hmsz")。它同时用作
    # 扫描过滤器：只加载名称含它的文件夹 —— 既消歧又避免每次解析整个 500+ 资源库。
    body_resource = (profile.get("target", {}) or {}).get("bodyResource") or ""
    if body_resource == "unknown":
        body_resource = ""
    name_filter = body_resource or None

    mesh_name = component_mesh_name(component_id)
    component_label = "发饰" if component_id == "hairprop" else "发型" if component_id == "hair" else "Body"
    entries = scan_body_json_library(json_dir, name_filter=name_filter, mesh_name=mesh_name)
    if not entries:
        if name_filter:
            raise ValueError(
                f"资源库里没有名称含「{name_filter}」且带 {mesh_name}.json 的条目，"
                "请检查角色代号或资源库目录。"
            )
        raise ValueError(f"{mesh_name} JSON 资源库没有可用样本：{json_dir}")

    # 顶点数 = 身体网格的可靠标识(整个 VB);索引数只作软偏好——游戏内主体 Draw 常
    # 不含次网格(牙齿/舌头等),其索引数会比 mesh 的 m_Indices 略少,所以不能要求相等。
    vertex_count = int(component.get("vertices") or 0)
    index_count = int(component.get("indices") or 0)

    # 完整 body 名精确命中优先。
    if body_resource:
        exact = [entry for entry in entries if entry["body"] == body_resource]
        if len(exact) == 1:
            if vertex_count and int(exact[0].get("vertexCount") or 0) != vertex_count:
                raise ValueError(
                    f"指定{component_label}资源 {body_resource} 是 {exact[0].get('vertexCount')} 顶点，"
                    f"但抓帧主{component_label}是 {vertex_count} 顶点。"
                    "请确认抓帧目标与网格 JSON 资源库对应，或清空「目标资源」后按顶点数自动匹配。"
                )
            result = dict(exact[0])
            result["match"] = "bodyResource"
            return result

    vmatches = [entry for entry in entries if entry["vertexCount"] == vertex_count]
    if not vmatches:
        scope = f"(已按「{name_filter}」过滤)" if name_filter else ""
        raise ValueError(
            f"资源库{scope}里没有 {vertex_count} 顶点的{component_label}。"
            "请确认抓帧目标与资源库是否对应。"
        )

    imatches = [entry for entry in vmatches if entry["indexCount"] == index_count]
    pool = imatches if imatches else vmatches
    label = ("char+" if name_filter else "") + ("vertex+index" if imatches else "vertex")

    if len(pool) == 1:
        result = dict(pool[0])
        result["match"] = label
        return result
    # 多个候选:bind pose 一致即等价(同款同体型),任取其一;否则需要更精确的名字。
    if len({entry.get("bindPoseSig") for entry in pool}) == 1:
        result = dict(pool[0])
        result["match"] = label + "(equivalent)"
        return result
    # 发型基础网格常被多套发型共用(同顶点/同索引),仅蒙皮骨架不同→逆算子不同。
    # 用抓帧里一起画出来的发饰(Geo_HairProp)顶点数选中正确的 bundle。
    if component_id == "hair":
        picked = _disambiguate_hair_by_hairprop(profile, pool)
        if picked is not None:
            result = dict(picked)
            result["match"] = label + "(hairprop)"
            return result
    names = ", ".join(entry["body"] for entry in pool[:12])
    suffix = " ..." if len(pool) > 12 else ""
    raise ValueError(
        f"{vertex_count} 顶点仍匹配到多个候选:\n{names}{suffix}\n"
        "请在「目标资源」填更精确的名字（角色代号不够时填完整资源名）。"
    )


def complete_inverse_skin_profile(profile_dir, library_dir, component_id="body",
                                  unobservable_weight_threshold=0.1,
                                  body_resource=None):
    """Upgrade a runtime-only frame profile into a complete inverse-skin profile.

    Matches the body Mesh/Skeleton JSON from the library (by recorded/overridden
    bodyResource, else by vertex count), copies them into the profile, builds the
    inverse operator and writes component.inverseSkin (legacy single-component profiles also
    mirror it to skinning.inverseSkin). Afterwards the profile carries
    (1) injection info, (2) structural data and (3) the operator.

    body_resource: optional exact library body name to disambiguate when several
    same-topology costumes (same vertex count, different idol) match.
    """
    profile_dir = Path(profile_dir)
    profile_path = profile_dir / "profile.json"
    profile = load_json(profile_path)
    component_by_id(profile, component_id)  # validate component exists

    # Caller-supplied override wins; written before resolve so exact-name match is used.
    if body_resource:
        profile.setdefault("target", {})["bodyResource"] = body_resource
        profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    resolved = resolve_body_json_resource(profile_dir, library_dir, component_id)

    # (2) Structural data: copy matched Mesh + Skeleton into the profile.
    reference_dir = profile_dir / "Reference"
    reference_dir.mkdir(parents=True, exist_ok=True)
    mesh_name = component_mesh_name(component_id)
    mesh_dst = reference_dir / f"{mesh_name}.json"
    skeleton_dst = reference_dir / f"{mesh_name}.skeleton.json"
    shutil.copy2(Path(resolved["meshJson"]), mesh_dst)
    skeleton_src = resolved.get("skeletonJson")
    if skeleton_src and Path(skeleton_src).is_file():
        shutil.copy2(Path(skeleton_src), skeleton_dst)
        bone_naming = "skeleton"
    else:
        # mesh-only：合成骨架；用资源库里有骨架的 body 按 hash 补真名+层级。
        template = build_bone_name_hierarchy_template(library_dir)
        synthetic = _synthesize_skeleton_from_mesh(mesh_dst, template=template)
        skeleton_dst.write_text(
            json.dumps(synthetic, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        named = synthetic.get("namedBoneCount", 0)
        total = synthetic.get("weightedBoneCount", 0)
        bone_naming = f"boneNameHash(命名 {named}/{total})"

    # (3) Bind-mesh statistics (counts + per-bone weight totals).
    operator_meta = summarize_bind_mesh(mesh_dst)

    # Skeleton weighted-bone count must agree with the mesh bone count.
    skeleton = load_json(skeleton_dst)
    weighted_nodes = [n for n in skeleton.get("nodes", []) if n.get("weightedIndex") is not None]
    weighted_bone_count = int(skeleton.get("weightedBoneCount") or len(weighted_nodes))
    if weighted_bone_count != operator_meta["boneCount"]:
        raise ValueError(
            f"Mesh 骨骼数 {operator_meta['boneCount']} 与骨架加权骨骼数 "
            f"{weighted_bone_count} 不一致，无法构建一致的逆解配置"
        )

    # Flag low-total-weight bones as unobservable (their recovered matrix is noisy).
    index_to_name = {int(n["weightedIndex"]): n.get("name", f"bone{n['weightedIndex']}")
                     for n in weighted_nodes}
    unobservable = sorted(
        index_to_name.get(i, f"bone{i}")
        for i, total in enumerate(operator_meta["boneWeightTotal"])
        if 0.0 < total < unobservable_weight_threshold
    )

    stride = int(profile.get("layout", {}).get("positionNormalTangentStride") or 40)
    actor, costume = _parse_body_target(resolved["body"])
    profile.setdefault("target", {})
    profile["target"].update({"actorId": actor, "costumeId": costume, "bodyResource": resolved["body"]})
    profile["target"].pop("note", None)
    profile["status"] = "complete-inverse-skin"
    skinning = profile.setdefault("skinning", {})
    skinning["status"] = "inverse-skin operator built from matched library Mesh"
    config = {
        "sourceVertexCount": operator_meta["vertexCount"],
        "weightedBoneCount": weighted_bone_count,
        "coefficientCount": operator_meta["coefficientCount"],
        "posedVertexStride": stride,
        "meshJson": f"Reference/{mesh_name}.json",
        "skeletonJson": f"Reference/{mesh_name}.skeleton.json",
        "boneNaming": bone_naming,
        "unobservableBones": unobservable,
    }
    component = component_by_id(profile, component_id)
    component["inverseSkin"] = config
    # Preserve compatibility with existing consumers of single-component profiles.
    if len(profile.get("components", [])) == 1:
        skinning["inverseSkin"] = config
    profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "body": resolved["body"],
        "match": resolved.get("match"),
        "boneNaming": bone_naming,
        "vertexCount": operator_meta["vertexCount"],
        "weightedBoneCount": weighted_bone_count,
        "activeBoneCount": operator_meta["activeBoneCount"],
        "unobservableBones": unobservable,
    }


def merge_profile_component(profile_dir, component_profile_dir, component_id):
    """Merge one completed component profile into a multi-component item profile."""
    profile_dir, source_dir = Path(profile_dir), Path(component_profile_dir)
    profile_path, source_path = profile_dir / "profile.json", source_dir / "profile.json"
    profile, source = load_json(profile_path), load_json(source_path)
    component = component_by_id(source, component_id)
    config = inverse_skin_config(source, component_id)
    if not config:
        raise ValueError(f"Component {component_id} has no inverse-skin data")

    legacy = (profile.get("skinning", {}) or {}).pop("inverseSkin", None)
    if legacy and len(profile.get("components", [])) == 1:
        profile["components"][0].setdefault("inverseSkin", legacy)

    component = json.loads(json.dumps(component))
    component["inverseSkin"] = json.loads(json.dumps(config))
    for key in ("meshJson", "skeletonJson"):
        src = source_dir / config[key]
        dst = profile_dir / "Reference" / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        component["inverseSkin"][key] = f"Reference/{src.name}"

    profile["components"] = [c for c in profile.get("components", []) if c.get("id") != component_id]
    profile["components"].append(component)
    profile.setdefault("skinning", {})["status"] = "per-component inverse-skin operators"
    profile["status"] = "complete-inverse-skin"
    profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for filename, field in (
        ("drawcall_map.json", "components"),
        ("texture_map.json", "textures"),
        ("material_map.json", "materials"),
    ):
        target_file, source_file = profile_dir / filename, source_dir / filename
        if not source_file.is_file():
            continue
        target = load_json(target_file) if target_file.is_file() else {"schemaVersion": 1, field: {}}
        target.setdefault(field, {}).update(load_json(source_file).get(field, {}))
        target_file.write_text(json.dumps(target, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return component


def _capture_file(capture_dir, binding, resource_hash, resource_file=None):
    if resource_file:
        file_path = Path(capture_dir) / resource_file
        if file_path.is_file():
            return file_path
        matches = sorted(Path(capture_dir).rglob(resource_file))
        if matches:
            return matches[0]
    if resource_hash and str(resource_hash).startswith("draw:"):
        parts = str(resource_hash).split(":")
        if len(parts) >= 3:
            matches = _resource_files_by_draw(capture_dir, int(parts[1]), binding, ".buf")
            if matches:
                return matches[0]
    matches = sorted(Path(capture_dir).glob(f"*-{binding}={resource_hash}-*.buf"))
    if not matches:
        raise FileNotFoundError(
            f"No {binding} buffer with hash {resource_hash} in {capture_dir}"
        )
    return matches[0]


def _read_vb0(path, stride):
    data = Path(path).read_bytes()
    if len(data) % stride:
        raise ValueError(f"VB0 byte size is not divisible by stride {stride}")
    vertices, normals, tangents = [], [], []
    for offset in range(0, len(data), stride):
        x, y, z, nx, ny, nz, tx, ty, tz, tw = struct.unpack_from(
            "<3f3f4f", data, offset
        )
        # Unity Y-up/Z-forward to Blender Z-up/-Y-forward.
        # 见 core._to_unity：Unity 左手系 → Blender 右手系必须含反射，X 取反
        vertices.append((-x, -z, y))
        normals.append((-nx, -nz, ny))
        tangents.append((-tx, -tz, ty, tw))
    return vertices, normals, tangents


def _read_vb1(path, stride, expected_vertices):
    data = Path(path).read_bytes()
    if len(data) != stride * expected_vertices:
        raise ValueError("VB1 size does not match the Profile vertex count")
    colors, uv0, uv1 = [], [], []
    for offset in range(0, len(data), stride):
        r, g, b, a = struct.unpack_from("<4B", data, offset)
        u0, v0 = struct.unpack_from("<2e", data, offset + 4)
        u1, v1 = struct.unpack_from("<2e", data, offset + 8)
        colors.append((r / 255.0, g / 255.0, b / 255.0, a / 255.0))
        uv0.append((float(u0), 1.0 - float(v0)))
        uv1.append((float(u1), 1.0 - float(v1)))
    return colors, uv0, uv1


def _read_indices(path):
    data = Path(path).read_bytes()
    if len(data) % 6:
        raise ValueError("R16 triangle-list IB size must be divisible by 6")
    values = struct.unpack(f"<{len(data) // 2}H", data)
    # 反射翻了绕序（见 core._to_unity），抓帧 IB 也要反过来
    return flip_winding(tuple(values[i : i + 3]) for i in range(0, len(values), 3))


def read_reference(profile_dir, component_id="body", capture_dir=None):
    profile_set = load_profile_set(profile_dir)
    profile = profile_set["profile"]
    component = component_by_id(profile, component_id)
    capture = Path(capture_dir or profile["capture"]["directory"])
    vb0_hash = component["vbHashes"]["positionNormalTangent"]
    vb1_hash = component["vbHashes"].get("colorUv")
    resource_files = component.get("resourceFiles", {})
    vb0_path = _capture_file(capture, "vb0", vb0_hash, resource_files.get("vb0"))
    ib_path = _capture_file(capture, "ib", component["ibHash"], resource_files.get("ib"))
    vertices, normals, tangents = _read_vb0(
        vb0_path, profile["layout"]["positionNormalTangentStride"]
    )
    colors = uv0 = uv1 = None
    vb1_path = None
    if vb1_hash:
        vb1_path = _capture_file(capture, "vb1", vb1_hash, resource_files.get("vb1"))
        colors, uv0, uv1 = _read_vb1(
            vb1_path, profile["layout"]["colorUvStride"], len(vertices)
        )
    faces = _read_indices(ib_path)
    return {
        "profile_set": profile_set,
        "component": component,
        "capture_dir": str(capture),
        "vertices": vertices,
        "normals": normals,
        "tangents": tangents,
        "colors": colors,
        "uv0": uv0,
        "uv1": uv1,
        "faces": faces,
        "source_files": {
            "vb0": str(vb0_path),
            "vb1": str(vb1_path) if vb1_path else None,
            "ib": str(ib_path),
        },
    }


def _shader_check_overrides(section, component_id, drawcalls, extra_components=()):
    """为 body IB 关联的全部 VS 生成 ShaderOverride...checktextureoverride = ib。

    Buffer/IB 的 TextureOverride 只在挂了 checktextureoverride 的 ShaderOverride 上才会
    稳定执行 draw-time 替换。只覆盖部分 VS 会让另一些 pass 漏画原版 → 叠图。故收齐
    passBindings 里全部唯一 VS,每个都生成。
    """
    component_ids = [component_id, *extra_components]
    bindings = {}
    for current_id in component_ids:
        draw_component = drawcalls.get("components", {}).get(current_id, {})
        bindings.update(draw_component.get("passBindings", {}) or {})
        for section_data in (draw_component.get("sectionBindings", {}) or {}).values():
            for key, value in (section_data.get("passBindings", {}) or {}).items():
                bindings[f"{current_id}_section_{key}"] = value
    if not bindings:
        return ""
    seen = []
    for item in sorted(bindings.values(), key=lambda v: int(v.get("draw") or 0)):
        vs = item.get("vertexShader")
        if vs and vs not in seen:
            seen.append(vs)
    if not seen:
        return ""
    blocks = []
    for index, shader in enumerate(seen):
        blocks.append(
            f"[ShaderOverride{section}{component_id.title()}VS{index}]\n"
            f"hash = {shader}\n"
            "allow_duplicate_hash = true\n"
            "checktextureoverride = ib\n"
        )
    return "\n".join(blocks)


# --- Runtime texture-slot layout auto-detect (replaces per-PS slot variants) ---
# The game repacks base/mask/shade into different ps-tN slots per lighting shader.
# Instead of enumerating pixel-shader hashes, detect the layout at draw time from a
# global body landmark texture (hash 0ff26bed) that the engine always binds:
#   landmark at ps-t2 -> layout A (base t0, mask t1, shade t4)
#   landmark at ps-t3 -> layout B (base t1, mask t2, shade t5)  <- only B moves base/mask
#   neither           -> layout C/unknown (base t0, mask t1, no custom shade) -- safe
# This needs no per-costume or per-scene shader hash and degrades gracefully.
GMI_BODY_LAYOUT_LANDMARK = "0ff26bed"


def inverse_skin_bone_map(profile_dir, skeleton_json=None, component_id="body"):
    """Return weighted bone name -> matrix index for an inverse-skin Profile."""
    profile_set = load_profile_set(profile_dir)
    profile = profile_set["profile"]
    config = inverse_skin_config(profile, component_id)
    if not config:
        raise ValueError("Profile has no skinning.inverseSkin configuration")
    source = Path(skeleton_json) if skeleton_json else profile_set["root"] / config["skeletonJson"]
    source = source.resolve()
    skeleton = load_json(source)
    result = {
        node["name"]: int(node["weightedIndex"])
        for node in skeleton["nodes"] if node.get("weightedIndex") is not None
    }
    if len(result) != int(config["weightedBoneCount"]):
        raise ValueError("Inverse-skin skeleton weighted bone count is inconsistent")
    return result


_safe_float = _core._safe_float
_safe_unorm8 = _core._safe_unorm8
_FP16_MAX = 65504.0

def _safe_half(value):
    """Clamp a float into the fp16-representable range so struct 'e' packing never
    overflows. Game VB1 UVs are fp16; out-of-range or non-finite values (corrupt /
    extra UV channels) are clamped instead of crashing the export."""
    v = _safe_float(value, 0.0)
    if v > _FP16_MAX:
        return _FP16_MAX
    if v < -_FP16_MAX:
        return -_FP16_MAX
    return v


def _validate_export_uv(value, label):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} 不是有效浮点数")
    if v != v or v == float("inf") or v == float("-inf"):
        raise ValueError(f"{label} 不是有效浮点数")
    if abs(v) > 8.0:
        raise ValueError(f"{label} 超出合理范围：{v}")
    return v


def _pack_inverse_skin_buffers(vertices, normals, tangents, uv0, uv1, colors,
                               faces, skin, expected_indices, materials=None):
    count = len(vertices)
    arrays = (normals, tangents, uv0, uv1, colors, skin)
    if not all(len(values) == count for values in arrays):
        raise ValueError("Inverse-skin vertex arrays have different lengths")
    if any(len(face) != 3 for face in faces):
        raise ValueError("Inverse-skin mesh must be triangulated")
    for face in faces:
        for index in face:
            if index < 0 or index >= count:
                raise ValueError("网格索引超出了导出顶点范围")
    # 按材质分组面,使每个材质的索引在 IB 中连续,从而导出为各自独立的 drawindexed。
    # 皮肤/衣服等不同材质不再在同一 draw 内共享屏幕 2x2 求导块,消除 atlas mip 在
    # 屏幕相邻处的跨材质渗色(裙角橙斑),与原版"分 draw"渲染结构一致。
    if materials and len(materials) == count:
        face_material = [int(materials[face[0]]) for face in faces]
    else:
        face_material = [0] * len(faces)
    order = sorted(range(len(faces)), key=lambda fi: face_material[fi])
    flat_indices = []
    draw_ranges = []  # [{"start": int, "count": int, "material": int}, ...]
    current_material = None
    range_start = 0
    for fi in order:
        material = face_material[fi]
        if material != current_material:
            if current_material is not None:
                draw_ranges.append({
                    "start": range_start,
                    "count": len(flat_indices) - range_start,
                    "material": current_material,
                })
            current_material = material
            range_start = len(flat_indices)
        flat_indices.extend(int(index) for index in faces[fi])
    if current_material is not None:
        draw_ranges.append({
            "start": range_start,
            "count": len(flat_indices) - range_start,
            "material": current_material,
        })

    bind = bytearray()
    vb1 = bytearray()
    for position, normal, tangent, tex0, tex1, color, influences in zip(
        vertices, normals, tangents, uv0, uv1, colors, skin
    ):
        if not influences or len(influences) > 4:
            raise ValueError("每个导出顶点必须有 1 到 4 个骨骼权重")
        bones = [int(item[0]) for item in influences]
        corrections = [int(item[1]) for item in influences]
        weights = [float(item[2]) for item in influences]
        if any(bone < 0 for bone in bones) or any(weight < 0.0 for weight in weights):
            raise ValueError("骨骼索引和权重不能为负数")
        total = sum(weights)
        if total <= 1e-8:
            raise ValueError("导出顶点的骨骼权重总和为 0")
        weights = [weight / total for weight in weights]
        bones.extend([0] * (4 - len(bones)))
        corrections.extend([0] * (4 - len(corrections)))
        weights.extend([0.0] * (4 - len(weights)))
        bind.extend(struct.pack(
            "<3f3f4f4I4I4f", *position, *normal, *tangent,
            *bones, *corrections, *weights
        ))
        rgba = [_safe_unorm8(channel) for channel in color]
        u0 = _validate_export_uv(tex0[0], "UV0.u")
        v0 = _validate_export_uv(tex0[1], "UV0.v")
        u1 = _validate_export_uv(tex1[0], "UV1.u")
        v1 = _validate_export_uv(tex1[1], "UV1.v")
        vb1.extend(struct.pack(
            "<4B4e", *rgba,
            _safe_half(u0), _safe_half(1.0 - v0),
            _safe_half(u1), _safe_half(1.0 - v1),
        ))
    if len(flat_indices) < expected_indices:
        flat_indices.extend([0] * (expected_indices - len(flat_indices)))
    max_index = max(flat_indices, default=0)
    if max_index > 0xFFFFFFFF:
        raise ValueError("网格索引超过 R32_UINT 上限")
    index_format = "R32_UINT" if max_index > 0xFFFF else "R16_UINT"
    pack_code = "I" if index_format == "R32_UINT" else "H"
    ib = struct.pack(f"<{len(flat_indices)}{pack_code}", *flat_indices)
    return bytes(bind), bytes(vb1), ib, draw_ranges, index_format


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--component", choices=["body","hair","hairprop"], default="body")
    args = cli.parse_args()
    print(json.dumps(extract_profile_from_frame_dump(args.directory, args.output,
                     component_id=args.component), ensure_ascii=False, indent=2))
