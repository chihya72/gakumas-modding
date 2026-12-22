// Offline two-sided nearest-hit distances. Coordinates are normalized by body height.
#include <algorithm>
#include <vector>
#include <cmath>
struct V {
    float x[3];
    float operator[](int i)const{return x[i];}
    V operator-(V a)const{return {x[0]-a[0],x[1]-a[1],x[2]-a[2]};}
};
V cross(V a,V b){return {a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]};}
float dot(V a,V b){return a[0]*b[0]+a[1]*b[1]+a[2]*b[2];}
struct Face {V a,b,c,ctr; int id;};
struct Node {V lo,hi; int start,end,skip;};
struct Tree {
    std::vector<Node> nodes;
    std::vector<Face> faces;
    void build(int l,int r){
        int at=int(nodes.size());
        Node n={{1e10f,1e10f,1e10f},{-1e10f,-1e10f,-1e10f},l,r,0};
        for(int i=l;i<r;i++)for(int j=0;j<3;j++){
            auto &f=faces[i];
            n.lo.x[j]=std::min({n.lo[j],f.a[j],f.b[j],f.c[j]});
            n.hi.x[j]=std::max({n.hi[j],f.a[j],f.b[j],f.c[j]});
        }
        nodes.push_back(n);
        if(r-l>6){
            V size=n.hi-n.lo;
            int k=size[1]>size[0]?1:0;
            if(size[2]>size[k])k=2;
            int mid=(l+r)/2;
            std::nth_element(faces.begin()+l,faces.begin()+mid,faces.begin()+r,
                [k](const Face&a,const Face&b){return a.ctr[k]<b.ctr[k];});
            nodes[at].end=l;
            build(l,mid);build(mid,r);
        }
        nodes[at].skip=int(nodes.size());
    }
    float ray(V o,V d,int &hit){
        float best=4.f;
        hit=-1;
        V inv;
        for(int k=0;k<3;k++)inv.x[k]=std::abs(d[k])<1e-10f?1e10f:1.f/d[k];
        for(int i=0;i<int(nodes.size());){
            const Node& n=nodes[i];
            float mn=0,mx=best;
            for(int k=0;k<3;k++){
                float a=(n.lo[k]-o[k]-1e-7f)*inv[k],b=(n.hi[k]-o[k]+1e-7f)*inv[k];
                mn=std::max(mn,std::min(a,b));mx=std::min(mx,std::max(a,b));
            }
            if(mx<mn){i=n.skip;continue;}
            i++;
            for(int j=n.start;j<n.end;j++){
                const Face& f=faces[j];
                V u=f.b-f.a,v=f.c-f.a,h=cross(d,v);
                float det=dot(u,h);
                if(std::abs(det)<1e-13f)continue;
                V s=o-f.a;
                float a=dot(s,h)/det;
                if(a<0||a>1)continue;
                V q=cross(s,u);
                float b=dot(d,q)/det;
                if(b<0||a+b>1)continue;
                float t=dot(v,q)/det;
                if(t>1e-5f&&t<best){best=t;hit=f.id;}
            }
        }
        return best;
    }
};
extern "C" __declspec(dllexport) void trace(int n,int m,int count,V*p,int*tri,V*dirs,float*out,int*hits){
    Tree tree;
    for(int i=0;i<m;i++){
        V a=p[tri[3*i]],b=p[tri[3*i+1]],c=p[tri[3*i+2]];
        V ctr;
        for(int k=0;k<3;k++)ctr.x[k]=(a[k]+b[k]+c[k])/3;
        tree.faces.push_back({a,b,c,ctr,i});
    }
    tree.build(0,m);
    for(int i=0;i<n;i++)for(int j=0;j<count;j++){
        int k=i*count+j;
        out[k]=tree.ray(p[i],dirs[k],hits[k]);
    }
}
