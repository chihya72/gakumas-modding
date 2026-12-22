"""Cross-check body outline controls against UVs, geometry and repeated mesh layouts."""
from study_body_outline import *

def scan(path):
    a,c,rows=load(path,base_only=True)
    label=c[:,0]*16+c[:,1]//16
    w=c[:,2]%16
    results=Counter()
    tri_all=[]
    pix=np.zeros((len(a),3),'u1')
    for k,tri,ids,maps in rows:
        tri_all.append(tri)
        if not maps: continue
        pix[ids]=maps[0][:,:3]
        p=a[:,:3].astype(float)
        xyz=p[tri]
        v=xyz[:,1]-xyz[:,0];u=xyz[:,2]-xyz[:,0]
        face=unit(np.cross(v,u))
        face[(face*a[tri,3:6].sum(1)).sum(1)<0]*=-1
        grp=np.unique(p,axis=0,return_inverse=True)[1].ravel()
        # Distinguish shared vertex indices from splits even at the same position.
        degree=np.bincount(grp[ids],minlength=len(p))[grp[ids]]
        sums=np.zeros_like(p)
        for j in range(3):
            v=unit(xyz[:,(j+1)%3]-xyz[:,j]);u=unit(xyz[:,(j+2)%3]-xyz[:,j])
            angle=np.arccos(np.clip((u*v).sum(1),-1,1))
            np.add.at(sums,grp[tri[:,j]],face*angle[:,None])
        dot=(unit(sums[grp[ids]])*unit(a[ids,6:9])).sum(1)
        for key,z in [('single',degree==1),('split',degree>1),('skinCode',label[ids]==0x510),('other',label[ids]!=0x510)]:
            z=z&(w[ids]>0)
            results[key]+=int(z.sum())
            results[key+'_miss']+=int((dot[z]<np.cos(np.radians(5))).sum())
        edge=np.sort(np.vstack((tri[:,[0,1]],tri[:,[1,2]],tri[:,[2,0]])),axis=1)
        en,ec=np.unique(edge[:,0].astype('i8')*len(p)+edge[:,1],return_counts=True)
        bound=np.zeros(len(p),bool);bound[en[ec==1]//len(p)]=True;bound[en[ec==1]%len(p)]=True
        for key,z in [('boundary',bound[ids]),('inside',~bound[ids]),('skin',label[ids]==0x510),('depth15',c[ids,2]//16==15),('depth0',c[ids,2]//16==0)]:
            results[key]+=int(z.sum())
            results[key+'_zero']+=int((w[ids][z]==0).sum())
            results[key+'_full']+=int((w[ids][z]==15).sum())
        ink=label[tri]
        results['tri']+=len(tri)
        results['ink_change']+=int((np.ptp(ink,axis=1)>0).sum())
        results['width_change']+=int((np.ptp(w[tri],axis=1)>0).sum())
        results['ink_flat_varied_base']+=int(((np.ptp(ink,axis=1)==0)&(np.ptp(pix[tri],axis=1).max(1)>32)).sum())
        # A deterministic RGB8-only rule cannot exceed the per-key modal hit rate.
        color=(pix[ids].astype('i8')@[65536,256,1])
        for key,y in [('ink',label[ids]),('width',w[ids])]:
            keys,cnt=np.unique(color*4096+y,return_counts=True)
            idx=np.flatnonzero(np.r_[True,np.diff(keys//4096)!=0])
            results[key+'_rgb_conflicts']+=int(len(ids)-np.maximum.reduceat(cnt,idx).sum())
        results['points']+=len(ids)
    gc.collect()
    return path.name,results,np.vstack(tri_all),a,label,w,pix

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace/libraries/all_body').glob('mdl*'))
    stats=Counter();pairs=Counter();samples=[];seen={}
    with ProcessPoolExecutor(max_workers=5) as pool:
        for j,(name,r,tri,a,label,w,pix) in enumerate(pool.map(scan,paths)):
            stats.update(r)
            key=(len(a),len(tri))
            for title,other,v,g,h,x in seen.get(key,[]):
                if not np.array_equal(tri,other):continue
                pairs['same_indices']+=1
                if not np.array_equal(a[:,:3],v[:,:3]):continue
                pairs['same_pos']+=1
                if np.array_equal(a[:,6:9],v[:,6:9]):pairs['same_tan']+=1
                if np.array_equal(w,h):pairs['same_width']+=1
                if np.array_equal(label,g):pairs['same_ink']+=1
                diff=np.max(abs(pix.astype(int)-x),axis=1)>32
                pairs['recolor']+=int(diff.sum())
                pairs['recolor_same_ink']+=int(((label==g)&diff).sum())
                pairs['recolor_same_width']+=int(((w==h)&diff).sum())
                if diff.sum()>500 and len(samples)<5:
                    samples.append((title,name,int(diff.sum()),int((label!=g).sum()),int((w!=h).sum())))
                break
            seen.setdefault(key,[]).append((name,tri,a,label,w,pix))
            if j%100==0:print(j,flush=True)
    print(stats,pairs,samples)
