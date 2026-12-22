import importlib.util
from pathlib import Path

import numpy as np
import pytest


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1]/"gakumas_mi"/(name+".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


core = load("core")


def test_packed_fields_preserve_spare_nibbles():
    src = [n/255 for n in (0x12,0x34,0x56,0x78)]
    ink = [n/255 for n in (0xab,0xcd,0xef,0x98)]
    merge = lambda mask: tuple(round(v*255) for v in core.merge_packed_color(src,ink,mask))
    assert merge(1) == (0xab,0xc4,0x56,0x78)
    assert merge(4) == (0x12,0x34,0x5f,0x78)
    assert merge(15) == (0xab,0xcd,0x5f,0x98)


def test_no_cross_border_bleed():
    uv=np.array([[[0,.3],[0,.7],[.14,.5]]])
    ids=core.rasterize_material_ids(uv,[5],16,dilate=1)
    ao=core.rasterize_vertex_scalar(uv,np.ones((1,3)),16,dilate=1)
    assert (ids[:,0]>=0).any() and (ids[:,-1]<0).all()
    assert np.isfinite(ao[:,0]).any() and np.isnan(ao[:,-1]).all()
