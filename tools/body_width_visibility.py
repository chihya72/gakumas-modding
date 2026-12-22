"""Visibility, layer, silhouette and skinning features for the offline body study."""
import ctypes as ct
from pathlib import Path
import numpy as np
from study_tangent_groups import dot,unit
lib=ct.CDLL(str(Path(__file__).resolve().parents[1]/'build'/'width_visibility.dll'))
lib.trace.argtypes=[ct.c_int]*3+[ct.c_void_p]*5
lib.trace.restype=None

def cast(p,tri,dirs):
    p=np.ascontiguousarray(p,'f4')
    tri=np.ascontiguousarray(tri,'i4')
    dirs=np.ascontiguousarray(dirs,'f4')
    assert tri.shape[1]==3 and tri.min()>=0 and tri.max()<len(p)
    assert p.shape==(len(p),3) and dirs.shape==(len(p),dirs.shape[1],3)
    dist=np.empty(dirs.shape[:2],'f4')
    hit=np.empty(dist.shape,'i4')
    lib.trace(len(p),len(tri),dirs.shape[1],*(x.ctypes.data for x in [p,tri,dirs,dist,hit]))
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
    assert np.isfinite(w).all() and bones.min()>=0 and bones.max()<10000
    main=bones[np.arange(n),w.argmax(1)]
    total=np.bincount(bones.ravel(),w.ravel())
    center=np.column_stack([np.bincount(bones.ravel(),(w*x[:,None]).ravel()) for x in p.T])/np.maximum(total[:,None],1e-8)
    diff=main[i]!=main[j]
    out.extend([*np.sort(w,axis=1).T,(w>.01).sum(1),-(w*np.log(np.maximum(w,1e-8))).sum(1),
                np.log1p(total[main]),*center[main].T,np.linalg.norm(p-center[main],axis=1),
                np.bincount(i,diff,minlength=n)/np.maximum(np.bincount(i,minlength=n),1)])
    return np.column_stack(out)
