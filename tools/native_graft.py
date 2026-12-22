"""RC3 offline native component grafts for local body bundles (UnityPy 1.10.x)."""
import argparse
from collections import defaultdict
from copy import copy
import json
from pathlib import Path
import re
import uuid
import zlib

import numpy as np
import UnityPy
from UnityPy.streams import EndianBinaryReader

LIB = Path(__file__).resolve().parents[2] / "mod-workspace" / "libraries" / "all_body"


def ptr(i):
    return dict(m_FileID=0, m_PathID=i)


def refs(t):
    if isinstance(t, dict):
        if "m_PathID" in t:
            if not t["m_FileID"] and t["m_PathID"]:
                yield t
        else:
            for v in t.values():
                yield from refs(v)
    elif isinstance(t, (tuple, list)):
        for v in t:
            yield from refs(v)


class Body:
    def __init__(self, src):
        old_version = UnityPy.config.FALLBACK_UNITY_VERSION
        try:
            UnityPy.config.FALLBACK_UNITY_VERSION = "2022.3.57f1"
            self.env = UnityPy.load(src if isinstance(src, bytes) else str(src))
        finally:
            UnityPy.config.FALLBACK_UNITY_VERSION = old_version
        self.file = self.env.objects[0].assets_file
        self.obj = self.file.objects
        self.data = {i: o.read_typetree() for i, o in self.obj.items()}
        self.go = {self.data[i]["m_Name"]: i for i in self.ids("GameObject")}
        self.tr = {self.name(i): i for i in self.ids("Transform")}
        self.skin = self.one("SkinnedMeshRenderer")
        self.mesh = self.one("Mesh")
        self.ab = self.one("AssetBundle")
        self.res = self.env.file.files[self.file.name + ".resS"]

    def ids(self, kind):
        return [i for i, o in self.obj.items() if o.type.name == kind]

    def one(self, kind):
        i, = self.ids(kind)
        return self.data[i]

    def name(self, i):
        return self.data[self.data[i]["m_GameObject"]["m_PathID"]]["m_Name"]

    def streams(self):
        v = self.mesh["m_VertexData"]
        n = v["m_VertexCount"]
        raw = bytes(v["m_DataSize"])
        result, offset = [], 0
        for size in (40, 12, 32):
            result.append(np.frombuffer(raw, "u1", size*n, offset).reshape(n, size))
            offset = (offset + size*n + 15) & ~15
        if offset != len(raw):
            raise ValueError("Unsupported vertex streams")
        return result



def check(ok, message):
    if not ok:
        raise ValueError(message)


def bone_ids(body):
    return [p["m_PathID"] for p in body.skin["m_Bones"]]


def bits(n):
    return {1 << j for j in range(31) if n & (1 << j)}


def connect(src, dst, selectors):
    """Close over chain membership, descendants, driver inputs and cross-bone limits."""
    children = defaultdict(set)
    chain = {}
    comps = defaultdict(set)
    drivers, dynamic, static = {}, {}, {}
    for i in src.ids("MonoBehaviour"):
        t, name = src.data[i], src.name(i)
        comps[name].add(i)
        if "rootBones" in t:
            chain[i] = {src.name(p["m_PathID"]) for p in refs(t)
                        if src.obj[p["m_PathID"]].type.name == "MonoBehaviour"}
        if "dynamicCollider" in t:
            dynamic[name] = i
        if "staticCollider" in t:
            static[i] = t["staticCollider"]
        if "setting" in t:
            drivers[name] = i
    parent = {}
    for name, i in src.tr.items():
        pid = src.data[i]["m_Father"]["m_PathID"]
        if pid:
            parent[name] = src.name(pid)
            children[parent[name]].add(name)
    owned = set()
    picked = set()
    for name in selectors:
        if name in dynamic or name in drivers:
            owned.add(name)
        elif any(i in chain or i in static for i in comps[name]):
            picked.update(i for i in comps[name] if i in chain or i in static)
        else:
            raise ValueError(f"No native physics on {name}")
    while True:
        state = len(owned), len(picked)
        for i, members in chain.items():
            if members & owned or i in picked:
                owned.update(members)
                picked.add(i)
        for n in sorted(owned):
            picked.update(i for i in comps[n] if i not in static)
            owned.update(k for k in children[n] if k in dynamic or k in drivers)
            p = parent.get(n)
            if p and (p not in dst.tr or p in dynamic or p in drivers):
                owned.add(p)
        for i in sorted(picked):
            for ref in refs(src.data[i]):
                j = ref["m_PathID"]
                kind = src.obj[j].type.name
                if kind == "MonoBehaviour":
                    picked.add(j)
                    n = src.name(j)
                elif kind == "GameObject":
                    n = src.data[j]["m_Name"]
                elif kind == "Transform":
                    n = src.name(j)
                else:
                    continue
                if n not in dst.tr or n in dynamic or n in drivers:
                    owned.add(n)
        if state == (len(owned), len(picked)):
            break
    return owned, picked, static, parent


