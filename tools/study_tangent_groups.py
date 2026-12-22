"""Tangent experiments on original body ABs. No mesh or addon writes."""
from study_body_outline import *

def groups(n,i,j):
    parent=np.arange(n)
    while True:
        a,b=parent[i],parent[j]
        if np.array_equal(a,b):return parent
        np.minimum.at(parent,np.maximum(a,b),np.minimum(a,b))
        parent=parent[parent]

def dot(a,b):
    return (a*b).sum(-1)

def faces(p,tri):
    pos=p[tri]
    f=unit(np.cross(pos[:,1]-pos[:,0],pos[:,2]-pos[:,0]))
    u=unit(np.roll(pos,-1,axis=1)-pos)
    angle=np.arccos(np.clip(-dot(u,np.roll(u,1,axis=1)),-1,1))
    return f,angle

def acc(n,tri,x):
    a=np.zeros((n,3))
    np.add.at(a,tri.ravel(),x.reshape(-1,3))
    return a

def run(path):
    env=UnityPy.load(str(path))
    d=next(x for x in (o.read_typetree() for o in env.objects if o.type.name=='Mesh') if x['m_Name']=='Geo_Body')
    r=d['m_VertexData']; n=r['m_VertexCount']
    raw=bytes(r['m_DataSize'])
    a=np.frombuffer(raw,'<f4',n*10).reshape(n,10)
    stride=max(c['offset']+c['dimension']*2 for c in r['m_Channels'] if c['stream']==1 and c['dimension'])
    off=(40*n+15)&~15
    c=np.frombuffer(raw,'u1',n*stride,off).reshape(n,stride)
    skin=np.frombuffer(raw,'V32',n,off+((stride*n+15)&~15))
    tri=np.frombuffer(bytes(d['m_IndexBuffer']),'<u4' if d['m_IndexFormat'] else '<u2').reshape(-1,3).astype(int)
    p=a[:,:3].astype(float);normal=unit(a[:,3:6].astype(float));target=unit(a[:,6:9].astype(float))
    g,count=np.unique(p,axis=0,return_inverse=True,return_counts=True)[1:]
    g=g.ravel()
    f,ang=faces(p,tri)
    flip=dot(f,normal[tri].sum(1))<0
    sign=-1 if flip.mean()>.5 else 1
    f*=sign
    active=(c[:,2]&15)>0
    stat=Counter(active=int(active.sum()),models=1)
    def weld(local,grp=g):
        return unit(acc(n,grp,local)[grp])
    def test(key,vec):
        dots=dot(unit(vec),target)
        for angle in (1,5,15):
            stat[key+'_'+str(angle)]=int((active&(dots<np.cos(np.radians(angle)))).sum())
        return dots<np.cos(np.radians(5))
    weighted=f[:,None,:]*ang[:,:,None]
    local=acc(n,tri,weighted)
    base=weld(local)
    bad=test('base',base)
    test('reverse_order',weld(acc(n,tri[::-1],weighted[::-1])))
    test('indexed',local)
    test('normal_group',weld(local,np.unique(np.column_stack((g,normal.round(3))),axis=0,return_inverse=True)[1].ravel()))
    test('skin_group',weld(local,np.unique(np.column_stack((g,np.unique(skin,return_inverse=True)[1].ravel())),axis=0,return_inverse=True)[1].ravel()))
    # Split copies meeting only at a point. Join across unambiguous geometric edges.
    u=tri.ravel();v=np.roll(tri,-1,axis=1).ravel()
    def twins(i,j):
        key=np.minimum(i,j)*n+np.maximum(i,j)
        order=np.argsort(key);s=key[order]
        left=np.flatnonzero((s[1:]==s[:-1])&np.r_[True,s[1:-1]!=s[:-2]]&np.r_[s[2:]!=s[1:-1],True])
        x,y=order[left],order[left+1]
        ok=(i[x]==j[y])&(j[x]==i[y])&(i[x]!=j[x])
        return x[ok],y[ok]
    x,y=twins(g[u],g[v])
    i=np.r_[u[x],v[x]];j=np.r_[v[y],u[y]]
    test('fans',weld(local,groups(n,i,j)))
    for deg in (30,60,90,120,150):
        ok=dot(f[x//3],f[y//3])>=np.cos(np.radians(deg))
        mask=np.tile(ok,2)
        test('fans'+str(deg),weld(local,groups(n,i[mask],j[mask])))
    # All unordered pairs of active copies.
    ids=np.argsort(g);s=g[ids]
    for step in range(1,int(count.max())):
        same=s[:-step]==s[step:]
        i,j=ids[:-step][same],ids[step:][same]
        keep=active[i]&active[j]
        i,j=i[keep],j[keep]
        diff=dot(target[i],target[j])<np.cos(np.radians(5))
        nd=dot(normal[i],normal[j])
        for key,ok in [('pairs',np.ones(len(i),bool)),('smooth',nd>np.cos(np.radians(1))),('hard',nd<.5),
                       ('opposite',nd<-.95),('diffUV',(c[i,4:8]!=c[j,4:8]).any(1)),('diffSkin',skin[i]!=skin[j])]:
            stat[key]+=int(ok.sum());stat[key+'Diff']+=int((ok&diff).sum())
    # Candidate quads use original indices, opposite shared edge, convex projection.
    x,y=twins(u,v)
    i,j=x//3,y//3
    q=np.column_stack((u[x],tri[j,(y%3+2)%3],v[x],tri[i,(x%3+2)%3]))
    edge=unit(np.roll(p[q],-1,axis=1)-p[q])
    bent=dot(f[i],f[j])
    face=unit(np.cross(p[q[:,2]]-p[q[:,0]],p[q[:,3]]-p[q[:,1]]))*sign
    ok=(bent>.5)&(dot(np.cross(edge,np.roll(edge,-1,axis=1))*sign,face[:,None,:]).min(1)>1e-6)
    square=np.abs(dot(edge,np.roll(edge,-1,axis=1))).mean(1)
    score=square+.25*(1-bent)
    for key,valid in [('adj',ok&(abs(i-j)==1)),('shape',ok&(square<.5))]:
        best=np.full(len(tri),np.inf)
        cost=np.where(valid,score+np.arange(len(i))*1e-14,np.inf)
        np.minimum.at(best,i,cost);np.minimum.at(best,j,cost)
        take=valid&(best[i]==cost)&(best[j]==cost)
        quad=q[take];drop=np.r_[i[take],j[take]]
        stat[key+'tri']+=len(drop)
        rest=local-acc(n,tri[drop],weighted[drop])
        alt=np.vstack((quad[:,[1,2,3]],quad[:,[1,3,0]]))
        af,aa=faces(p,alt)
        changed=rest+acc(n,alt,af[:,None,:]*sign*aa[:,:,None])
        test(key+'flip',weld(changed))
        test(key+'both',weld(changed+local))
        qa=np.arccos(np.clip(-dot(edge[take],np.roll(edge[take],1,axis=1)),-1,1))
        test(key+'quad',weld(rest+acc(n,quad,face[take,None,:]*qa[:,:,None])))
    stat['tri']=len(tri)
    gc.collect()
    return n%5,stat

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace/libraries/all_body').glob('mdl*'))
    train=Counter();test=Counter()
    with ProcessPoolExecutor(max_workers=6) as pool:
        for i,(part,result) in enumerate(pool.map(run,paths)):
            (train if part else test).update(result)
            if i%100==0:print(i,flush=True)
    for s in [train+test,test]:
        print(s)
