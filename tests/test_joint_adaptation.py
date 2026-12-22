from PIL import Image


def test_opacity_mips_do_not_average_hidden_rgb_into_visible_cloth():
    from tools.patch_unity_bundle import _texture_chain
    image = Image.new('RGBA',(2,1))
    image.putdata([(255,0,0,255),(0,0,255,0)])
    x = _texture_chain(image,'basecolor',opacity=True)[0]
    assert x[-4:]==bytes((255,0,0,128))
    for semantic in ('packedmask','shadecolor'):
        assert _texture_chain(image,semantic,opacity=True)==_texture_chain(image,semantic)
