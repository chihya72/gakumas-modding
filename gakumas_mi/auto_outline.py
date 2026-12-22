"""Body-only inference for the Windows authoring addon. Training stays in tools/."""
import ctypes as ct
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent

@lru_cache(None)
def _library():
    path = ROOT / "width_visibility.dll"
    if not path.exists():
        path = ROOT.parent / "build" / path.name
    lib = ct.CDLL(str(path))
    lib.trace.argtypes = [ct.c_int]*3 + [ct.c_void_p]*5
    lib.trace.restype = None
    return lib


@lru_cache(None)
def _params(name):
    with np.load(ROOT / (name+".npz"), allow_pickle=False) as data:
        return tuple(data[k] for k in data.files)


def _network(name, features):
    mu,scale,w1,b1,w2,b2,w3,b3 = _params(name)
    x = np.clip((features.astype("f4")-mu)/scale,-5,5)
    x = np.maximum(x@w1+b1,0)
    return np.maximum(x@w2+b2,0)@w3+b3


def unit(x):
    return x/np.maximum(np.linalg.norm(x,axis=-1,keepdims=True),1e-12)


def sample(tex,uv):
    h,w=tex.shape[:2]
    x,y=(uv*[w,h]-.5).T
    i,j=np.floor(x).astype(int),np.floor(y).astype(int)
    u,v=(x-i)[:,None],(y-j)[:,None]
    return np.rint(sum(tex[(j+b)%h,(i+a)%w]*dx*dy for a,dx in enumerate((1-u,u)) for b,dy in enumerate((1-v,v)))).astype(int)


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


def encode(x,k):
    # Rotation invariant distances between candidate directions.
    cols=[]
    if k.ndim==2:
        cols.append(k[:,1:])
        k=k[:,0].astype(int)
    for i in (0,7,1,10):
        delta=x-x[:,:,i:i+1]
        cols.append(np.log1p(40*np.sqrt(np.einsum('ijk,ijk->ik',delta,delta))))
    for radix in [2,3,4,3,7]:
        cols.append(np.eye(radix,dtype='f4')[k%radix])
        k=k//radix
    return np.hstack(cols)


def geometry(p, normals, tri):
    n=len(p)
    g=np.unique(p,axis=0,return_inverse=True)[1].ravel()
    f,ang=faces(p,tri)
    if (dot(f,normals[tri].sum(1))<0).mean()>.5:
        f=-f
    def weld(v):
        return acc(n,g,v)[g]
    local=acc(n,tri,f[:,None,:]*ang[:,:,None])
    base=weld(local)
    mass=np.bincount(g[tri].ravel(),weights=ang.ravel())[g]
    coherence=np.linalg.norm(base,axis=1)/np.maximum(mass,1e-9)
    smooth=unit(base)
    # A cancellation may make an offset unstable. Suppress it at export.
    safe=np.where((coherence<.08)[:,None],0,smooth)
    return smooth,safe,coherence,mass


