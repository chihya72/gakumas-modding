"""Source strand reuse and read-only garment diagnostics."""
import math
import re
from collections import defaultdict
from copy import deepcopy
from pathlib import Path

import numpy as np


def sections(vertices, edges):
    """Connected pieces in the selected subgraph. Coincident layers are not welded."""
    parent = {v:v for v in vertices}

    def find(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in edges:
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    result = defaultdict(list)
    for i in parent:
        result[find(i)].append(i)
    return sorted(result.values(), key=len, reverse=True)


def local_resources(roots, asset):
    """Search direct siblings only. Never silently choose a different costume."""
    paths = {}
    if not re.fullmatch(r"mdl_chr_[\w-]+_(?:body|hair)", asset):
        return paths
    kind = asset.rsplit("_", 1)[-1]
    for root in roots:
        if not root:
            continue
        folder = Path(root)
        if folder.is_file():
            folder = folder.parent
        if folder.name == asset:
            folder = folder.parent
        if folder.name in ("templates", "all_body", "all_hair",
                           "assetstudio-body-json", "assetstudio-hair-json"):
            folder = folder.parent
        for base in (folder, folder / "libraries"):
            for key, p in (
                ("template", base / "templates" / ("template_" + asset + ".bundle")),
                ("reference", base / ("assetstudio-" + kind + "-json") / asset /
                 ("Geo_Body.mesh.json" if kind == "body" else "Geo_Hair.mesh.json")),
                ("donor", base / ("all_" + kind) / asset),
            ):
                if p.is_file():
                    paths.setdefault(key, p)
                elif key == "reference" and p.parent.is_dir():
                    mesh = p.parent / p.name.replace(".mesh.json", ".json")
                    if mesh.is_file():
                        paths.setdefault(key, mesh)
    return paths


def strand_paths(parents, pool):
    """Only follow explicit parent edges. Never linearise a branch."""
    children = defaultdict(list)
    for key in pool:
        if parents.get(key) in pool:
            children[parents[key]].append(key)
    for root in sorted(pool):
        parent = parents.get(root)
        if parent in pool and len(children[parent]) == 1:
            continue
        path = [root]
        while len(children[path[-1]]) == 1:
            nxt = children[path[-1]][0]
            if nxt in path:
                raise ValueError("骨架存在循环")
            path.append(nxt)
        yield path


def family(name):
    patterns = (("skirt", "skirt|スカート|裙|petticoat|hem[_ .]"),
                ("ribbon", "ribbon|リボン|飘带|缎带|streamer|(?:^|[_ .])bow[_ .]"),
                ("cloth", "cloth|mantle|cape|披风|poncho|veil|ベール"),
                ("sleeve", "sleeve|袖"))
    return next((k for k,p in patterns if re.search(p,name,re.I)), "")


def choose_column(chain, points, donors):
    """Prefer a matching source, side and actual length over name heuristics."""
    length = np.linalg.norm(np.diff(points, axis=0), axis=1).sum()
    if length < 1e-6:
        raise ValueError("来源骨链长度为零")
    def score(pair):
        profile, col = pair
        coords = np.asarray([b['position'] for b in col])
        distance = np.linalg.norm(np.diff(coords,axis=0),axis=1).sum()
        return (0 if chain[0]==col[0]['source'] else 2,
                int(points[0,0]*coords[0,0] < -1e-6),
                abs(math.log(max(distance,1e-6)/length))
                + np.linalg.norm(coords[0]-points[0]) + .08*abs(len(chain)+1-len(col)))
    return min(donors,key=score)


def ring_correspondence(points, columns):
    """Order-preserving angular fit, even when a skirt has extra pleats."""
    n,m=len(points),len(columns)
    def directions(rows):
        plane=np.array(rows)[:,[0,2]]
        plane-=plane.mean(axis=0)
        return np.arctan2(plane[:,1],plane[:,0])
    src=directions(points)
    ref=directions([c[0]['position'] for c in columns])
    best=None
    for shift in range(m):
        for offset in range(n):
            ids=(np.floor((np.arange(n)*m+offset)/n).astype(int)+shift)%m
            cost=float(np.sum(1-np.cos(src-ref[ids])))
            if best is None or cost<best[0]:
                best=cost,ids
    return [columns[i] for i in best[1]]


def adapt_column(chain, col, tip):
    """Reuse complete physical records. Only repeat/skip midpoints for different lengths."""
    result = []
    for j,name in enumerate([*chain,tip]):
        if j == len(chain):
            index = len(col)-1
        elif not j:
            index = 0
        else:
            index = max(1,min(len(col)-2,round(j*(len(col)-2)/max(1,len(chain)-1))))
        sample = deepcopy(col[index])
        sample.update(name=name)
        result.append(sample)
    return result


def motion_summary(lines):
    """Pair by capture and frame, never across outfits or reloads."""
    captures={}
    requested={}
    for line in lines:
        head=re.search(r"\[SwingPairs\] id=(\d+) paired=(\d+) requested=(\d+)",line)
        if head:
            key,paired,total=head.groups()
            captures[key]={}
            requested[key]=(int(paired),int(total))
        if "[SwingFrame] " not in line:
            continue
        fields=line.split("[SwingFrame] ",1)[1].split(maxsplit=5)
        if len(fields)!=6:
            continue
        key,frame,node,donor,role,rows=fields
        try:
            records=np.array([[float(k) for k in r.split(",")] for r in rows.strip().split(";") if r])
            if records.shape!=(4,15) or not np.isfinite(records).all():
                continue
            last=int(frame)
        except ValueError:
            continue
        track=captures.setdefault(key,{}).setdefault((node,donor,role),{})
        track.update(zip(range(last-3,last+1),records))
    result=[]
    def unit(q):
        return q/np.maximum(1e-9,np.linalg.norm(q,axis=1,keepdims=True))
    def angle(a,b):
        return np.degrees(2*np.arccos(np.clip(abs((a*b).sum(1)),0,1)))
    def stats(values):
        return np.percentile(values,[50,95,100]).round(4).tolist()
    for key,tracks in captures.items():
        for (node,donor,role),samples in tracks.items():
            frames=sorted(samples)
            a=np.array([samples[i] for i in frames])
            t=a[:,0]
            dt=np.diff(t)
            q,r=unit(a[:,1:5]),unit(a[:,8:12])
            step,ref=angle(q[1:],q[:-1]),angle(r[1:],r[:-1])
            valid=(np.diff(frames)==1)&(dt>1e-5)&(dt<.15)&(step<90)&(ref<90)
            # A gap or reset splits the time series. Compare the longest continuous run.
            runs=np.split(np.arange(len(t)),np.flatnonzero(~valid)+1)
            ix=max(runs,key=len)
            if len(ix)<4:
                continue
            t=t[ix]
            x=angle(q[ix],q[ix[0]])
            y=angle(r[ix],r[ix[0]])
            v=step[ix[:-1]]/np.diff(t)
            u=ref[ix[:-1]]/np.diff(t)
            p,b=a[ix,5:8],a[ix,12:15]
            delta=np.linalg.norm((p-p[0])-(b-b[0]),axis=1)*1000
            def settle(speed):
                # Only report a decay when the trace actually ends at rest.
                moving=np.flatnonzero(speed>max(2.,speed.max()*.05))
                if len(moving) and t[-1]-t[moving[-1]+1]>=.2:
                    return round(float(t[moving[-1]+1]-t[speed.argmax()]),4)
            result.append(dict(capture=key,node=node,donor=donor,role=role,frames=len(ix),
                paired=requested.get(key,(len(tracks),len(tracks))),
                angleError=stats(abs(x-y)),speedError=stats(abs(v-u)),positionErrorMm=stats(delta),
                localAngle=stats(angle(q[ix],r[ix])),peakDegrees=[float(x.max()),float(y.max())],
                peakLagMs=round(float(t[x.argmax()]-t[y.argmax()])*1000,2) if min(x.max(),y.max())>.1 else None,
                decaySeconds=[settle(v),settle(u)]))
    if not result:
        raise ValueError("没有连续配对样本，请检查测试包、原版参考和 Runtime 日志")
    return result


def review_weights(vertices, names, mapped, target, keep=()):
    """Count truncation after folding aliases, not before. Never touch source weights."""
    keep = set(keep)
    missing, truncated, merged, zero = [], [], [], []
    worst = 0.
    for v in vertices:
        accum = defaultdict(float)
        n = 0
        for g in v.groups:
            name = names.get(g.group)
            if not name or g.weight <= 0:
                continue
            dest = name if name in keep else mapped.get(name, name)
            if dest not in target and dest not in keep:
                missing.append(v.index)
                continue
            accum[dest] += g.weight
            n += 1
        if not accum:
            zero.append(v.index)
        if len(accum) < n:
            merged.append(v.index)
        if len(accum)>4:
            truncated.append(v.index)
            worst=max(worst,sum(sorted(accum.values(),reverse=True)[4:])/sum(accum.values()))
    return dict(missing=sorted(set(missing)), unbound=zero, merged=merged,
                truncated=truncated, maxLoss=worst)
