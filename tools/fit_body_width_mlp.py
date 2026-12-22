"""Body width only. Train a presence logit and 14 conditional ordinal logits."""
from fit_body_ink import np, unit, dot, geometry, load, groups, gc, Path, ProcessPoolExecutor
from fit_body_direction import topology_features
from fit_direction_mlp import init

import sys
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
        from body_width_visibility import extra_features
        extra=extra_features(p,tri,normal,comp,skin)
        z=np.column_stack([z,extra])
        flags=np.column_stack([flags,extra[:,0]==0,extra[:,6]>.7,extra[:,20]>0,extra[:,22]>0])
    assert np.isfinite(z).all()
    return z.astype('f2'),np.packbits(flags,axis=1)

def read_width(path):
    a,c,rows,*skin=load(path,base_only=True,with_skin='--visibility' in sys.argv)
    x,f=inputs(a[:,:6],rows,*skin)
    y=(c[:,2]%16).astype('u1')
    gc.collect()
    return len(x)%5,x,y,f

def forward(z,p):
    a=np.maximum(z@p[0]+p[1],0)
    b=np.maximum(a@p[2]+p[3],0)
    return a,b,1/(1+np.exp(-np.clip(b@p[4]+p[5],-30,30)))

def step(z,y,p,m,s,t,lr):
    a,b,q=forward(z,p)
    dc=q-(y[:,None]>np.arange(15))
    dc[:,1:]*=(y[:,None]>0)/14
    dc/=len(y)
    db=(dc@p[4].T)*(b>0)
    da=(db@p[2].T)*(a>0)
    for i,g in enumerate([z.T@da,da.sum(0),a.T@db,db.sum(0),b.T@dc,dc.sum(0)]):
        m[i]*=.9
        m[i]+=.1*g
        s[i]*=.999
        s[i]+=.001*g*g
        p[i]-=lr*np.sqrt(1-.999**t)/(1-.9**t)*m[i]/(np.sqrt(s[i])+1e-7)

def report(y,w):
    zero=y==0
    print('mae exact false miss false>=8',np.round([np.abs(w-y).mean(),(w==y).mean(),
        (w[zero]>0).mean(),(w[~zero]==0).mean(),(w[zero]>=8).mean()],6),flush=True)

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace'/'libraries'/'all_body').glob('mdl*'))
    train=[]
    test=[]
    with ProcessPoolExecutor(max_workers=5) as pool:
        for i,(part,x,y,f) in enumerate(pool.map(read_width,paths)):
            if part:train.append((x,y))
            else:test.append((x,y,f))
            if i%100==0:print(i,flush=True)
    rng=np.random.default_rng(123)
    sample=np.vstack([x[::40] for x,y in train]).astype('f4')
    assert np.isfinite(sample).all()
    mu=sample.mean(0)
    scale=np.maximum(sample.std(0),.01)
    def features(x):
        return np.clip((x.astype('f4')-mu)/scale,-5,5)
    p=init(rng,len(mu),15)
    m=[np.zeros_like(v) for v in p]
    s=[np.zeros_like(v) for v in p]
    t=0
    labels=np.concatenate([y for x,y,f in test]).astype(int)
    print('models/features',len(train),len(test),len(mu),'hist',np.bincount(labels))
    mixed='--mixed' in sys.argv
    if mixed:
        # Shuffle all outfits together, without duplicating the full feature matrix.
        total=sum(len(y) for x,y in train)
        pool_x=np.empty((total,len(mu)),dtype='f2')
        pool_y=np.empty(total,dtype='u1')
        offset=0
        while train:
            x,y=train.pop()
            pool_x[offset:offset+len(y)]=x
            pool_y[offset:offset+len(y)]=y
            offset+=len(y)
    for epoch,lr in enumerate([.003,.002,.001,.0007,.0005,.00025]):
        if mixed:
            perm=rng.permutation(total)
            if epoch<3:perm=perm[:total//3]
            for start in range(0,len(perm),65536):
                ids=perm[start:start+65536]
                z=features(pool_x[ids])
                y=pool_y[ids]
                for j in range(0,len(y),2048):
                    t+=1
                    step(z[j:j+2048],y[j:j+2048],p,m,s,t,lr)
        order=rng.permutation(len(train))
        for start in range(0,len(train),16):
            x,y=[np.concatenate(col) for col in zip(*(train[j] for j in order[start:start+16]))]
            ind=rng.permutation(len(y))
            if epoch<3:ind=ind[:len(ind)//3]
            z=features(x[ind])
            y=y[ind]
            for j in range(0,len(y),2048):
                t+=1
                step(z[j:j+2048],y[j:j+2048],p,m,s,t,lr)
        q=np.vstack([forward(features(x),p)[2] for x,y,f in test])
        assert np.isfinite(q).all()
        width=1+(q[:,1:]>=.5).sum(1)
        w=width*(q[:,0]>=.5)
        print(epoch,end=' ')
        report(labels,w)
    if mixed and '--visibility' in sys.argv and '--export' in sys.argv:
        np.savez_compressed(Path(__file__).resolve().parents[1]/'gakumas_mi'/'width.npz',mu,scale,*p)
    for threshold in [.4,.6,.7,.8]:
        print(threshold,end=' ')
        report(labels,width*(q[:,0]>=threshold))
    for threshold in [.45,.5,.55,.6,.65,.7]:
        joint=(q[:,0]>=threshold)*(1+(q[:,0:1]*q[:,1:]>=threshold).sum(1))
        print('joint',threshold,end=' ')
        report(labels,joint)
    w=(q[:,0]>=.6)*(1+(q[:,0:1]*q[:,1:]>=.6).sum(1))
    print('group counts at joint .6')
    flags=np.unpackbits(np.vstack([f for x,y,f in test]),axis=1).T.astype(bool)
    for rate in [.0715,.106785]:
        cutoff=np.quantile(q[labels>0,0],rate)
        print('matched miss',rate,cutoff,'false',np.mean(q[labels==0,0]>=cutoff))
    for rate in [.292121,.331603]:
        cutoff=np.quantile(q[labels==0,0],1-rate)
        print('matched false',rate,cutoff,'miss',np.mean(q[labels>0,0]<cutoff))
    for name,mask in zip(['hidden','ao','backpair','contour'],flags[12:]):
        zero=mask&(labels==0)
        print(name,mask.sum(),zero.sum(),(zero&(w>0)).sum(),(mask&(labels>0)&(w==0)).sum())
    for name,mask in zip('open nonmanifold splitborder cancel inverted copies small large bottom top alpha inward'.split(),flags):
        zero=mask&(labels==0)
        print(name,mask.sum(),zero.sum(),(zero&(w>0)).sum(),(mask&(labels>0)&(w==0)).sum())
    open_edge,nonman,border,cancel,inverted,copies,small,large,bottom,top,alpha,inward=flags[:12]
    for name,mask in [('seam',border&~open_edge&~nonman),('notborder',~border),
                      ('cancel_inward',cancel&inward),('inward_alpha',inward&alpha),
                      ('inward_seam',inward&border),('small_seam',small&border),
                      ('small_regular',small&~border),('open_alpha',open_edge&alpha),
                      ('interior_regular',~border&~cancel&~inward&~alpha)]:
        zero=mask&(labels==0)
        print(name,mask.sum(),zero.sum(),(zero&(w>0)).sum(),(mask&(labels>0)&(w==0)).sum())
    print('confusion',[(int((labels==j).sum()),int(((labels==j)&(w==0)).sum())) for j in range(16)])