def color_keys(x):
    yield np.zeros(len(x),int)
    t,u=x[:,:3],x[:,3:6]
    def color(v,q):
        return (v.astype(int)//q)@np.array([(256//q)**2,256//q,1])
    yield color(t,16)
    yield color(u,16)
    yield color(u,16)*64+color(t,64)


def cast(p,tri,dirs):
    p=np.ascontiguousarray(p,'f4')
    tri=np.ascontiguousarray(tri,'i4')
    dirs=np.ascontiguousarray(dirs,'f4')
    if (tri.ndim!=2 or tri.shape[1]!=3 or not tri.size or tri.min()<0 or tri.max()>=len(p)
            or p.shape!=(len(p),3) or dirs.shape!=(len(p),14,3)
            or not np.isfinite(p).all() or not np.isfinite(dirs).all()):
        raise ValueError("描边计算需要有效的三角网格")
    dist=np.empty(dirs.shape[:2],'f4')
    hit=np.empty(dist.shape,'i4')
    _library().trace(len(p),len(tri),dirs.shape[1],*(x.ctypes.data for x in [p,tri,dirs,dist,hit]))
    return dist,hit


def extra_features(p,tri,norm,comp,skin):
    n=len(p)
    p=p/max(np.ptp(p[:,1]),1e-6)
    # Twelve fixed views plus two layer probes along the lighting normal.
    phi=(1+np.sqrt(5))/2
    views=unit(np.array([np.roll([0.,a,b*phi],k) for k in range(3) for a in (-1,1) for b in (-1,1)]))
    dirs=np.concatenate([np.broadcast_to(views,(n,12,3)),norm[:,None,:],-norm[:,None,:]],axis=1)
    dist,hit=cast(p,tri,dirs)
    seen=hit[:,:12]<0
    cos=norm@views.T
    weight=np.maximum(cos,0)
    out=[seen.mean(1),((cos>0)&seen).mean(1),((cos<0)&seen).mean(1),
         ((abs(cos)<.35)&seen).mean(1)]
    for cutoff in (.01,.05,.25):
        out.append((weight*np.maximum(0,1-dist[:,:12]/cutoff)).sum(1)/np.maximum(weight.sum(1),1e-6))
    face=unit(np.cross(p[tri[:,1]]-p[tri[:,0]],p[tri[:,2]]-p[tri[:,0]]))
    if (dot(face,norm[tri].sum(1))<0).mean()>.5:face=-face
    for k in (12,13):
        h=hit[:,k]
        ok=h>=0
        align=dot(face[h],norm)
        out.extend([ok,np.log1p(1e4*dist[:,k]),align*ok,ok&(comp[tri[h,0]]!=comp),
                    (dist[:,k]<.005)&(align<-.7)])
    out.extend([np.log1p(1e4*dist.min(1)),(dist<.002).mean(1)])
    g=np.unique(p,axis=0,return_inverse=True)[1].ravel()
    order=g.argsort()
    opposite=np.ones(n)
    for step in range(1,np.bincount(g).max()):
        x,y=order[:-step],order[step:]
        mask=g[x]==g[y]
        x,y=x[mask],y[mask]
        d=dot(norm[x],norm[y])
        np.minimum.at(opposite,x,d)
        np.minimum.at(opposite,y,d)
    out.extend([opposite,opposite<-.9])
    # On each index component, front/back transitions and true index edges.
    i=tri.ravel()
    j=np.roll(tri,1,axis=1).ravel()
    e,inv,num=np.unique(np.minimum(i,j)*n+np.maximum(i,j),return_inverse=True,return_counts=True)
    inv=inv.ravel()
    lo,hi=e//n,e%n
    ids=np.r_[lo,hi]
    order=inv.argsort()
    start=np.cumsum(num)-num
    f1=face[order[start]//3]@views.T
    f2=face[order[start+num-1]//3]@views.T
    contour=((f1*f2<=0)&(num[:,None]==2))|((num[:,None]==1)&(f1>0))
    sil=np.zeros((n,12),bool)
    np.logical_or.at(sil,lo,contour)
    np.logical_or.at(sil,hi,contour)
    out.extend([sil.mean(1),(sil&seen).mean(1),np.bincount(ids,np.tile(contour.mean(1),2),minlength=n)/np.maximum(np.bincount(ids,minlength=n),1)])
    w,bones=skin
    w=w.astype(float)
    bones=np.where(w>0,bones,0).astype(int)
    if not np.isfinite(w).all() or bones.min()<0 or bones.max()>=10000: raise ValueError("无效骨骼权重或索引")
    main=bones[np.arange(n),w.argmax(1)]
    total=np.bincount(bones.ravel(),w.ravel())
    center=np.column_stack([np.bincount(bones.ravel(),(w*x[:,None]).ravel()) for x in p.T])/np.maximum(total[:,None],1e-8)
    diff=main[i]!=main[j]
    out.extend([*np.sort(w,axis=1).T,(w>.01).sum(1),-(w*np.log(np.maximum(w,1e-8))).sum(1),
                np.log1p(total[main]),*center[main].T,np.linalg.norm(p-center[main],axis=1),
                np.bincount(i,diff,minlength=n)/np.maximum(np.bincount(i,minlength=n),1)])
    return np.column_stack(out)


def inputs(a,rows,skin=None):
    n=len(a)
    p=a[:,:3].astype(float)
    normal=unit(a[:,3:6].astype(float))
    tri=np.vstack([r[1] for r in rows]).astype(int)
    base,_,coh,mass=geometry(p,normal,tri)
    top,_=topology_features(p,tri,base)
    rgba=np.zeros((n,4))
    for _,_,ids,tex in rows:
        rgba[ids]=tex[0]/255.
    i=tri.ravel()
    j=np.roll(tri,1,axis=1).ravel()
    comp=groups(n,i,j)
    size=np.bincount(comp,minlength=n)[comp]
    def mean(x):
        return np.bincount(comp,x,minlength=n)[comp]/size
    center=np.column_stack([mean(x) for x in p.T])
    delta=p-center
    scale=max(np.ptp(p[:,1]),1e-6)
    pos=p/scale
    h=pos[:,1]-pos[:,1].min()
    r=np.linalg.norm(delta,axis=1)/scale
    edge=np.minimum(i,j)*n+np.maximum(i,j)
    edges,num=np.unique(edge,return_counts=True)
    border=np.zeros(n,bool)
    border[edges[num==1]%n]=True
    border[edges[num==1]//n]=True
    g=np.unique(p,axis=0,return_inverse=True)[1].ravel()
    copies=np.bincount(g)[g]
    count=np.bincount(i,minlength=n)
    align=dot(base,normal)
    facing=dot(unit(delta),normal)
    # Extend one-ring features by averaging along actual indexed edges.
    nb=np.column_stack([coh,align,top[:,1:3],border,top[:,6],facing,rgba[:,:3]])
    extra=[]
    for _ in range(2):
        nb=np.column_stack([np.bincount(i,x[j],minlength=n) for x in nb.T])/np.maximum(count[:,None],1)
        extra.append(nb)
    summaries=[mean(x) for x in [border,coh,align,top[:,1]>0,top[:,2]>0,facing,r,h,*rgba.T]]
    z=np.column_stack([top,coh,mass,align,facing,h,pos,abs(pos[:,0]),normal,base,
        normal[:,0]*np.sign(p[:,0]),np.log1p(size),np.log1p(count),np.log1p(copies),
        border,rgba,r,delta/scale,*summaries,*extra])
    flags=np.column_stack([top[:,1]>0,top[:,2]>0,border,coh<.08,align<0,
        copies>1,size<64,size>=1024,h<.2,h>=.8,rgba[:,3]<.5,facing<-.5])
    if skin is not None:
        extra=extra_features(p,tri,normal,comp,skin)
        z=np.column_stack([z,extra])
        flags=np.column_stack([flags,extra[:,0]==0,extra[:,6]>.7,extra[:,20]>0,extra[:,22]>0])
    if not np.isfinite(z).all(): raise ValueError('描边输入包含非有限数值')
    return z.astype('f2'),np.packbits(flags,axis=1)



def generate(geo, textures, transparent, read_image, masks=None):
    from .render_fit import _rows, _sections
    data = _rows(geo)
    p = data["m_Vertices"].astype(float)
    normals = unit(data["m_Normals"].astype(float))
    if not np.isfinite(p).all() or not np.isfinite(normals).all():
        raise ValueError("身体网格位置或法线无效")
    uv = data["m_UV0"].astype("f2").astype(float)
    if not np.isfinite(uv).all():
        raise ValueError("身体 UV 超出范围")
    files = {item["filename"]:item["source"] for item in textures}
    overrides = {item["materialSlot"]:item for item in transparent if item.get("rendererName")=="Geo_Body"}
    rows = []
    samples = np.zeros((len(p),6),dtype="u1")
    for index,(_,indices) in enumerate(_sections(geo)):
        if not len(indices):
            continue
        ids = np.unique(indices)
        slot = overrides.get(index,{})
        base = files[slot.get("filename",f"body_slot{index}_t0.png")]
        shade = files.get(slot.get("shadeMap",f"body_slot{index}_t4.png"))
        t = sample(read_image(base),uv[ids])
        u = sample(read_image(shade),uv[ids]) if shade and not Path(shade).name.startswith("gmi_neutral_") else t
        samples[ids] = np.hstack([t[:,:3],u[:,:3]])
        rows.append((index,indices.reshape(-1,3),ids,[t]))
    if not rows:
        raise ValueError("身体没有可描边的三角面")
    tri = np.vstack([r[1] for r in rows])
    x,k = vectors(p,normals,tri)
    top,extra = topology_features(p,tri,x[:,:,0],True)
    x = np.concatenate([x,extra],axis=2).astype("f4")
    coeff = _network("direction",encode(x,np.column_stack([k.astype("f4"),top])))
    raw = x[:,:,0]+np.einsum("ijk,ik->ij",x,coeff)
    good = np.linalg.norm(raw,axis=1)>1e-6
    direction = np.where(good[:,None],unit(raw),normals)
    skin = tuple(np.asarray([v[key] for v in geo["m_Skin"]],dtype=dtype)
                 for key,dtype in (("weight","f4"),("boneIndex","i4")))
    z,_ = inputs(np.column_stack([p,data["m_Normals"]]),rows,skin)
    q = 1/(1+np.exp(-np.clip(_network("width",z),-30,30)))
    width = ((q[:,0]>=.55)*(1+(q[:,0:1]*q[:,1:]>=.55).sum(1))).astype("u1")
    width[~good] = 0
    rgb = np.zeros((len(p),3),dtype="u1")
    for key,table in zip(color_keys(samples),_params("ink")):
        value = table[np.minimum(key,len(table)-1)]
        ok = (key<len(table)) & (value[:,0]>=0)
        rgb[ok] = value[ok]
    flags = np.zeros(len(p),int) if masks is None else np.asarray(masks)
    colors = np.rint(np.clip(data["m_Colors"],0,1)*255).astype("u1")
    color = (flags&1)==0
    colors[color,0] = rgb[color,0]*16+rgb[color,1]
    colors[color,1] = (colors[color,1]&15) | (rgb[color,2]<<4)
    change = (flags&4)==0
    colors[change,2] = (colors[change,2]&240) | width[change]
    tangents = data["m_Tangents"]
    tangents[:,:3] = direction
    tangents[:,3] = 1
    geo["m_Tangents"] = tangents.ravel().tolist()
    packed = colors.astype("f4")/255
    # Explicit source colors from older projects may still be float author data.
    packed[(flags&5)==5] = data["m_Colors"][(flags&5)==5]
    geo["m_Colors"] = packed.ravel().tolist()
    print(f"GMI body outline: {len(p)} vertices, {np.count_nonzero(colors[:,2]&15)} with outline")