def isolate(src, dst, picked, static, explicit=None):
    # A bit is meaningful only with its original static shapes. Never let the
    # donor's wildcard match unrelated clothing on the recipient.
    dyn = [src.data[i]["dynamicCollider"] for i in picked if "dynamicCollider" in src.data[i]]
    requested = set().union(*(bits(c["collisionMask"]) for c in dyn))
    available = set().union(*(bits(c["collisionMask"]) for c in static.values()))
    explicit = explicit or {}
    used = requested & available
    for i in static.keys() & picked:
        used |= bits(static[i]["collisionMask"])
    existing = [dst.data[i][k] for i in dst.ids("MonoBehaviour")
                for k in ("staticCollider", "dynamicCollider") if k in dst.data[i]]
    free = [1 << j for j in [*range(12, 31), *range(12)]
            if not any(c["collisionMask"] >= 0 and c["collisionMask"] & (1 << j) for c in existing)]
    check(len(used) + len(explicit) <= len(free), "No free collision mask bits")
    table = dict(zip(sorted(used), free))
    custom = dict(zip(explicit, free[len(used):]))
    for c in existing:
        if c["collisionMask"] < 0:
            c["collisionMask"] &= ~(sum(table.values()) | sum(custom.values()))
    for i, c in static.items():
        if bits(c["collisionMask"]) & used:
            picked.add(i)
    for c in dyn + [static[i] for i in static.keys() & picked]:
        for k in ("collisionMask", "seatDynamicCorrectionDisableCollisionMask"):
            if k in c:
                c[k] = sum(new for old, new in table.items() if old & c[k])
    for i, new in custom.items():
        c = static[i]
        host = src.name(i)
        check(host in dst.go, f"Missing static collider host {host}")
        if i not in picked:
            seat = c.get("seatDynamicCorrectionDisableCollisionMask", 0) & c["collisionMask"]
            c["collisionMask"] = new
            if "seatDynamicCorrectionDisableCollisionMask" in c:
                c["seatDynamicCorrectionDisableCollisionMask"] = new if seat else 0
        else:
            c["collisionMask"] |= new
        picked.add(i)
        for target in explicit[i]:
            matches = [dst.data[j]["dynamicCollider"] for j in dst.ids("MonoBehaviour")
                       if dst.name(j) == target and "dynamicCollider" in dst.data[j]]
            check(len(matches) == 1, f"Unresolved recipient dynamic bone {target}")
            matches[0]["collisionMask"] |= new
        table[f"static-{i}"] = new
    return table


def fit_0181_cuff(patch, dst, target):
    # Only this particular pair of costumes. Leave the hanging panels free.
    p = patch[0].view("<f4")
    blend = np.clip((p[:, 1] - 1.105) / .088, 0, 1)
    blend = blend**2 * (3 - 2*blend)
    for axis, center, amount in [(0, -.409, .21), (2, -.025, .5)]:
        scale = 1 - amount*blend
        p[:, axis] = center + (p[:, axis] - center)*scale
        p[:, axis+3] /= scale
        p[:, axis+6] /= scale
    for start in (3, 6):
        d = p[:, start:start+3]
        d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    ix = dst[2].view("<u4")[:, 4:]
    w = dst[2].view("<f4")[:, :4]
    candidates = np.where(((w > 0) & np.isin(ix, [i for i, n in enumerate(target)
                             if n.startswith("LeftForeArmSleeve")])).any(1))[0]
    xyz = dst[0].view("<f4")[candidates, :3]
    out_i, out_w = patch[2].view("<u4")[:, 4:], patch[2].view("<f4")[:, :4]
    for j in np.where(blend > 0)[0]:
        dist = np.sum((xyz - p[j, :3])**2, axis=1)
        close = np.argsort(dist)[:8]
        coeff = np.exp(-(dist[close]-dist[close[0]])/.0002)
        skin = np.zeros(len(target))
        np.add.at(skin, ix[candidates[close]], w[candidates[close]] * coeff[:, None])
        skin *= blend[j]/skin.sum()
        np.add.at(skin, out_i[j], (1-blend[j])*out_w[j])
        best = np.argsort(-skin)[:4]
        out_i[j] = best
        out_w[j] = skin[best]/skin[best].sum()


