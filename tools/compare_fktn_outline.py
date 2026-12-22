"""DMM 2026-07-14 fktn 0119. Compare original Unity streams to draw 240."""
from pathlib import Path
import numpy as np
import UnityPy

P=Path(__file__).resolve().parents[2]/'mod-workspace'
q=next((P/'sources/IP').rglob('000240-vb0=143800eb-vs=e0ceaa854f457e74-ps=58352a72263d897c.buf')).parent
def read(draw,key):
    return next(q.glob(f'{draw:06}-{key}=*.buf')).read_bytes()

UnityPy.config.FALLBACK_UNITY_VERSION='2022.3.57f1'
e=UnityPy.load(str(P/'libraries/all_body/mdl_chr_fktn-cstm-0119_body'))
d=next(o.read_typetree() for o in e.objects if o.type.name=='Mesh' and o.read_typetree()['m_Name']=='Geo_Body')
r=d['m_VertexData']
n=r['m_VertexCount']
assert n==16781
assert [(c['stream'],c['offset'],c['format'],c['dimension']) for c in r['m_Channels'] if c['dimension']]==[(0,0,0,3),(0,12,0,3),(0,24,0,4),(1,0,2,4),(1,4,1,2),(1,8,1,2),(2,0,0,4),(2,16,10,4)]
raw=bytes(r['m_DataSize'])
for j in [227,233,250]:
    for k in ['ib','vb0','vb1']:
        assert read(j,k)==read(240,k)
assert read(240,'ib')==bytes(d['m_IndexBuffer'])
ids=np.unique(np.frombuffer(read(240,'ib'),'<u2')[:69108])
v=np.frombuffer(read(240,'vb0'),'<f4').reshape(n,10)
c=np.frombuffer(read(240,'vb1'),'u1').reshape(n,12)
orig=np.frombuffer(raw,'<f4',n*10).reshape(n,10)
off=(40*n+15)&~15
col=np.frombuffer(raw,'u1',n*12,off).reshape(n,12)
off+=(12*n+15)&~15
skin=np.frombuffer(raw,[('w','<4f'),('idx','<4u4')],n,off)
print('draw vertices',len(ids),'all',n,'VB1 byte differences',np.sum(c!=col),'color bytes',np.sum(c[:,:4]!=col[:,:4]),'W',np.sum(v[:,9]!=orig[:,9]))
def angle(a,b):
    return np.degrees(np.arctan2(np.linalg.norm(np.cross(a,b),axis=1),(a*b).sum(1)))
def report(a,b):
    x=angle(a.astype(float),b.astype(float))
    for rows in [ids,np.arange(n)]:
        print(len(rows),'angle median/p95/max',np.percentile(x[rows],[50,95,100]),'over .01 deg',sum(x[rows]>.01),'max abs',abs(a[rows]-b[rows]).max())
report(orig[:,6:9],v[:,6:9])
def design(vec):
    x=np.zeros((n,len(d['m_BindPose']),3))
    np.add.at(x,(np.arange(n)[:,None],skin['idx']),skin['w'][:,:,None]*vec[:,None,:].astype(float))
    return x.reshape(n,-1)
# Learn the common weighted linear transform from normals only. No tangent in fit.
a=design(orig[:,3:6])
mat,_,rank,_=np.linalg.lstsq(a,v[:,3:6],rcond=1e-6)
print('rank',rank,a.shape[1],'normal error',abs(a@mat-v[:,3:6]).max())
pred=design(orig[:,6:9])@mat
report(pred,v[:,6:9])
