"""Read authored ActorSwing components from a local model, keeping the solver's column order."""
from collections import defaultdict
from pathlib import Path


def _xyz(v):
    return [float(v[k]) for k in "xyz"]


def _sample(name, t):
    limit, collider = t["limitInfo"], t["dynamicCollider"]
    swing = {k: t[k] for k in (
        "damping", "stiffness", "spring", "mass", "pendulum", "pendulumRange",
        "wind", "rootWeight", "dynamicType", "resetType", "axisAddXToY",
        "axisAddXToZ", "seatDynamicCorrection") if k in t}
    swing.update(useWindGlobalForce=bool(t["useWindGlobalForce"]),
                 useLimit=int(limit["useLimit"]), colliderType=collider["type"],
                 colliderRadius=collider["float_A"], colliderRadiusSub=collider["float_B"],
                 collisionMask=collider["collisionMask"],
                 colliderA=_xyz(collider["vector3_A"]), colliderB=_xyz(collider["vector3_B"]))
    for axis in "XYZ":
        swing["limit" + axis] = [limit["axis" + axis][k] for k in "xy"]
    model = t["modelingTransform"]
    q = model["rotation"]["value"]
    return dict(source=name, position=_xyz(model["position"]),
                rotation=[q[k] for k in "wxyz"], swing=swing,
                referenced=bool(t.get("referenceLimitInfo", {}).get("bone", {}).get("m_PathID")))


def read_profiles(path):
    import UnityPy
    old = UnityPy.config.FALLBACK_UNITY_VERSION
    try:
        UnityPy.config.FALLBACK_UNITY_VERSION = "2022.3.57f1"
        objects = UnityPy.load(str(path)).objects
        tables = {kind: {o.path_id: o.read_typetree() for o in objects if o.type.name == kind}
                  for kind in ("GameObject", "Transform", "MonoBehaviour")}
    finally:
        UnityPy.config.FALLBACK_UNITY_VERSION = old
    def go(t):
        return t["m_GameObject"]["m_PathID"]
    def name(t):
        return tables["GameObject"][go(t)]["m_Name"]
    trs = tables["Transform"]
    parents = {go(t): go(trs[t["m_Father"]["m_PathID"]]) for t in trs.values()
               if t["m_Father"]["m_PathID"] in trs}
    mb = tables["MonoBehaviour"]
    bones = {i: t for i, t in mb.items() if "pendulumRange" in t and "dynamicCollider" in t}
    by_go = {go(t): i for i, t in bones.items()}
    parent = {i: by_go.get(parents.get(go(t))) for i, t in bones.items()}
    children = defaultdict(list)
    for i, p in parent.items():
        children[p].append(i)
    profiles, claimed = [], set()
    # Components are not unique per transform (e.g. two on LeftArm_H).
    colliders = [dict(host=name(t), **t["staticCollider"]) for t in mb.values()
                 if isinstance(t.get("staticCollider"), dict)]

    def add(host, columns, layers):
        if not columns or any(len(c) < 2 for c in columns):
            return
        samples = [[_sample(name(bones[i]), bones[i]) for i in col] for col in columns]
        for col, data in zip(columns, samples):
            for depth,(i, sample) in enumerate(zip(col, data),1):
                sample["donorDepth"]=depth
                if not sample["referenced"]:
                    continue
                ref = bones[i]["referenceLimitInfo"]
                ptr = ref["bone"]
                if not ptr.get("m_FileID") and ptr["m_PathID"] in bones:
                    sample["swing"]["referenceLimit"] = dict(
                        bone=name(bones[ptr["m_PathID"]]),
                        **{key:[bool(ref[key][axis]) for axis in "xyz"] for key in ("min","max")})
            anchor = parents.get(go(bones[col[0]]))
            data[0]["anchor"] = tables["GameObject"].get(anchor, {}).get("m_Name", "")
        profiles.append(dict(asset=Path(path).name, host=host, columns=samples, layers=layers, colliders=colliders))

    for t in mb.values():
        if "rootBones" not in t or "chains" not in t:
            continue
        layers = t["chains"]["layers"]
        roots = [b["m_PathID"] for b in t["rootBones"]]
        claimed.update(roots)
        if not roots or not layers or any(len(l["bones"]) != len(roots) for l in layers):
            continue
        columns = [[l["bones"][j]["m_PathID"] for l in layers] for j in range(len(roots))]
        if any(c[0] != root or any(i not in bones for i in c)
               or any(parent[y] != x for x, y in zip(c, c[1:]))
               for c, root in zip(columns, roots)):
            continue  # never guess layer membership in a ragged, branched or external chain
        add(name(t), columns, [dict(active=bool(l["active"]), around=bool(l["around"]),
                                    radius=l["radius"], smoothing=l.get("smoothing", 0.0))
                               for l in layers])
    # Vanilla ribbons often use dynamic bones without an ActorSwingChain.
    for root in children[None]:
        host = parents.get(go(bones[root]))
        if root in claimed or host is None:
            continue
        col = [root]
        while len(children[col[-1]]) == 1 and children[col[-1]][0] not in col:
            col.append(children[col[-1]][0])
        if not children[col[-1]]:
            add(tables["GameObject"][host]["m_Name"], [col], [])
    return profiles