def mesh_patches(src, selected, fit_cuff=False):
    """Keep the donor's material boundaries. Never copy a whole mixed body island."""
    check(src.mesh["m_IndexFormat"] == 0, "Expected 16-bit donor indices")
    streams = src.streams()
    weights, ix = streams[2].view("<f4")[:, :4], streams[2].view("<u4")[:, 4:]
    active = [i for i, j in enumerate(bone_ids(src)) if src.name(j) in selected]
    hit = ((weights > 0) & np.isin(ix, active)).any(1)
    triangles = np.frombuffer(bytes(src.mesh["m_IndexBuffer"]), "<u2")
    for slot, sub in enumerate(src.mesh["m_SubMeshes"]):
        check(sub["topology"] == 0 and not sub["baseVertex"], "Unsupported submesh")
        start = sub["firstByte"] // 2
        tri = triangles[start:start+sub["indexCount"]].reshape(-1, 3)
        tri = tri[hit[tri].any(1)]
        if fit_cuff:
            xyz = streams[0].view("<f4")[:, :3]
            tri = tri[xyz[tri, 1].mean(1) < 1.235]
        if not len(tri):
            continue
        ids, faces = np.unique(tri, return_inverse=True)
        material = src.skin["m_Materials"][slot]["m_PathID"]
        yield sub, material, faces.flatten(), [s[ids].copy() for s in streams]


def class_key(t):
    return t.class_id, t.old_type_hash, getattr(t, "script_id", None)


def transplant(src, dst, imported, mapping, resources):
    """Clone serialized objects, preserving the target script table's index space."""
    for i in sorted(imported):
        o = object.__new__(type(src.obj[i]))
        vars(o).update(vars(src.obj[i]))
        o.path_id = mapping[i]
        typ = o.serialized_type
        matches = [k for k, t in enumerate(dst.file.types) if class_key(t) == class_key(typ)]
        if not matches:
            typ = copy(typ)
            if typ.script_type_index >= 0:
                s = copy(src.file.script_types[typ.script_type_index])
                s.local_identifier_in_file = mapping[s.local_identifier_in_file]
                typ.script_type_index = len(dst.file.script_types)
                dst.file.script_types.append(s)
            matches.append(len(dst.file.types))
            dst.file.types.append(typ)
        o.type_id, = matches
        o.serialized_type = dst.file.types[o.type_id]
        o.assets_file = dst.file
        t = src.data[i]
        for p in refs(t):
            p["m_PathID"] = mapping[p["m_PathID"]]
        if o.type.name == "Texture2D":
            s = t["m_StreamData"]
            if s["size"]:
                off = s["offset"]
                resources.extend(bytes(-len(resources) % 16))
                s["offset"] = len(resources)
                resources.extend(src.res.bytes[off:off+s["size"]])
        dst.obj[o.path_id] = o
        dst.data[o.path_id] = t
        dst.ab["m_PreloadTable"].append(ptr(o.path_id))


def attach_mesh(src, dst, patches, mapping, fit_cuff=False):
    if not patches:
        return
    check(dst.mesh["m_IndexFormat"] == 0 and
          src.mesh["m_VertexData"]["m_Channels"] == dst.mesh["m_VertexData"]["m_Channels"],
          "Incompatible mesh format")
    old = dst.streams()
    palettes = bone_ids(dst)
    source_bones = bone_ids(src)
    n = len(old[0])
    parts = [old]
    for sub, mat, faces, patch in patches:
        weights = patch[2].view("<f4")[:, :4]
        ix = patch[2].view("<u4")[:, 4:]
        original = ix.copy()
        ix.fill(0)
        for j in np.unique(original[weights > 0]):
            tr = mapping[source_bones[j]]
            if tr not in palettes:
                palettes.append(tr)
                dst.skin["m_Bones"].append(ptr(tr))
                for key in ("m_BindPose", "m_BonesAABB"):
                    dst.mesh[key].append(src.mesh[key][j])
                path = []
                while dst.data[tr]["m_Father"]["m_PathID"]:
                    path.append(dst.name(tr))
                    tr = dst.data[tr]["m_Father"]["m_PathID"]
                dst.mesh["m_BoneNameHashes"].append(zlib.crc32("/".join(reversed(path)).encode()))
            ix[(original == j) & (weights > 0)] = palettes.index(mapping[source_bones[j]])
        if fit_cuff:
            fit_0181_cuff(patch, old, [dst.name(i) for i in palettes])
        count = len(patch[0])
        check(n + count < 65536, "Combined mesh requires 32-bit indices")
        ib = dst.mesh["m_IndexBuffer"]
        dst.mesh["m_SubMeshes"].append(dict(sub, firstByte=len(ib), firstVertex=n,
                                          vertexCount=count, indexCount=faces.size))
        dst.skin["m_Materials"].append(ptr(mapping[mat]))
        ib.extend((faces+n).astype("<u2").tobytes())
        parts.append(patch)
        n += count
    raw = bytearray()
    for stream in zip(*parts):
        for array in stream:
            raw.extend(array.tobytes())
        raw.extend(bytes(-len(raw) % 16))
    dst.mesh["m_VertexData"].update(m_VertexCount=n, m_DataSize=bytes(raw))


