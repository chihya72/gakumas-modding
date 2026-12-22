"""Learn local vector combinations on 516 original bodies, evaluate on 125."""
from study_tangent_groups import Path, UnityPy, np, unit, dot, faces, acc, ProcessPoolExecutor, gc

def vectors(p,norm,tri):
    n=len(p)
    g=np.unique(p,axis=0,return_inverse=True)[1].ravel()
    f,a=faces(p,tri)
    if (dot(f,norm[tri].sum(1))<0).mean()>.5:
        f=-f
    t=g[tri]
    def pool(x):
        return acc(n,t,x)[g]
    def weld(x):
        return unit(acc(n,g,x)[g])
    w=a[:,:,None]
    face=f[:,None,:]
    total=pool(w*face)
    base=unit(total)
    mass=np.bincount(t.ravel(),a.ravel(),minlength=n)[g]
    coh=np.linalg.norm(total,axis=1)/np.maximum(mass,1e-8)
    area=np.linalg.norm(np.cross(p[tri[:,1]]-p[tri[:,0]],p[tri[:,2]]-p[tri[:,0]]),axis=1)[:,None,None]
    uniform=unit(pool(np.broadcast_to(face,(len(f),3,3))))
    avg=weld(norm)
    local=unit(acc(n,tri,w*face))
    def neighbor(x):
        v=x[tri]
        return unit(pool(w*(np.roll(v,1,axis=1)+np.roll(v,-1,axis=1))))
    nb=neighbor(base)
    candidates=[base,uniform,unit(pool(face*w*area)),unit(pool(face*w*np.sqrt(area))),
        unit(pool(face*w*w)),unit(pool(face*np.sin(w))),unit(pool(face*w/np.sqrt(area+1e-12))),
        avg,weld(local),weld(unit(acc(n,tri,np.broadcast_to(face,(len(f),3,3))))),
        nb,neighbor(avg),neighbor(nb),unit(pool(face*w*dot(face,base[tri])[:,:,None]))]
    count=np.bincount(g)[g]
    val=np.bincount(t.ravel(),minlength=n)[g]
    k=np.searchsorted([.08,.4,.8,.95,.99,.999],coh)
    k=k*3+np.minimum(count-1,2)
    k=k*4+np.searchsorted([.7,.97,.999],dot(avg,base))
    k=k*3+np.searchsorted([4,7],val)
    k=k*2+(mass<5.9)
    return np.stack(candidates,axis=-1),k

