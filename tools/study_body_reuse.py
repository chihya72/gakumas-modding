"""Test exact index reuse, connected islands, coincident vertex normals and shape variation."""
from study_body_outline import *

def read_mesh(path):
    env=UnityPy.load(str(path))
    d=next(d for d in (o.read_typetree() for o in env.objects if o.type.name=='Mesh') if d['m_Name']=='Geo_Body')
    r=d['m_VertexData']; n=r['m_VertexCount']
    a=np.frombuffer(bytes(r['m_DataSize']),'<f4',n*10).reshape(n,10).copy()
    stride=max(c['offset']+c['dimension']*2 for c in r['m_Channels'] if c['stream']==1 and c['dimension'])
    c=np.frombuffer(bytes(r['m_DataSize']),'u1',n*stride,(40*n+15)&~15).reshape(n,stride)[:,:4].astype(int)
    tri=np.frombuffer(bytes(d['m_IndexBuffer']),'<u4' if d['m_IndexFormat'] else '<u2').reshape(-1,3)
    assert all(not section.get('baseVertex',0) for section in d['m_SubMeshes'])
    ink=c[:,0]*16+c[:,1]//16
    w=c[:,2]%16
    # Hook adjacent vertices to smaller component roots, then compress paths.
    root=np.arange(n)
    while True:
        old=root.copy()
        np.minimum.at(root,root[tri].ravel(),np.repeat(root[tri].min(1),3))
        root=root[root]
        if np.array_equal(old,root):break
    stat=Counter()
    root,size=np.unique(root,return_counts=True,return_inverse=True)[1:]
    root=root.ravel()
    for label,x in [('ink',ink),('width',w)]:
        lo,hi=np.full(len(size),4096),np.zeros(len(size),int)
        np.minimum.at(lo,root,x);np.maximum.at(hi,root,x)
        stat['islands']=len(size)
        stat[label+'_flat']=int((lo==hi).sum())
        stat[label+'_flat_v']=int(size[lo==hi].sum())
        stat['points']=n
    group=np.unique(a[:,:3],axis=0,return_inverse=True)[1].ravel()
    normals=unit(a[:,3:6].astype(float));t=unit(a[:,6:9].astype(float))
    def stats(key,candidate):
        dots=(unit(candidate)*t).sum(1)
        for threshold in [1,5,15]:
            stat[key+str(threshold)]=int(((w>0)&(dots<np.cos(np.radians(threshold)))).sum())
    stat['active']=int((w>0).sum())
    # Test a smooth angle normal over positions including cross-material seams.
    pos=a[tri,:3].astype(float)
    f=unit(np.cross(pos[:,1]-pos[:,0],pos[:,2]-pos[:,0]))
    f[(f*normals[tri].sum(1)).sum(1)<0]*=-1
    sums=np.zeros_like(normals)
    local=np.zeros_like(normals)
    for j in range(3):
        u=unit(pos[:,(j+1)%3]-pos[:,j]);v=unit(pos[:,(j+2)%3]-pos[:,j])
        angle=np.arccos(np.clip((u*v).sum(1),-1,1))
        np.add.at(sums,group[tri[:,j]],f*angle[:,None])
        np.add.at(local,tri[:,j],f*angle[:,None])
    stats('all',sums[group])
    # Split opposing shells according to authored normals. Accumulate each
    # neighbour's corner-angle sum if it faces the same hemisphere.
    ids=np.argsort(group);g=group[ids]
    for threshold in [-.5,0,.35]:
        filtered=local.copy()
        for off in range(1,int(np.bincount(g).max())):
            mask=g[:-off]==g[off:]
            i,j=ids[:-off][mask],ids[off:][mask]
            keep=(normals[i]*normals[j]).sum(1)>threshold
            i,j=i[keep],j[keep]
            filtered[i]+=local[j]
            filtered[j]+=local[i]
        stats('cut'+str(threshold)+'_',filtered)
    gc.collect()
    return path.name,stat,tri,a,ink.astype('u2'),w.astype('u1')

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace/libraries/all_body').glob('mdl*'))
    groups={};all_stats=Counter();hold=Counter();matches=Counter();examples=[]
    with ProcessPoolExecutor(max_workers=6) as pool:
        for i,(name,stat,tri,a,ink,width) in enumerate(pool.map(read_mesh,paths)):
            all_stats.update(stat)
            if len(a)%5==0:hold.update(stat)
            group=groups.setdefault((len(tri),len(a)),[])
            for other,ix,b,g,h in group:
                if not np.array_equal(tri,ix):continue
                for key in ['indexed', 'identical' if np.array_equal(a[:,:3],b[:,:3]) else 'reshaped']:
                    matches[key]+=1
                    matches[key+'_vertices']+=len(a)
                    matches[key+'_width']+=int((width==h).sum())
                    matches[key+'_same_width']+=int(np.array_equal(width,h))
                    matches[key+'_ink']+=int((ink==g).sum())
                    matches[key+'_same_ink']+=int(np.array_equal(ink,g))
                    active=(width>0)&(h>0)
                    diff=(unit(a[:,6:9].astype(float))*unit(b[:,6:9].astype(float))).sum(1)<np.cos(np.radians(5))
                    matches[key+'_active']+=int(active.sum())
                    matches[key+'_tan_bad']+=int((active&diff).sum())
                if key=='identical' and (active&diff).any():examples.append((other,name,int((active&diff).sum())))
                break
            group.append((name,tri,a,ink,width))
            if i%100==0:print(i,flush=True)
    print(all_stats,hold,matches,examples[:3])
