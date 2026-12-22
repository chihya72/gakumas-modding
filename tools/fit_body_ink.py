"""Offline body outline fit. No writes, no addon dependency."""
from study_tangent_groups import acc, dot, faces, load, unit, np, Path, ProcessPoolExecutor, gc
from study_tangent_groups import groups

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

def features(a,rows):
    p=a[:,:3].astype(float)
    tri=np.vstack([r[1] for r in rows]).astype(int)
    base,safe,coh,mass=geometry(p,a[:,3:6],tri)
    maps=np.zeros((len(p),6),np.uint8)
    for _,_,ids,tex in rows:
        t=tex[0][:,:3]
        maps[ids]=np.hstack([t,tex[2][:,:3] if len(tex)>2 else t])
    h=np.clip((p[:,1]-p[:,1].min())/max(np.ptp(p[:,1]),1e-6)*32,0,31)
    bend=np.searchsorted([.08,.35,.65,.85,.95,.99,.999],coh)
    ring=np.searchsorted([2,4,6,6.5],mass)
    i=tri.ravel()
    j=np.roll(tri,1,axis=1).ravel()
    comp=groups(len(p),i,j)
    size=np.searchsorted([16,64,256,1024,4096],np.bincount(comp)[comp])
    edge=np.minimum(i,j)*len(p)+np.maximum(i,j)
    e,count=np.unique(edge,return_counts=True)
    border=np.zeros(len(p),bool)
    border[e[count==1]%len(p)]=True
    border[e[count==1]//len(p)]=True
    return np.column_stack([maps,h,bend,ring,size,border]).astype('u1'),base,safe

def read(path):
    a,c,rows=load(path)
    x,b,s=features(a[:,:6],rows)
    y=np.column_stack([c[:,0]//16,c[:,0]%16,c[:,1]//16,c[:,2]%16])
    d=np.degrees(np.arccos(np.clip(dot(b,unit(a[:,6:9].astype(float))),-1,1)))
    gc.collect()
    return len(a)%5,x,y.astype('u1'),d.astype('f4'),np.all(s==0,axis=1)

def keys(x,width):
    yield np.zeros(len(x),int)
    t,u,h,b,r=x[:,:3],x[:,3:6],x[:,6],x[:,7],x[:,8]
    def color(v,q):
        return (v.astype(int)//q)@np.array([(256//q)**2,256//q,1])
    if width:
        k=(h.astype(int)*8+b)*5+r
        yield k
        yield k*64+color(t,64)
        part=x[:,9].astype(int)*2+x[:,10]
        yield k*12+part
        yield (k*12+part)*64+color(t,64)
    else:
        yield color(t,16)
        yield color(u,16)
        yield color(u,16)*64+color(t,64)

def fit(x,y):
    tables=[]
    for width in (False,True):
        for k in keys(x,width):
            cols=[]
            for j in ([3] if width else [0,1,2]):
                hist=np.bincount(k*16+y[:,j],minlength=(k.max()+1)*16).reshape(-1,16)
                count=hist.sum(1)
                cols.append(np.where(count>=40,(hist.cumsum(1)*2>=count[:,None]).argmax(1),-1))
            tables.append(np.column_stack(cols).astype('i1'))
    return tables

def predict(x,tables,stop):
    out=np.tile([0,0,0,15],(len(x),1))
    it=iter(tables)
    for width in (False,True):
        dest=out[:,3:] if width else out[:,:3]
        for k in keys(x,width):
            table=next(it)
            v=table[np.minimum(k,len(table)-1)]
            ok=(k<len(table))&(v[:,0]>=0)
            dest[ok]=v[ok]
    out[stop,3]=0
    return out

def generate(a,colors,rows,tables):
    x,base,safe=features(a[:,:6],rows)
    ink=predict(x,tables,np.all(safe==0,axis=1))
    result=a.copy()
    result[:,6:9]=np.where(np.all(safe==0,axis=1)[:,None],unit(a[:,3:6]),base)
    packed=colors.copy()
    packed[:,0]=ink[:,0]*16+ink[:,1]
    packed[:,1]=(colors[:,1]&15)+ink[:,2]*16
    packed[:,2]=(colors[:,2]&240)+ink[:,3]
    return result,packed

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace'/'libraries'/'all_body').glob('mdl*'))
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows=[]
        for i,row in enumerate(pool.map(read,paths)):
            rows.append(row)
            if i%100==0:print(i,flush=True)
    for subset in [rows,[z for z in rows if not z[0]]]:
        x,y,d,s=[np.concatenate([v[j] for v in subset]) for j in range(1,5)]
        m=y[:,3]>0
        print(len(subset),len(y),m.sum(),[(a,int((m&(d>a)).sum())) for a in (5,15,30,60,90,150)],s.sum(),(s&m).sum(),(s&m&(d>30)).sum())
    tables=fit(*[np.vstack([v[j] for v in rows if v[0]]) for j in (1,2)])
    pred=predict(x,tables,s)
    import sys
    if '--export' in sys.argv:
        np.savez_compressed(Path(__file__).resolve().parents[1]/'gakumas_mi'/'ink.npz',*tables[:4])
    for label,z in [('fit',pred),('constant',np.tile([0,0,0,15],(len(y),1)))]:
        err=abs(z-y)
        print(label,'rgb MAE, exact, width MAE, exact, false ink, missing ink, >30 with ink',err[:,:3].mean(),(err[:,:3].max(1)==0).mean(),err[:,3].mean(),(err[:,3]==0).mean(),(z[~m,3]>0).mean(),(z[m,3]==0).mean(),((d>30)&m&(z[:,3]>0)).sum())
