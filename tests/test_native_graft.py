"""Integration checks with the optional local asset library. No exported files."""
from pathlib import Path
import importlib.util
import pytest


@pytest.fixture(scope="module")
def graft():
    pytest.importorskip("UnityPy")
    script = Path(__file__).resolve().parents[1] / "tools" / "native_graft.py"
    spec = importlib.util.spec_from_file_location("native_graft", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for key in ("0000", "0059", "0076", "0181"):
        if not (module.LIB / module.costume_key("hmsz", key)).is_file():
            pytest.skip("requires local HMSZ body library")
    return module


def body(graft, code):
    return graft.Body(graft.LIB / graft.costume_key("hmsz", code))


def test_shared_roots_and_multiple_donors(graft):
    target = body(graft, "0059")
    resources = bytearray(target.res.bytes)
    before = set(target.ids("MonoBehaviour"))
    graft.combine(body(graft, "0000"), target, ["LeftBackCloth1_S"], resources, "A_")
    added = [target.data[i] for i in set(target.ids("MonoBehaviour")) - before]
    assert sum("dynamicCollider" in t for t in added) == 56
    assert sum("rootBones" in t for t in added) == 3
    assert sum(bool(t.get("referenceLimitInfo", {}).get("bone", {}).get("m_PathID")) for t in added) == 16
    result = graft.combine(body(graft, "0076"), target,
                           ["LeftFurisodeA1_S", "LeftFurisodeB1_S"], resources, "B_")
    assert result["colliders"] == 6
    bit = result["masks"][256]
    for tag, count in (("dynamicCollider", 8), ("staticCollider", 6)):
        assert sum(bool(target.data[i].get(tag, {}).get("collisionMask", 0) & bit)
                   for i in target.ids("MonoBehaviour")) == count


def test_independent_collider(graft):
    src, dst = body(graft, "0076"), body(graft, "0181")
    collider, = [i for i in src.ids("MonoBehaviour") if src.name(i) == "Spine2" and
                 src.data[i].get("staticCollider", {}).get("collisionMask") == 256]
    result = graft.combine(src, dst, [f"static={collider}>LeftForeArmSleeve2_S"],
                           bytearray(dst.res.bytes), "TEST_")
    bit, = result["masks"].values()
    assert result["vertices"] == 0
    assert sorted((dst.name(i), tag) for i in dst.ids("MonoBehaviour")
                  for tag in ("dynamicCollider", "staticCollider")
                  if dst.data[i].get(tag, {}).get("collisionMask", 0) & bit) == [
        ("LeftForeArmSleeve2_S", "dynamicCollider"), ("Spine2", "staticCollider")]


@pytest.mark.parametrize("code", ["0011", "0023"])
def test_native_base_replaces_skirt_without_duplicate_drivers(graft, code):
    if not (graft.LIB / graft.costume_key("hmsz", code)).is_file():
        pytest.skip("requires local skirt resources")
    from copy import deepcopy
    dst, src = body(graft, code), body(graft, "0181")
    original = dict(dst.tr)
    old = {graft.physics_key(dst,i):i for i in dst.ids("MonoBehaviour")}
    rest = deepcopy(dst.mesh["m_BindPose"])
    values = {graft.physics_key(src,i):deepcopy(src.data[i]) for i in src.ids("MonoBehaviour")}
    result = graft.combine(src,dst,["LeftFrontSkirt1_S"],bytearray(dst.res.bytes),"GMI_0181_",False)
    assert len(result["reused"]) == 40 and result["replaced"] == 41
    assert all(dst.tr[k] == i for k,i in original.items())
    assert dst.mesh["m_BindPose"] == rest
    drivers = [i for i in dst.ids("MonoBehaviour")
               if graft.physics_key(dst,i)[2] == "ActorAnimationQuartzDriverSkirtBone"]
    assert len(drivers) == 8
    for i in drivers:
        k = graft.physics_key(dst,i)
        assert old[k] == i
        assert dst.data[i]["setting"]["limitMax"] == values[k]["setting"]["limitMax"]
    assert all(q["m_PathID"] in dst.obj for t in dst.data.values() for q in graft.refs(t))


def test_costume_categories(graft):
    assert graft.costume_key("hmsz", "0000") == graft.costume_key("hmsz", "cstm-0000")
    assert graft.costume_key("hmsz", "schl-0000") != graft.costume_key("hmsz", "0000")
    with pytest.raises(ValueError):
        graft.costume_key("hmsz", "amao-cstm-0061")
