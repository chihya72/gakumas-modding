import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as Record

import numpy as np
import pytest


def load(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).parents[1]/(name+'.py'))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


w=load("gakumas_mi/wardrobe")
swing=load("gakumas_mi/native_swing")
verify=load("tools/verify_ab_package")


def test_preserve_connected_strands():
    assert w.sections(range(6),[(0,1),(2,3),(1,4),(2,5),(1,77)])==[[0,1,4],[2,3,5]]
    parents={"root":None,"a":"root","b":"root","c":"a"}
    assert list(w.strand_paths(parents,set(parents)))==[["a","c"],["b"],["root"]]
    assert w.family("LeftElbow_1")==""
    assert w.family("Spine_Bow_L")=="ribbon"
    assert w.family("スカートA")=="skirt"


def test_four_weights_after_aliases():
    rows=[Record(index=i,groups=[Record(group=k,weight=.2) for k in range(n)]) for i,n in enumerate([5,6,0])]
    result=w.review_weights(rows,dict(enumerate("abcdef")),{"b":"a"},"acdef")
    assert result["truncated"]==[1] and result["merged"]==[0,1]
    assert result["unbound"]==[2]
    assert result["maxLoss"]==pytest.approx(1/6)


def test_motion_does_not_compare_across_reset_or_quaternion_sign():
    def line(frame,t0):
        rows=[]
        for i in range(4):
            a=[0,0,np.sin(i*.1),np.cos(i*.1)]
            rows.append(",".join(map(str,[t0+i/60,*a,1+i,0,0,*(-np.array(a)),5+i,0,0])))
        return f"[SwingFrame] 1 {frame} mod donor tip "+";".join(rows)+";"
    stats=w.motion_summary(["[SwingPairs] id=1 paired=1 requested=2",line(4,0),line(8,2)])[0]
    assert stats["frames"]==4 and stats["paired"]==(1,2)
    assert stats["angleError"]==[0,0,0] and stats["positionErrorMm"]==[0,0,0]
    assert stats["localAngle"]==[0,0,0]


def test_each_renderer_reads_its_own_skeleton(tmp_path):
    rules=[]
    for n in ("Hair","Clip"):
        rules.append(dict(source=n,skeleton=n+".json",rendererId=n,modRenderer=n))
        (tmp_path/(n+".json")).write_text(json.dumps(dict(runtimeProtocol=1,buildId=n,bones=[])))
        (tmp_path/(n+".geojson.txt")).write_text("{}")
    rep=dict(part="hair",renderers=rules)
    (tmp_path/"mod.json").write_text(json.dumps(dict(buildId="Hair",runtimeProtocol=1,replacements=[rep])))
    result=verify.verify_package(tmp_path)
    assert len(result["renderers"])==2
    assert result["renderers"][0]["handshake"]["sidecarBuildId"]=="Hair"
    assert result["renderers"][1]["handshake"]["sidecarBuildId"]=="Clip"
    assert any("Clip:" in e and "buildId" in e for e in result["errors"])