def physics_key(body, i):
    t = body.data[i]
    script = body.data[t["m_Script"]["m_PathID"]]
    key = (body.name(i), script.get("m_Namespace"), script["m_ClassName"])
    if "rootBones" in t:
        # Two chains on one host can share some roots without being the same chain.
        return key + (tuple(sorted(body.name(q["m_PathID"]) for q in t["rootBones"])),)
    if "staticCollider" in t:
        shape = {k:v for k,v in t["staticCollider"].items() if "mask" not in k.lower()}
        return key + (json.dumps(shape, sort_keys=True),)
    return key


def plan_fusion(src, dst, selected, picked, parent):
    reused = selected & dst.tr.keys()
    for n in reused:
        father = dst.data[dst.tr[n]]["m_Father"]["m_PathID"]
        check(father and parent.get(n) == dst.name(father), f"同名骨骼的父节点不同，无法复用 {n}")
    existing = defaultdict(list)
    for j in dst.ids("MonoBehaviour"):
        existing[physics_key(dst, j)].append(j)
    replace = {}
    for i in sorted(picked):
        key = physics_key(src, i)
        candidates = existing.get(key)
        if not candidates:
            continue
        check(len(candidates) == 1 or "staticCollider" in src.data[i],
              f"目标上有多个同类控制器，无法唯一匹配 {key[0]}")
        j = candidates.pop()
        check(class_key(src.obj[i].serialized_type) == class_key(dst.obj[j].serialized_type),
              f"组件结构不匹配 {key[0]}")
        replace[i] = j
    return reused, replace


def replace_parameters(src, dst, replace, mapping):
    from copy import deepcopy
    for i, j in replace.items():
        source, target = src.data[i], dst.data[j]
        if "staticCollider" in source:
            for k, value in source["staticCollider"].items():
                if "mask" in k.lower():
                    target["staticCollider"][k] |= value
            continue
        # The target rest pose and bind matrices remain a matched pair.
        for k, value in source.items():
            if k.startswith("m_") or k == "modelingTransform":
                continue
            field = deepcopy(value)
            for ref in refs(field):
                ref["m_PathID"] = mapping[ref["m_PathID"]]
            target[k] = field


