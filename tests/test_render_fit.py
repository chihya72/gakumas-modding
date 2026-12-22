import copy
import importlib.util
from pathlib import Path
import numpy as np
from PIL import Image
from tools.patch_unity_bundle import _texture_chain, TextureFormat


def module(name):
    file = Path(__file__).parents[1]/'gakumas_mi'/(name+'.py')
    spec = importlib.util.spec_from_file_location(name,file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fit = module('render_fit')
core = module('core')


def test_hair_seams_and_normal_matching():
    ref = mesh()
    ref['m_Normals'][9:] = [0,0,-1]*3
    ref['m_Colors'][12:] = [1,1,0,1]*3
    ref['m_Tangents'][12:] = [0,0,-1,1]*3
    geo = copy.deepcopy(ref)
    fit.hair_streams(geo, ref, range(6))
    for k in ('m_Colors', 'm_Tangents'):
        assert geo[k] == ref[k]
    geo['m_Vertices'][0] += .001
    geo['m_Normals'][:3] = [0,0,-1]
    fit.hair_streams(geo, ref, range(6))
    assert geo['m_Colors'][:4] == [1,1,0,1]
    geo['m_Colors'][0] = 0
    fit.hair_streams(geo, ref, range(6), [1,0,0,0,0,0])
    assert geo['m_Colors'][:4] == [0,1,0,1]
    with np.testing.assert_raises(ValueError):
        fit.hair_streams(geo, {}, range(6))


def mesh():
    return dict(m_VertexCount=6,m_Vertices=[0,0,0,1,0,0,0,1,0]*2,
                m_Normals=[0,0,1]*6,m_Tangents=[0,0,1,1]*6,
                m_UV0=[0,0,1,0,0,1]*2,m_UV1=[0,1]*6,
                m_Colors=[0,0,1,0]*6,m_Indices=list(range(6)),
                m_SubMeshes=[dict(firstByte=0,indexCount=6)],
                m_Skin=[dict(weight=[1,0,0,0],boneIndex=[0]*4) for i in range(6)])


def test_exact_indexing():
    g=mesh()
    assert fit.compact(g)==(6,3)
    assert g['m_Indices']==[0,1,2,0,1,2]
    g=mesh()
    g['m_Skin'][3]['boneIndex'][0]=1
    g['m_UV1'][8]=.1
    assert fit.compact(g)==(6,5)
    g=mesh()
    g['m_SubMeshes']=[dict(firstByte=i,indexCount=3) for i in (0,6)]
    assert fit.compact(g)==(6,6)
    assert g['m_SubMeshes'][1]['firstVertex']==3


def test_surface_projection_keeps_ink_and_opposite_face():
    ref=mesh()
    ref['m_Colors']=[0,3/255,0,128/255]*6
    g=mesh()
    g['m_Normals'][8]=-1
    fit.transfer(g,ref,'body',masks=[14,0,0,0,0,0])
    rgba=np.rint(np.array(g['m_Colors']).reshape(-1,4)*255).astype(int)
    assert rgba[0].tolist()==[0,0,255,0]  # preserve authored depth AND masked width
    assert rgba[1].tolist()==[0,0,240,0]
    assert rgba[2].tolist()==[0,0,255,0]
    g=mesh()
    g['m_Colors']=[72/255,34/255,63/255,151/255]*6
    fit.transfer(g,ref,'body')
    assert np.rint(np.array(g['m_Colors'])*255).astype(int).tolist()==[72,34,48,151]*6
    g=mesh()
    fit.transfer(g,ref,'hairprop')
    assert np.rint(np.array(g['m_Colors'])*255).astype(int).tolist()==[0,3,0,128]*6


def test_matcher_exact_across_tiles():
    gen=np.random.default_rng(3)
    a,b=gen.normal(size=(510,3)),gen.normal(size=(712,3))
    expected=np.linalg.norm(a[:,None]-b[None],axis=2).argsort(axis=1)[:,:8]
    assert np.array_equal(np.sort(fit._neighbours(a,b)),np.sort(expected))


def test_packed_channels_and_srgb_mips():
    src=Image.new('RGBA',(2,1),(0,0,0,0))
    src.putpixel((1,0),(255,255,255,0))
    for typ,mean in [('packedmask',128),('basecolor',188)]:
        data,fmt,count=_texture_chain(src,typ)
        assert count==2 and fmt==TextureFormat.RGBA32
        assert data[-4:]==bytes((mean,mean,mean,0))
    src=Image.new('RGBA',(256,512),(211,70,12,0))
    src.paste((21,81,161,255),(0,256,256,512))
    data,fmt,count=_texture_chain(src,'packedmask')
    assert count==10 and fmt==TextureFormat.BC7
    atlas,_,n=_texture_chain(src,'packedmask',body_atlas=True)
    assert n==2 and atlas==data[:256*512+128*256]
    import texture2ddecoder as decode
    bgra=decode.decode_bc7(data[:256*512],256,512)
    assert max(abs(x-y) for x,y in zip(bgra[:4],[161,81,21,255]))<=3
    assert max(abs(x-y) for x,y in zip(bgra[-4:],[12,70,211,0]))<=3


def test_capture_role(tmp_path):
    core = module('../tools/frame_analysis')
    stem='0'*16
    (tmp_path/(stem+'-vs.txt')).write_text('// TANGENT 0 xyzw 2 NONE float xyz\n15.937500 0.0666666701')
    (tmp_path/(stem+'-ps.txt')).write_text('sample t0.x t1.x t4.x')
    records=[dict(draw=246,vs=stem,indices=3,vertices=1000,vb1ByteWidth=1),
             dict(draw=245,ps=stem,indices=3,vertices=1000,vb1ByteWidth=1)]
    core._shader_roles(records,tmp_path)
    assert records[0]['shaderRole']=='outline_or_aux'
    assert core._select_main_candidate(records)['draw']==245
    assert core._select_main_candidate(records,requested_draw=246)['draw']==246
