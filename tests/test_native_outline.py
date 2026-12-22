from tools.audit_native_outline import audit


def test_coincident_outline_variants_count_once_per_section():
    mesh=dict(m_VertexCount=4, m_Vertices=[0,0,0,1,0,0,0,1,0,0,0,0],
              m_Tangents=[0,0,1,1]*4,m_Normals=[0,0,1]*4,
              m_Colors=[0,0,1,0]*3+[0,16/255,240/255,0],
              m_Indices=[0,1,2,3,1,2],m_SubMeshes=[dict(firstByte=0,indexCount=6)])
    stats=audit(mesh)
    assert stats['seam_groups']==stats['split_ink']==stats['split_width']==1
    assert stats['enabled']==3 and stats['angle_misses']==0
    mesh['m_SubMeshes']=[dict(firstByte=i,indexCount=3) for i in (0,6)]
    assert audit(mesh)['seam_groups']==0