def combine(src, dst, selectors, resources, prefix, with_mesh=True):
    check(len(src.go) == len(src.ids("GameObject")) and len(dst.go) == len(dst.ids("GameObject")),
          "Ambiguous transform names")
    check([x.path for x in src.file.externals] == [x.path for x in dst.file.externals],
          "Different external resource tables")
    explicit = defaultdict(set)
    regular = []
    for selector in selectors:
        if selector.startswith("static="):
            item, targets = selector[7:].split(">", 1)
            explicit[int(item)].update(targets.split(","))
        else:
            regular.append(selector)
    selected, picked, static, parent = connect(src, dst, regular)
    check(explicit.keys() <= static.keys(), "Unknown collider ID")
    masks = isolate(src, dst, picked, static, explicit)
    fit_cuff = (src.ab["m_Name"] == "mdl_chr_hmsz-cstm-0076_body" and
                dst.ab["m_Name"] == "mdl_chr_hmsz-cstm-0181_body" and
                "LeftFurisodeA1_S" in selected and
                all(n.startswith("LeftFurisode") or n == "LeftForeArm_Receive_A" for n in selected))
    patches = list(mesh_patches(src, selected, fit_cuff)) if with_mesh else []
    # Keep parent-only transforms and skin supports that do not exist in the target.
    need = {src.name(i) for i in picked}
    for _, _, _, patch in patches:
        ix = patch[2].view("<u4")[:, 4:]
        for j in np.unique(ix[patch[2].view("<f4")[:, :4] > 0]):
            need.add(src.name(bone_ids(src)[j]))
    for n in need:
        while n not in dst.tr and n not in selected:
            selected.add(n)
            n = parent[n]
    mapping = {src.go[n]: dst.go[n] for n in src.go.keys() & dst.go.keys()}
    mapping.update({src.tr[n]: dst.tr[n] for n in src.tr.keys() & dst.tr.keys()})
    # The Blender base only imports physics. The standalone mesh-copy tool
    # keeps an independent palette for its additional visible meshes.
    reused, replace = (set(), {}) if with_mesh else plan_fusion(src, dst, selected, picked, parent)
    selected = selected - reused
    mapping.update(replace)
    imported = picked - replace.keys()
    for n in selected:
        imported.update([src.go[n], src.tr[n]])
    for _, mat, _, _ in patches:
        imported.add(mat)
        imported.update(p["m_PathID"] for p in refs(src.data[mat]))
    scripts = {dst.data[i]["m_ClassName"]: i for i in dst.ids("MonoScript")}
    for i in picked:
        j = src.data[i]["m_Script"]["m_PathID"]
        name = src.data[j]["m_ClassName"]
        if name in scripts:
            mapping[j] = scripts[name]
        else:
            imported.add(j)
    reserved = set(dst.obj) | imported
    spare = max(reserved) + 1
    for i in sorted(imported):
        if i in dst.obj:
            mapping[i] = spare
            spare += 1
        else:
            mapping[i] = i
    renamed = {}
    original_hosts = {i: src.name(i) for i in picked}
    for n in sorted(selected):
        check(n in parent, f"Cannot transplant actor root {n}")
        g, tr = src.data[src.go[n]], src.data[src.tr[n]]
        g["m_Component"] = [x for x in g["m_Component"] if x["component"]["m_PathID"] in imported]
        tr["m_Children"] = [p for p in tr["m_Children"] if p["m_PathID"] in imported]
        if parent[n] not in selected:
            dst.data[dst.tr[parent[n]]]["m_Children"].append(ptr(mapping[src.tr[n]]))
        if n in dst.go:
            g["m_Name"] = prefix + n
            check(g["m_Name"] not in dst.go, "Duplicate donor component")
            renamed[n] = g["m_Name"]
    for i in sorted(picked):
        host = original_hosts[i]
        if host not in selected and i not in replace:
            dst.data[dst.go[host]]["m_Component"].append(dict(component=ptr(mapping[i])))
    replace_parameters(src, dst, replace, mapping)
    transplant(src, dst, imported, mapping, resources)
    for n in selected:
        dst.go[renamed.get(n, n)] = mapping[src.go[n]]
        dst.tr[renamed.get(n, n)] = mapping[src.tr[n]]
    attach_mesh(src, dst, patches, mapping, fit_cuff)
    return dict(request=selectors, nodes=sorted(selected | reused), renamed=renamed, masks=masks,
                reused=sorted(reused), replaced=len(replace), merged=len(picked)-len(replace),
                components=len(picked), colliders=len(static.keys() & picked),
                vertices=sum(len(p[3][0]) for p in patches))


def validate(body, key, textures=()):
    check(set(body.env.container) == {key, *textures}, "Wrong prefab lookup")
    check(all(r["m_PathID"] in body.obj for t in body.data.values() for r in refs(t)), "Dangling reference")
    for i in body.ids("MonoBehaviour"):
        t = body.data[i]
        s = body.file.script_types[body.obj[i].serialized_type.script_type_index]
        check(s.local_identifier_in_file == t["m_Script"]["m_PathID"], "Wrong script table index")
        check(any(p["component"]["m_PathID"] == i for p in body.data[t["m_GameObject"]["m_PathID"]]["m_Component"]),
              "Orphan component")
    for i in body.ids("Transform"):
        p = body.data[i]["m_Father"]["m_PathID"]
        check(not p or ptr(i) in body.data[p]["m_Children"], "Orphan transform")
    count = len(bone_ids(body))
    check(count == len(body.mesh["m_BindPose"]) == len(body.mesh["m_BoneNameHashes"]), "Skin palette mismatch")
    streams = body.streams()
    check(streams[2].view("<u4")[:, 4:].max() < count, "Bone index out of range")
    check(np.frombuffer(bytes(body.mesh["m_IndexBuffer"]), "<u2").max() < len(streams[0]), "Vertex out of range")
    for i in body.ids("Texture2D"):
        stream = body.data[i]["m_StreamData"]
        check(stream["offset"] + stream["size"] <= len(body.res.bytes), "Texture out of range")


