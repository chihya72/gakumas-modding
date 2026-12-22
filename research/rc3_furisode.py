"""Offline left sleeve graft probe. Run with python -B. No game or file writes."""
from pathlib import Path
import json
import sys
import numpy as np
import UnityPy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gakumas_mi"))
from native_swing import read_profiles

LIB = ROOT.parent / "mod-workspace" / "libraries"


def load(code):
    key = f"mdl_chr_hmsz-cstm-{code}_body"
    folder = LIB / "assetstudio-body-json" / key
    mesh, rig = [json.loads((folder / f"Geo_Body{s}.json").read_text("utf-8-sig"))
                 for s in ("", ".skeleton")]
    nodes, palette, binds = {}, {}, {}
    for item in rig["nodes"]:
        name, parent, idx = item["name"], item["parent"], item["weightedIndex"]
        assert name not in nodes
        mat = np.eye(4)
        q = np.array(item["localRotation"])
        x, y, z, w = q / np.linalg.norm(q)
        k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
        mat[:3, :3] = (np.eye(3) + 2 * (w * k + k @ k)) @ np.diag(item["localScale"])
        mat[:3, 3] = item["localPosition"]
        nodes[name] = (rig["nodes"][parent]["name"] if parent >= 0 else None, mat)
        if idx is not None:
            palette[idx] = name
            b = mesh["m_BindPose"][idx]
            binds[name] = np.array([[b[f"M{j}{i}"] for j in range(4)] for i in range(4)])
    pos = np.array(mesh["m_Vertices"]).reshape(len(mesh["m_Skin"]), -1)[:, :3]
    weights = [{palette[i]: w for i, w in zip(t["boneIndex"], t["weight"]) if w > 0}
               for t in mesh["m_Skin"]]
    return nodes, binds, pos, weights, read_profiles(LIB / "all_body" / key), np.array(mesh["m_Indices"]).reshape(-1, 3)


def world(nodes, motion):
    result = {None: np.eye(4)}
    def visit(name):
        if name not in result:
            parent, local = nodes[name]
            result[name] = visit(parent) @ local
            if name in motion:
                result[name] = result[name] @ motion[name]
        return result[name]
    for n in nodes:
        visit(n)
    return result


def drivers(asset, hosts):
    tables = {o.path_id: o.read_typetree() for o in UnityPy.load(str(LIB / "all_body" / asset)).objects
              if o.type.name in ("Transform", "GameObject", "MonoBehaviour")}
    def name(t):
        if "m_GameObject" not in t:
            return t["m_Name"]
        return tables[t["m_GameObject"]["m_PathID"]]["m_Name"]
    for t in tables.values():
        if "setting" in t and name(t) in hosts:
            refs = {k: name(tables[v["m_PathID"]]) for k, v in t["setting"].items()
                    if isinstance(v, dict) and v.get("m_PathID") and not v["m_FileID"]}
            yield name(t), refs


