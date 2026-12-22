"""Blender integration: no legacy project, external references or saved preferences."""
import bpy
import sys
import tempfile
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
import gakumas_mi
from gakumas_mi import library, core

gakumas_mi.register()
sc = bpy.context.scene
sc.gmi_resource_root = str(root.parent / 'mod-workspace' / 'libraries')
assert not sc.gmi_profile_dir
assert not hasattr(sc, 'gmi_capture_dir')
with tempfile.TemporaryDirectory() as tmp:
    sc.gmi_output_dir = tmp
    sc.gmi_neutral_material = True
    sc.gmi_author = "Offline"
    sc.gmi_package_name = "Local library"
    image = bpy.data.images.new("base", width=512, height=512)
    image.generated_color = (0.7,0.5,0.4,1)
    image.filepath_raw = str(Path(tmp)/'base.png')
    image.file_format = 'PNG'
    image.save()
    sc.gmi_base_color_file = sc.gmi_hairprop_base_color_file = image.filepath_raw
    for kind, code in [('body','0167'), ('hair','0114')]:
        sc.gmi_component_id = kind
        sc.gmi_package_id = 'test.library.' + kind
        asset = 'mdl_chr_hmsz-cstm-' + code + '_' + kind
        sc.gmi_body_resource = asset
        assert library.profile_asset(sc) == asset
        assert bpy.ops.gmi.prepare_target() == {'FINISHED'}
        assert not sc.gmi_profile_dir
        for obj in list(sc.objects):
            if obj.get("gmi_reference_asset") != asset:
                continue
            model = obj.copy()
            model.data = obj.data.copy()
            del model["gmi_weighted_reference"]
            del model["gmi_reference_asset"]
            sc.collection.objects.link(model)
            if obj["gmi_component_id"] == 'hairprop':
                sc.gmi_hairprop_object = model
            else:
                sc.gmi_author_object = model
                bpy.context.view_layer.objects.active = model
        if kind == 'hair':
            assert sc.gmi_hairprop_object
        assert bpy.ops.gmi.export_bundle_source(also_patch=True) == {'FINISHED'}
        out = Path(tmp)/sc.gmi_package_id
        assert (out/(sc.gmi_package_id+'.bundle')).stat().st_size > 1000
        assert asset in (out/'mod.json').read_text(encoding='utf8')
        print('LIBRARY_OK', bpy.app.version_string, asset)
