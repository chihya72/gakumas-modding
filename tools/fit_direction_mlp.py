"""Offline nonlinear direction regression, NumPy only."""
from fit_body_direction import np, Path, ProcessPoolExecutor, read, solve, dot, unit
from functools import partial
import sys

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

def init(rng,n,width):
    params=[]
    for i,j in [(n,48),(48,32),(32,width)]:
        params.extend([(rng.normal(size=(i,j))*(.02 if j==width else np.sqrt(2/i))).astype('f4'),np.zeros(j,'f4')])
    return params

def forward(z,x,p):
    a=np.maximum(z@p[0]+p[1],0)
    b=np.maximum(a@p[2]+p[3],0)
    weights=b@p[4]+p[5]
    v=x[:,:,0]+np.einsum('ijk,ik->ij',x,weights)
    return a,b,v

def step(z,x,y,p,m,s,t,lr,eps,tail):
    a,b,v=forward(z,x,p)
    length=np.maximum(np.sqrt(dot(v,v))[:,None],.01)
    u=v/length
    e=u-y
    # Smooth absolute chord loss with a small penalty for non-unit output.
    grad=(e-u*dot(u,e)[:,None])/length/np.sqrt(dot(e,e)[:,None]+eps**2)+.05*(length-1)*u
    grad+=tail*(v-y)
    dc=np.einsum('ijk,ij->ik',x,grad)/len(x)
    db=(dc@p[4].T)*(b>0)
    da=(db@p[2].T)*(a>0)
    for i,g in enumerate([z.T@da,da.sum(0),a.T@db,db.sum(0),b.T@dc,dc.sum(0)]):
        m[i]*=.9
        m[i]+=.1*g
        s[i]*=.999
        s[i]+=.001*g*g
        p[i]-=lr*np.sqrt(1-.999**t)/(1-.9**t)*m[i]/(np.sqrt(s[i])+1e-7)

def metrics(v,y):
    d=np.degrees(np.arccos(np.clip(dot(unit(v.astype(float)),y),-1,1)))
    return np.array([len(d),d.sum(),*((d>v).sum() for v in [1,5,15,30,60,90,150])])

def show(name,results,ref):
    scores=np.stack(results)
    r=scores.sum(0)
    print(name,'counts',r.astype(int),'mean and rates',np.round(r[1:]/r[0],7),'wins5',sum(scores[:,3]<ref[:,3]),flush=True)

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace'/'libraries'/'all_body').glob('mdl*'))
    test=[]
    train=[]
    quad='--quad' in sys.argv
    width=17 if quad else 14
    stats=np.zeros((504,width+1,width+1))
    rng=np.random.default_rng(123)
    with ProcessPoolExecutor(max_workers=6) as pool:
        for i,(part,x,k,y) in enumerate(pool.map(partial(read,raw_samples=True,topology=quad or '--topology' in sys.argv,quad=quad),paths)):
            if not part:
                test.append((x,k,y))
            else:
                z=np.concatenate([x,(y-x[:,:,0])[:,:,None]],axis=2)
                key=k if k.ndim==1 else k[:,0].astype(int)
                order=key.argsort()
                bins,starts=np.unique(key[order],return_index=True)
                blocks=np.split(z[order].reshape(-1,width+1),starts[1:]*3)
                stats[bins]+=np.stack([b.T@b for b in blocks])
                train.append((x,k,y.astype('f4')))
            if i%100==0:print(i,flush=True)
    coef=solve(stats)
    def lookup(k):
        return coef[k if k.ndim==1 else k[:,0].astype(int)]
    ref=np.stack([metrics(x[:,:,0]+np.einsum('ijk,ik->ij',x,lookup(k)),y) for x,k,y in test])
    show('ridge',ref,ref)
    print('models',len(train),len(test))
    sample=np.vstack([encode(x[::40],k[::40]) for x,k,y in train])
    mu=sample.mean(0)
    scale=np.maximum(sample.std(0),.15)
    def features(x,k):
        return np.clip((encode(x,k)-mu)/scale,-5,5)
    p=init(rng,len(mu),width)
    m=[np.zeros_like(v) for v in p]
    s=[np.zeros_like(v) for v in p]
    t=0
    # Subsample the first three passes, then use every training vertex.
    for epoch in range(6):
        order=rng.permutation(len(train))
        for start in range(0,len(train),24):
            rows=[train[j] for j in order[start:start+24]]
            x,k,y=[np.concatenate(col) for col in zip(*rows)]
            ind=rng.permutation(len(k))
            if epoch<3:ind=ind[:len(ind)//3]
            x,k,y=x[ind],k[ind],y[ind]
            z=features(x,k)
            for j in range(0,len(x),2048):
                sl=slice(j,j+2048)
                t+=1
                step(z[sl],x[sl],y[sl],p,m,s,t,[.003,.002,.001,.0005,.0005,.00025][epoch],
                     [.08,.05,.03,.025,.04,.04][epoch],[0,0,0,0,3,5][epoch])
        show(epoch,[metrics(forward(features(x,k),x,p)[2],y) for x,k,y in test],ref)
    if quad and '--export' in sys.argv:
        np.savez_compressed(Path(__file__).resolve().parents[1]/'gakumas_mi'/'direction.npz',mu,scale,*p)
    mixed=[]
    for x,k,y in test:
        ridge=unit(x[:,:,0]+np.einsum('ijk,ik->ij',x,lookup(k)))
        net=unit(forward(features(x,k),x,p)[2])
        weight=np.clip((1-dot(net,ridge))/.25,0,1)[:,None]
        mixed.append(metrics(net*(1-weight)+ridge*weight,y))
    show('blend',mixed,ref)