def run():
    UnityPy.config.FALLBACK_UNITY_VERSION = "2022.3.57f1"
    src, bind, xyz, weights, profiles, faces = load("0076")
    group, = [p for p in profiles if p["columns"][0][0]["source"] == "LeftFurisodeA1_S"]
    names = [s["source"] for col in group["columns"] for s in col]
    dynamic = [n for n in names if n in bind]
    tree = set()
    for name in dynamic:
        while name != "LeftArm":
            tree.add(name)
            name = src[name][0]
    refs = dict(drivers(group["asset"], tree))
    print("drivers", refs, "tips", sorted(set(names) - set(src)))
    donor_w = np.array([[w.get(n, 0) for n in dynamic] for w in weights])
    influence = donor_w.sum(1) > 0
    print("weighted donor vertices", influence.sum())
    patch = faces[influence[faces].any(1)]
    vids = np.unique(patch)
    support = set().union(*(weights[i] for i in vids))
    print("donor patch", len(vids), len(patch), "faces")
    for col in group["columns"]:
        tip = col[-1]
        parent = col[-2]["source"]
        if tip["source"] not in src:
            frame = np.eye(4)
            frame[:3, 3] = tip["position"]
            w, x, y, z = tip["rotation"]
            k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
            frame[:3, :3] = np.eye(3) + 2 * (w * k + k @ k)
            src[tip["source"]] = parent, np.linalg.solve(world(src, {})[parent], frame)
            tree.add(tip["source"])
    mask, = {s["swing"]["collisionMask"] for c in group["columns"] for s in c}
    def hits(p):
        return [v for v in p["colliders"] if v["collisionMask"] & mask]
    for code, sleeve in [("0059", "LeftSleeve"), ("0181", "LeftForeArmSleeve")]:
        dst, db, pos, skin, target, _ = load(code)
        assert not tree.intersection(dst)
        dst.update({n: src[n] for n in tree})
        for n in support:
            while n not in dst:
                dst[n] = src[n]
                n = src[n][0]
        print("shared supporting bones", sorted(support - tree))
        missing = {v for ref in refs.values() for v in ref.values()} - dst.keys()
        assert not missing, missing
        present = hits(target[0])
        print(code, "copied", len(tree), "mask matches", len(present),
              "exact collider records", sum(c in present for c in hits(group)), "/", len(hits(group)))
        ids = [i for i, w in enumerate(skin) if any(n.startswith(sleeve) for n in w)]
        distances = np.linalg.norm(pos[ids, None] - xyz[influence], axis=2)
        ix = distances.argmin(1)
        dist = distances.min(1)
        print("candidate verts", len(ids), "nearest mm p50/p95/max",
              np.round(np.percentile(dist, [50, 95, 100]) * 1000, 2))
        # Replace only the target sleeve contribution. Preserve every body influence.
        new = []
        for i, row in zip(ids, donor_w[influence][ix]):
            base = {n: w for n, w in skin[i].items() if not n.startswith(sleeve)}
            budget = sum(skin[i].values()) - sum(base.values())
            base.update({n: budget * w / row.sum() for n, w in zip(dynamic, row) if w})
            new.append(base)
        print("over 4 weights", sum(len(w) > 4 for w in new),
              "used", sorted(set().union(*new).intersection(dynamic)))
        # Compare identical synthetic joint rotations. This does not run Unity solvers.
        err = surface_error = 0
        vertices = np.c_[xyz[vids], np.ones(len(vids))]
        def deform(matrices):
            return sum(np.array([weights[i].get(n, 0) for i in vids])[:, None] *
                       (vertices @ (matrices[n] @ bind[n]).T) for n in support)
        for angle in (-60, 0, 60):
            rot = np.eye(4)
            c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
            rot[:2, :2] = [[c, -s], [s, c]]
            pose = {"LeftArm": rot, group["host"]: rot, dynamic[0]: rot,
                    "LeftForeArm": rot, dynamic[-1]: rot}
            u, v = world(src, pose), world(dst, pose)
            err = max(err, max(np.abs((u[n] - v[n]) @ bind[n]).max() for n in dynamic))
            surface_error = max(surface_error, np.linalg.norm(deform(u) - deform(v), axis=1).max())
        print("matrix delta", err, "patch max error mm", surface_error * 1000)
        # Synthetic local deflection relative to rest, with no bind-space jump.
        rest = world(dst, {})
        moved = world(dst, {col[0]["source"]: rot for col in group["columns"]})
        delta = {n: (moved[n] - rest[n]) @ np.linalg.inv(rest[n]) for n in dynamic}
        disp = [sum(w.get(n, 0) * (delta[n] @ np.r_[pos[i], 1]) for n in dynamic)
                for i, w in zip(ids, new)]
        print("60deg displacement mm p50/max", np.round(np.percentile(
            np.linalg.norm(disp, axis=1), [50, 100]) * 1000, 2))


if __name__ == "__main__":
    run()
