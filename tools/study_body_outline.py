"""Read original serialized body meshes, material texture references and BC7 maps."""
from pathlib import Path
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gc, sys
import numpy as np
import UnityPy, texture2ddecoder
UnityPy.config.FALLBACK_UNITY_VERSION='2022.3.57f1'

def unit(x):
    return x/np.maximum(np.linalg.norm(x,axis=-1,keepdims=True),1e-12)

def image(e,d):
    s=d['m_StreamData']
    w,h=d['m_Width'],d['m_Height']
    if s['size']:
        r=e.file.files[s['path'].split('/')[-1]]
        r.Position=s['offset']
        raw=bytes(r.read_bytes(s['size']))
    else:
        raw=bytes(d['image data'])
    fmt=d['m_TextureFormat']
    if fmt==4:
        return np.frombuffer(raw,'u1',h*w*4).reshape(h,w,4)
    decode={25:texture2ddecoder.decode_bc7,10:texture2ddecoder.decode_bc1,12:texture2ddecoder.decode_bc3}[fmt]
    return np.frombuffer(decode(raw,w,h),'u1').reshape(h,w,4)[:,:,[2,1,0,3]]

def sample(tex,uv):
    h,w=tex.shape[:2]
    x,y=(uv*[w,h]-.5).T
    i,j=np.floor(x).astype(int),np.floor(y).astype(int)
    u,v=(x-i)[:,None],(y-j)[:,None]
    return np.rint(sum(tex[(j+b)%h,(i+a)%w]*dx*dy for a,dx in enumerate((1-u,u)) for b,dy in enumerate((1-v,v)))).astype(int)

def rgb(x):
    return x[:,0]*256+x[:,1]*16+x[:,2]

def load(path,base_only=False,with_skin=False):
    e=UnityPy.load(str(path))
    obj={o.path_id:o for o in e.objects}
    def of(kind):
        return (o.read_typetree() for o in obj.values() if o.type.name==kind)
    d=next(x for x in of('Mesh') if x['m_Name']=='Geo_Body')
    r=d['m_VertexData']
    n=r['m_VertexCount']
    channels=r['m_Channels']
    raw=bytes(r['m_DataSize'])
    assert [(c['stream'],c['offset'],c['format'],c['dimension']) for c in channels[:5]]==[(0,0,0,3),(0,12,0,3),(0,24,0,4),(1,0,2,4),(1,4,1,2)]
    a=np.frombuffer(raw,'<f4',n*10).reshape(-1,10)
    stride=max(c['offset']+c['dimension']*2 for c in channels if c['stream']==1 and c['dimension'])
    z=np.frombuffer(raw,'u1',n*stride,(n*40+15)&~15).reshape(n,stride)
    uv=z[:,4:8].copy().view('<f2').astype(float)
    colors=z[:,:4].astype(int)
    ix=np.frombuffer(bytes(d['m_IndexBuffer']),'<u4' if d['m_IndexFormat'] else '<u2')
    materials=next(x['m_Materials'] for x in of('SkinnedMeshRenderer') if obj[x['m_Mesh']['m_PathID']].read_typetree()['m_Name']=='Geo_Body')
    rows=[]
    for k,part in enumerate(d['m_SubMeshes']):
        start=part['firstByte']//ix.itemsize
        tri=ix[start:start+part['indexCount']].reshape(-1,3)+part.get('baseVertex',0)
        ids=np.unique(tri)
        if not len(ids):continue
        maps=[]
        mat=obj[materials[k]['m_PathID']].read_typetree() if k<len(materials) and materials[k]['m_PathID'] in obj else None
        if mat:
            refs=dict(mat['m_SavedProperties']['m_TexEnvs'])
            for key in ('_BaseMap','_DefMap','_ShadeMap'):
                ref=refs.get(key,{}).get('m_Texture',{})
                if ref.get('m_FileID')!=0 or ref.get('m_PathID') not in obj:break
                tex=image(e,obj[ref['m_PathID']].read_typetree())
                maps.append(sample(tex,uv[ids]))
                if base_only:break
        rows.append((int(mat['m_Name']=='m_bdyco') if mat else 2,tri,ids,maps))
    if with_skin:
        assert [(c['stream'],c['offset'],c['format'],c['dimension']) for c in channels[12:14]]==[(2,0,0,4),(2,16,10,4)]
        offset=((40*n+15)&~15)+((stride*n+15)&~15)
        stream=np.frombuffer(raw,'<f4',8*n,offset).reshape(n,8)
        return a,colors,rows,(stream[:,:4],stream[:,4:].view('<u4'))
    return a,colors,rows

