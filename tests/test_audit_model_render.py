import importlib.util
from pathlib import Path
import struct

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location('audit_model_render', Path(__file__).parents[1]/'tools'/'audit_model_render.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_bc7_ranges_partial_blocks_multiple_strips_and_mips():
    from PIL import Image
    raw = bytes([64] + [0]*15)*64 + bytes([64] + [255]*15)*2
    image = Image.frombytes("RGBA", (7,129), raw, "bcn", 7)
    assert audit.channel_ranges(raw+bytes(16),7,129,25) == list(image.getextrema())
    assert audit.channel_ranges(bytes([1,2,3,4,5,6,7,8]),1,1,4) == [(i,i) for i in range(1,5)]
    with pytest.raises(ValueError, match="Truncated"):
        audit.channel_ranges(raw[:-1],7,129,25)


def test_read_stream_with_alignment():
    channels = [dict(dimension=3,stream=0,offset=0,format=0), dict(dimension=4,stream=1,offset=0,format=2)]
    raw = struct.pack('<3f4x4B12x', 0, 1, 2, 1, 2, 3, 4)
    data = dict(m_Channels=channels,m_VertexCount=1,m_DataSize=raw)
    result = audit.streams({'m_VertexData':data})
    assert result[0].tolist()==[[0,1,2]]
    assert result[1].tolist()==[[1,2,3,4]]
    with pytest.raises(ValueError):
        audit.streams({'m_VertexData':dict(data,m_DataSize=raw[:-1])})


def test_do_not_confuse_outline_color_lut_width_and_depth():
    v = np.array([[1.,0,0]]*2)
    t = np.array([[1.,0,0,1]]*2)
    colors = np.array([[33,16,240,0],[33,17,15,32]],dtype='u1')
    stats = audit.describe(v,t,colors)
    assert stats['colors']==1 and stats['lut']==2
    assert stats['widths']==2 and stats['full']==stats['disabled']==50
    assert stats['depthBias']==2 and stats['rim']==2


def test_installation_is_not_a_draw(tmp_path):
    (tmp_path/'mod-plugin.log').write_text(
        '[BOOT]\nVLActorTransparentPass.Execute FIRED\n[BOOT]\n'
        'Hook installed: VLActorTransparentPass.Execute(probe)\n'
        '[GmiBaked] frame=17 draws=0\n[GmiReflection] frame=18 draws=1\n'
        '[GmiSubmit] frame=18 pass=GmiBakedReflection index=6 mirror=0 renderer=00 name=Geo_Body slot=3\n'
        '[GmiBounds] expand applied=1 extents=0.2/0.3/0.4\n', encoding='utf-8')
    stats = audit.runtime_evidence(tmp_path)
    assert stats['allLogs']['passExecuted']==1
    assert stats['latest']['probeInstalled']==1 and stats['latest']['passExecuted']==0
    assert stats['latest']['bakedSamples']==0 and stats['latest']['mirrorSamples']==1
    assert stats['latest']['submittedSamples']=={'GmiBakedReflection/Geo_Body/3':1}
    assert stats['latest']['boundsApplied']==1 and stats['latest']['boundsFailed']==0