def topology_features(p,tri,base,quad=False):
    n=len(p)
    g=np.unique(p,axis=0,return_inverse=True)[1].ravel()
    f,angle=faces(p,tri)
    t=g[tri]
    i=t.ravel()
    j=np.roll(t,-1,axis=1).ravel()
    edge,inv,degree=np.unique(np.minimum(i,j)*n+np.maximum(i,j),return_inverse=True,return_counts=True)
    inv=inv.ravel()
    u,v=edge//n,edge%n
    reps=np.empty(n,int)
    reps[g]=np.arange(n)
    left,right=reps[u],reps[v]
    delta=p[right]-p[left]
    length=np.linalg.norm(delta,axis=1)
    axis=unit(delta)
    ids=np.r_[u,v]
    val=np.bincount(ids,minlength=n)
    out=[np.minimum(val,16)]
    def summarize(idx,z):
        count=np.maximum(np.bincount(idx,minlength=n),1)
        mean=np.bincount(idx,z,minlength=n)/count
        high=np.full(n,-np.inf)
        np.maximum.at(high,idx,z)
        high[~np.isfinite(high)]=0
        out.extend([mean,high,np.sqrt(np.maximum(np.bincount(idx,z*z,minlength=n)/count-mean**2,0))])
    def both(z):
        summarize(ids,np.tile(z,2))
    for mask in (degree==1,degree>2):
        out.append(np.bincount(ids,np.tile(mask,2),minlength=n))
    summarize(ids,np.minimum(val[np.r_[v,u]],16))
    # Dihedral angle only on edges incident to two faces.
    order=inv.argsort()
    start=np.cumsum(degree)-degree
    ok=degree==2
    a,b=order[start[ok]],order[start[ok]+1]
    bend=np.zeros(len(edge))
    bend[ok]=np.arccos(np.clip(dot(f[a//3],f[b//3]),-1,1))
    both(bend)
    both(np.log1p(20*bend))
    both(dot(base[right]-base[left],axis))
    both(np.linalg.norm(base[right]-base[left],axis=1))
    both(np.log(np.maximum(length,1e-7)))
    per=length[inv].reshape(-1,3)
    ratio=per.max(1)/np.maximum(per.min(1),1e-8)
    area=np.linalg.norm(np.cross(p[tri[:,1]]-p[tri[:,0]],p[tri[:,2]]-p[tri[:,0]]),axis=1)
    quality=2*np.sqrt(3)*area/np.maximum((per**2).sum(1),1e-15)
    for z in [np.log1p(ratio),quality,np.log(np.maximum(area,1e-12))]:
        summarize(i,np.repeat(z,3))
    summarize(i,angle.ravel())
    out.append(np.bincount(i,angle.ravel(),minlength=n)-2*np.pi)
    # Potential quad diagonals have two near-right opposite corners.
    opposite=np.roll(angle,1,axis=1).ravel()
    score=np.zeros(len(edge))
    score[ok]=np.exp(-2*(abs(opposite[a]-np.pi/2)+abs(opposite[b]-np.pi/2)+bend[ok]))
    both(score)
    features=np.stack(out,axis=1)[g].astype('f4')
    if not quad:return features,None
    # Pair mutually preferred edges and replace those two triangle contributions.
    rank=score[inv].reshape(-1,3).argmax(1)
    take=(rank[a//3]==a%3)&(rank[b//3]==b%3)&(score[ok]>.05)&(i[a]==j[b])&(i[b]==j[a])
    a,b=a[take],b[take]
    q=np.column_stack([i[a],t[b//3,(b%3+2)%3],j[a],t[a//3,(a%3+2)%3]])
    pos=p[reps[q]]
    edges=unit(np.roll(pos,-1,axis=1)-pos)
    qa=np.arccos(np.clip(-dot(edges,np.roll(edges,1,axis=1)),-1,1))
    qf=unit(np.cross(pos[:,2]-pos[:,0],pos[:,3]-pos[:,1]))
    keep=np.ones(len(t),bool)
    keep[a//3]=keep[b//3]=False
    sign=-1 if dot(f,base[tri].sum(1)).mean()<0 else 1
    extra=[]
    for tw,qw in [(angle,qa),(np.ones_like(angle),np.ones_like(qa)),(angle*quality[:,None],qa)]:
        vec=acc(n,t[keep],tw[keep,:,None]*f[keep,None,:])+acc(n,q,qw[:,:,None]*qf[:,None,:])
        extra.append(sign*unit(vec)[g])
    return features,np.stack(extra,axis=-1)

def read(path,raw_samples=False,topology=False,quad=False):
    env=UnityPy.load(str(path))
    d=next(x for x in (o.read_typetree() for o in env.objects if o.type.name=='Mesh') if x['m_Name']=='Geo_Body')
    r=d['m_VertexData']; n=r['m_VertexCount']
    raw=bytes(r['m_DataSize'])
    a=np.frombuffer(raw,'<f4',n*10).reshape(n,10).astype(float)
    stride=max(c['offset']+c['dimension']*2 for c in r['m_Channels'] if c['stream']==1 and c['dimension'])
    c=np.frombuffer(raw,'u1',n*stride,(40*n+15)&~15).reshape(n,stride)
    tri=np.frombuffer(bytes(d['m_IndexBuffer']),'<u4' if d['m_IndexFormat'] else '<u2').reshape(-1,3).astype(int)
    x,k=vectors(a[:,:3],unit(a[:,3:6]),tri)
    if topology:
        features,extra=topology_features(a[:,:3],tri,x[:,:,0],quad)
        k=np.column_stack((k.astype('f4'),features))
        if quad:x=np.concatenate([x,extra],axis=2)
    mask=(c[:,2]&15)>0
    x,k,y=x[mask],k[mask],unit(a[mask,6:9])
    gc.collect()
    if raw_samples:
        return n%5,x.astype('f4'),k,y
    if n%5==0:
        return x.astype('f4'),k,y
    z=np.concatenate([x,(y-x[:,:,0])[:,:,None]],axis=2)
    order=k.argsort()
    bins,starts=np.unique(k[order],return_index=True)
    m=z.shape[-1]
    blocks=np.split(z[order].reshape(-1,m),starts[1:]*3)
    return bins,np.stack([b.T@b for b in blocks])

def solve(stats):
    lam=1+stats[:,0,0]*.001
    return np.linalg.solve(stats[:,:-1,:-1]+np.eye(stats.shape[1]-1)*lam[:,None,None],
                           stats[:,:-1,-1:])[:,:,0]

def score(x,k,y,coef):
    b=x[:,:,0]
    pred=unit(b+np.einsum('nij,nj->ni',x,coef[k]))
    def errors(v):
        d=np.degrees(np.arccos(np.clip(dot(v,y),-1,1)))
        return np.array([len(d),d.sum(),*((d>v).sum() for v in [1,5,15,30,60,90,150])])
    return np.stack([errors(unit(b.astype(float))),errors(pred)])

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace'/'libraries'/'all_body').glob('mdl*'))
    test=[]
    stats=None
    with ProcessPoolExecutor(max_workers=6) as pool:
        for i,row in enumerate(pool.map(read,paths)):
            if len(row)==3:test.append(row)
            else:
                bins,gram=row
                if stats is None:stats=np.zeros((504,*gram.shape[1:]))
                stats[bins]+=gram
            if i%100==0:print(i,flush=True)
    coef=solve(stats)
    scores=np.stack([score(*row,coef) for row in test])
    s=scores.sum(0)
    print(len(paths),len(test),s,s[:,1:]/s[:,:1],(scores[:,1,3]<scores[:,0,3]).sum())