def tangent(a,tri,ids,width):
    p=a[:,:3].astype(float)
    t=unit(a[ids,6:9].astype(float))
    x=p[tri]
    face=unit(np.cross(x[:,1]-x[:,0],x[:,2]-x[:,0]))
    face[(face*a[tri,3:6].sum(1)).sum(1)<0]*=-1
    angles=[]
    for j in range(3):
        u=unit(x[:,(j+1)%3]-x[:,j]);v=unit(x[:,(j+2)%3]-x[:,j])
        angles.append(np.arccos(np.clip((u*v).sum(1),-1,1)))
    active=width>0
    def err(vec):
        cos=(unit(vec)*t).sum(1)
        return (cos[:,None]<np.cos(np.radians([.1,1,5,15]))).astype(int)
    stats=[err(a[ids,3:6])]
    for prec in [None,9,5,4]:
        if prec is None:
            group=np.arange(len(p))
        else:
            points=p if prec==9 else p.round(prec)
            group=np.unique(points,axis=0,return_inverse=True)[1].ravel()
        acc=np.zeros_like(p)
        for j in range(3):
            np.add.at(acc,group[tri[:,j]],face*angles[j][:,None])
        stats.append(err(acc[group[ids]]))
    return np.stack([s[active].sum(0) for s in stats]),active.sum()

def run(path):
    try:
        a,c,rows=load(path)
        stats=Counter();hits=np.zeros((5,4),int);edges=Counter();pack=[]
        for k,tri,ids,maps in rows:
            ink=c[:,0]*16+c[:,1]//16
            w=c[:,2]%16
            hit,n=tangent(a,tri,ids,w[ids])
            hits+=hit;stats['active']+=int(n)
            stats['sections']+=1
            stats['points']+=len(ids)
            stats['mapped']+=len(ids)*(len(maps)==3)
            for label,values in [('ink',ink),('width',w)]:
                delta=np.ptp(values[tri],axis=1)
                edges[label]+=len(delta)
                edges[label+'_flat']+=int(sum(delta==0))
                edges[label+'_mixed']+=int(sum(delta>1))
            g=ink[ids];h=w[ids]
            tag=(c[ids,1]%16)*256+(c[ids,2]//16)*16+c[ids,3]//16
            packed=np.column_stack((g,h,tag,np.full(len(ids),k),*(maps if len(maps)==3 else [np.full((len(ids),4),256)]*3)))
            pack.append(packed.astype('u2'))
        return stats,hits,edges,np.vstack(pack),len(a)
    except Exception as exc:
        return path.name,repr(exc)
    finally:
        gc.collect()

def evaluate(rows):
    hits=sum(r[1] for r in rows)
    s=sum((r[0] for r in rows),Counter());e=sum((r[2] for r in rows),Counter())
    print(len(rows),s,e,'errors .1/1/5/15 deg',np.round(hits*100/s['active'],3))
    x=np.vstack([r[3] for r in rows])
    g,h,tag,k=x[:,:4].T
    print('inks',len(np.unique(g)),[(hex(int(i)),int(n)) for i,n in Counter(g).most_common(16)])
    print('width',np.bincount(h))
    for m in (0,1,2):
        z=k==m
        if z.any():print('slot',m,z.sum(),np.bincount(h[z],minlength=16))
    print('palette',np.percentile([len(np.unique(r[3][:,0])) for r in rows],[0,50,90,100]))

def predict(train,test):
    def features(rows):
        x=np.vstack([r[3] for r in rows]);x=x[x[:,4]<256].astype('i4')
        g,h,tag,k=x[:,:4].T
        base,mask,shade=[x[:,j:j+4] for j in (4,8,12)]
        return (g,h),dict(slot=k,controls=tag+4096*k,base=rgb(base[:,:3]//16),shade=rgb(shade[:,:3]//16),
            mask=rgb(mask[:,:3]//16),maskA=mask[:,3],baseA=base[:,3],shadeA=shade[:,3],
            combined=rgb(base[:,:3]//32)*8192+tag+4096*k)
    y,f=features(train);z,b=features(test)
    print('texture holdout',len(y[0]),len(z[0]))
    for i in [0,1]:
        mode=int(np.bincount(y[i]).argmax())
        for key,v in f.items():
            u,c=np.unique(v.astype('int64')*4096+y[i],return_counts=True)
            order=c.argsort()
            lut=np.full(max(v.max(),b[key].max())+1,mode,dtype='i4')
            lut[u[order]//4096]=u[order]%4096
            guess=lut[b[key]]
            print(i,key,round(np.mean(guess==z[i])*100,2),round(np.mean(abs(guess-z[i])) if i else np.mean([np.mean(abs((guess>>s)%16-(z[i]>>s)%16)) for s in (8,4,0)]),3))

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace/libraries/all_body').glob('mdl*'))
    with ProcessPoolExecutor(max_workers=6) as pool:
        results=[]
        for j,r in enumerate(pool.map(run,paths)):
            if len(r)==2:print('ERROR',r,flush=True)
            else:results.append(r)
            if j%100==0:print(j,flush=True)
    evaluate(results)
    train=[r for r in results if r[-1]%5]
    test=[r for r in results if not r[-1]%5]
    print('by vertex count',len(train),len(test))
    evaluate(test)
    predict(train,test)
