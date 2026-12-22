import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from tools.patch_unity_bundle import TextureFormat, _assign_export_cab, _encode_texture, _pack_vertex_data, _resolve_hash_bone_names


def test_same_template_exports_have_independent_directory_entries():
    old = "CAB-" + "0" * 32
    names = set()
    for _ in range(2):
        file = SimpleNamespace(name=old)
        bundle = SimpleNamespace(files={old: file})
        name = _assign_export_cab(bundle, file)
        assert bundle.files == {name: file} and file.name == name
        assert name != old and name.startswith("CAB-") and len(name) == 36
        names.add(name)
    assert len(names) == 2


def test_rgb_placeholder_preserves_replacement_alpha():
    image = Image.new("RGBA", (3, 1), (12, 34, 56, 255))
    data, fmt = _encode_texture(image, TextureFormat.RGB24)
    assert fmt == TextureFormat.RGB24
    assert data == image.convert("RGB").tobytes()
    image.putpixel((0, 0), (11, 22, 33, 128))
    image.putpixel((1, 0), (44, 55, 66, 0))
    data, fmt = _encode_texture(image, TextureFormat.RGB24)
    assert fmt == TextureFormat.RGBA32
    assert data == image.tobytes()


def test_hash_bone_name_resolution():
    sidecar = {
        "rootBone": "bone_101",
        "bones": [
            {"name": "bone_101", "parentIndex": -1},
            {"name": "bone_202", "parentName": "bone_101"},
            {"name": "Hips", "parentIndex": -1},
        ],
        "extraSwingBones": [
            {"name": "bone_202_End", "parentName": "bone_202"},
        ],
    }
    assert _resolve_hash_bone_names(
        sidecar, {101: "DressRoot", 202: "DressTip"}
    ) == 2
    assert sidecar["rootBone"] == "DressRoot"
    assert [item["name"] for item in sidecar["bones"]] == [
        "DressRoot", "DressTip", "Hips"
    ]
    assert sidecar["bones"][1]["parentName"] == "DressRoot"
    assert sidecar["extraSwingBones"][0]["parentName"] == "DressTip"


def test_unresolved_hash_bones_are_valid_carrier_names():
    sidecar = {
        "rootBone": "Hips",
        "bones": [{"name": "Hips"}, {"name": "bone_303"}],
    }
    assert _resolve_hash_bone_names(sidecar, {101: "DressRoot"}) == 0
    assert sidecar["bones"][1]["name"] == "bone_303"


def test_template_stream_pack():
    channels = [{"stream": 0, "offset": 0, "format": 0, "dimension": 3},
                {"stream": 0, "offset": 12, "format": 0, "dimension": 3},
                {"stream": 0, "offset": 24, "format": 0, "dimension": 4},
                {"stream": 1, "offset": 0, "format": 2, "dimension": 4},
                {"stream": 1, "offset": 4, "format": 0, "dimension": 2},
                *({"stream": 0, "offset": 0, "format": 0, "dimension": 0} for _ in range(7)),
                {"stream": 2, "offset": 0, "format": 0, "dimension": 4},
                {"stream": 2, "offset": 16, "format": 10, "dimension": 4}]
    geo = {
        "m_VertexCount": 1,
        "m_Vertices": [1, 2, 3], "m_Normals": [0, 1, 0],
        "m_Tangents": [1, 0, 0, 1], "m_Colors": [0, 0.5, 1, 0],
        "m_UV0": [0.25, 0.75],
        "m_Skin": [{"weight": [0.75, 0.25, 0, 0], "boneIndex": [4, 2, 0, 0]}],
    }
    packed = _pack_vertex_data(channels, geo)
    assert len(packed) == 96
    assert packed[48:52] == bytes([0, 128, 255, 0])


if __name__ == "__main__":
    test_same_template_exports_have_independent_directory_entries()
    test_template_stream_pack()
    test_hash_bone_name_resolution()
    print("unity bundle patch contract OK")