def package(dst, resources, key, mod, path, textures=None):
    cab = "CAB-" + uuid.uuid4().hex
    entry, = dst.ab["m_Container"]
    entry[1]["preloadSize"] = len(dst.ab["m_PreloadTable"])
    dst.ab["m_Container"] = [(key, entry[1])]
    for name, i in (textures or {}).items():
        check(i in dst.ids("Texture2D"), "Invalid material texture")
        index = dst.ab["m_PreloadTable"].index(ptr(i))
        dst.ab["m_Container"].append((name, dict(preloadIndex=index, preloadSize=1, asset=ptr(i))))
    dst.ab["m_Container"].sort(key=lambda pair: pair[0])
    dst.ab["m_Name"] = dst.ab["m_AssetBundleName"] = mod
    for i in dst.ids("Texture2D"):
        stream = dst.data[i]["m_StreamData"]
        if stream["size"]:
            stream["path"] = f"archive:/{cab}/{cab}.resS"
    res = EndianBinaryReader(bytes(resources))
    res.flags = dst.res.flags
    dst.env.file.files = {cab: dst.file, cab + ".resS": res}
    dst.file.name = cab
    dst.file.objects = dict(sorted(dst.obj.items()))
    for i, o in dst.obj.items():
        o.save_typetree(dst.data[i])
    raw = dst.env.file.save(packer="lz4")
    validate(Body(raw), key, textures or ())
    path.write_bytes(raw)


def costume_key(actor, code):
    check(re.fullmatch("[a-z0-9]+", actor) and re.fullmatch("([a-z]+-)?[0-9]{4}", code),
          "Use an actor ID and a four-digit costume number, optionally prefixed by its category")
    if "-" not in code:
        code = "cstm-" + code
    return f"mdl_chr_{actor}-{code}_body"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("actor")
    cli.add_argument("target")
    cli.add_argument("--library", type=Path, default=LIB)
    cli.add_argument("--part", action="append", default=[], metavar="0076:LeftFurisodeA1_S")
    cli.add_argument("--rig-only", action="store_true")
    cli.add_argument("--out", type=Path)
    build(cli.parse_args())


def build(args):
    source = costume_key(args.actor, args.target)
    dst = Body(args.library / source)
    if not args.part:
        for i in dst.ids("MonoBehaviour"):
            t = dst.data[i]
            if "rootBones" in t:
                print("chain", dst.name(i), [dst.name(x["m_PathID"]) for x in t["rootBones"]])
            elif "staticCollider" in t:
                print("static", dst.name(i), i, "mask", t["staticCollider"]["collisionMask"])
            elif any(k in t for k in ("setting", "dynamicCollider")):
                print(dst.data[t["m_Script"]["m_PathID"]]["m_ClassName"], dst.name(i))
        return
    requests = defaultdict(list)
    for part in args.part:
        code, name = part.split(":", 1)
        requests[code.removeprefix("cstm-")].append(name)
    report = {}
    resources = bytearray(dst.res.bytes)
    for code, names in requests.items():
        src = Body(args.library / costume_key(args.actor, code))
        report[code] = combine(src, dst, names, resources, "RC3_" + code + "_", not args.rig_only)
        print(code, {k: v for k, v in report[code].items() if k not in ("nodes", "renamed")})
    if args.out:
        check(args.out.is_dir(), "Select an existing output folder")
        mod = f"rc3.{args.actor}.{args.target}." + uuid.uuid4().hex[:8]
        key = f"assets/mods/{mod}/graft.prefab"
        bundle = mod + ".bundle"
        check(not (args.out / "mod.json").exists(), "Use a separate output folder for each mod")
        package(dst, resources, key, mod, args.out / bundle)
        manifest = dict(schemaVersion=2, runtimeProtocol=1, id=mod, name=mod, version="0.3.3",
                        author="Local RC3", priority=0, enabled=True, buildId=mod,
                        replacements=[dict(source=source, part="body", asset=key, type="GameObject",
                                           bundle=bundle, replaceWholeObject=True)])
        for file, data in (("graft-report.json", report), ("mod.json", manifest)):
            (args.out / file).write_text(json.dumps(data, indent=2), encoding="utf-8")
        print("verified", args.out / bundle)
    return report


if __name__ == "__main__":
    main()
