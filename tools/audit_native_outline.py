"""Read-only audit of AssetStudio mesh streams for the e0ceaa85 outline variant."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import numpy as np


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1.e-10)


def audit(mesh):
    def field(name, size):
        return np.asarray(mesh[name], dtype=np.float32).reshape(-1, size)
    p = field('m_Vertices', 3)
    n = unit(field('m_Normals', 3))
    t = field('m_Tangents', 4)[:, :3]
    rgba = np.rint(field('m_Colors', 4) * 255).astype(np.uint16)
    if not len(p):
        return {'empty': 1}
    if not len(t) or not len(rgba) or not len(n):
        return {'incomplete': 1}
    assert len(p) == len(n) == len(t) == len(rgba) == mesh['m_VertexCount']
    ink = (rgba[:, 0] << 4) | (rgba[:, 1] >> 4)
    width = rgba[:, 2] & 15
    ix = np.asarray(mesh['m_Indices'], dtype=int)
    out = dict(meshes=1, colors=len(np.unique(ink)), widths=len(np.unique(width)),
               zero_width=int(not width.any()), multi_ink=int(np.ptp(ink)>0),
               multi_width=int(np.ptp(width)>0), corners=0, enabled=0, invalid=0,
               normal_misses=0, mean_misses=0, seam_groups=0, split_ink=0, split_width=0)
    for part in mesh['m_SubMeshes']:
        first = part['firstByte'] // (4 if len(p)>65535 else 2)
        indices = ix[first:first+part['indexCount']] + part.get('baseVertex', 0)
        ids, remap = np.unique(indices, return_inverse=True)
        if not len(ids):
            continue
        # Count a vertex once per submesh, never merge across material sections.
        _, inv, count = np.unique(p[ids], axis=0, return_inverse=True, return_counts=True)
        inv = inv.ravel()
        out['seam_groups'] += int((count>1).sum())
        for key, values in [('split_ink',ink[ids]), ('split_width',width[ids])]:
            lo, hi = np.full(len(count),4096), np.zeros(len(count),int)
            np.minimum.at(lo,inv,values)
            np.maximum.at(hi,inv,values)
            out[key] += int((lo!=hi).sum())
        summed = np.zeros((len(count),3))
        np.add.at(summed,inv,n[ids])
        visible = width[ids]>0
        valid = np.linalg.norm(t[ids],axis=1)>1.e-6
        out['corners'] += len(ids)
        out['invalid'] += int((visible & ~valid).sum())
        out['enabled'] += int((visible & valid).sum())
        # Compare geometric normals without assuming that the game used a
        # specific DCC. Orient each face to the mesh's stored normal convention.
        groups = inv[remap.ravel()].reshape(-1,3)
        tri = indices.reshape(-1,3)
        points = p[tri]
        ab,ac = points[:,1]-points[:,0], points[:,2]-points[:,0]
        face = np.cross(ab,ac)
        face[(face*n[tri].sum(1)).sum(1)<0] *= -1
        area = np.zeros_like(summed)
        angles = np.zeros_like(summed)
        flat = np.zeros_like(summed)
        face_unit = unit(face)
        for j in range(3):
            x = points[:,(j+1)%3]-points[:,j]
            y = points[:,(j+2)%3]-points[:,j]
            angle = np.arctan2(np.linalg.norm(face,axis=1), (x*y).sum(1))
            np.add.at(area,groups[:,j],face)
            np.add.at(flat,groups[:,j],face_unit)
            np.add.at(angles,groups[:,j],face_unit*angle[:,None])
        for key, candidate in [('normal_misses',n[ids]),('mean_misses',unit(summed)[inv]),
                               ('area_misses',unit(area)[inv]),('angle_misses',unit(angles)[inv]),
                               ('face_misses',unit(flat)[inv])]:
            cosine = (candidate*unit(t[ids])).sum(1)
            out[key] = out.get(key,0) + int((visible & valid & (cosine < np.cos(np.radians(5)))).sum())
    return out


def read(path):
    try:
        return audit(json.loads(path.read_bytes()))
    except Exception as exc:
        raise ValueError(str(path)) from exc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('library', type=Path)
    ap.add_argument('--workers', type=int, default=4)
    args = ap.parse_args()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for name in ('Body','Hair','HairProp'):
            folder = 'body' if name=='Body' else 'hair'
            paths = sorted((args.library / f'assetstudio-{folder}-json').glob(f'*/Geo_{name}.json'))
            if not paths:
                ap.error(f'No Geo_{name}.json in {args.library}')
            rows = list(pool.map(read, paths))
            stats = {k:sum(r.get(k,0) for r in rows) for k in sorted(set().union(*rows))}
            for key in ('colors','widths'):
                stats[key+'_median'] = float(np.median([r[key] for r in rows if key in r]))
            print(name, len(rows), json.dumps(stats), flush=True)


if __name__ == '__main__':
    main()
