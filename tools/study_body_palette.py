"""Estimate an island's constant outline palette entry from sampled texture statistics."""
from study_body_outline import *

def summarize(path):
    a,colors,rows=load(path)
    result=[]
    for k,tri,ids,maps in rows:
        root=np.arange(len(a))
        while True:
            old=root.copy()
            np.minimum.at(root,root[tri].ravel(),np.repeat(root[tri].min(1),3))
            root=root[root]
            if np.array_equal(old,root):break
        group,size=np.unique(root[ids],return_counts=True,return_inverse=True)[1:]
        group=group.ravel()
        col=colors[ids]
        ink=col[:,0]*16+col[:,1]//16
        lo=np.full(len(size),4096);hi=np.zeros(len(size),int)
        np.minimum.at(lo,group,ink);np.maximum.at(hi,group,ink)
        features=[]
        for m in [maps[0],maps[2]]:
            for val in [m[:,:3],np.where(m[:,:3]<=10,m[:,:3]/3294.6,((m[:,:3]/255+.055)/1.055)**2.4)*255]:
                sums=np.zeros((len(size),3))
                np.add.at(sums,group,val)
                features.append(sums/size[:,None])
        result.append(np.column_stack([size,lo,hi,np.full(len(size),k),*features]))
    gc.collect()
    return len(a)%5,np.vstack(result)

if __name__=='__main__':
    paths=sorted((Path(__file__).resolve().parents[2]/'mod-workspace/libraries/all_body').glob('mdl*'))
    with ProcessPoolExecutor(max_workers=6) as pool:
        data=[]
        for j,r in enumerate(pool.map(summarize,paths)):
            data.append(r)
            if j%100==0:print(j,flush=True)
    train,test=[np.vstack([r for k,r in data if bool(k)==flag]) for flag in [True,False]]
    for rows in (train,test):
        print('all/constant',len(rows),(rows[:,1]==rows[:,2]).sum(),rows[:,0].sum(),rows[rows[:,1]==rows[:,2],0].sum())
    train=train[train[:,1]==train[:,2]]
    test=test[test[:,1]==test[:,2]]
    for k in [4,7,10,13]:
        for bins in [8,16]:
            def index(rows):return rgb((rows[:,k:k+3]*bins/256).astype(int))
            key=index(train)*4096+train[:,1].astype(int)
            unique,inv=np.unique(key,return_inverse=True)
            counts=np.bincount(inv.ravel(),weights=train[:,0])
            table=np.full(4096,int(np.bincount(train[:,1].astype(int),weights=train[:,0]).argmax()))
            for j in counts.argsort():table[unique[j]//4096]=unique[j]%4096
            pred=table[index(test)]
            same=pred==test[:,1]
            print(k,bins,'island/vertex',same.mean(),np.average(same,weights=test[:,0]))
