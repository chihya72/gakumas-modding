"""Game-facing mesh streams. No Blender imports or changes to the source mesh."""
import numpy as np

CHANNELS = {'m_Vertices':3, 'm_Normals':3, 'm_Tangents':4, 'm_Colors':4,
            'm_UV0':2, 'm_UV1':2}


def _rows(geo):
    count = int(geo['m_VertexCount'])
    return {k: np.asarray(geo[k], dtype='<f4').reshape(count, width)
            for k, width in CHANNELS.items() if geo.get(k)}


def _sections(geo):
    ids = np.asarray(geo['m_Indices'], dtype=np.int64)
    for part in geo['m_SubMeshes']:
        start = part['firstByte']//2
        stop = start + part['indexCount']
        group = ids[start:stop] + part.get('baseVertex', 0)
        if len(group) != part['indexCount'] or len(group)%3 or (group < 0).any() or (group >= geo['m_VertexCount']).any():
            raise ValueError('Invalid triangle section')
        yield part, group


def compact(geo, masks=None):
    """Stable, exact equality in the stored stream format. Never weld seams by distance."""
    if (geo.get('m_Shapes') or {}).get('channels') or any(geo.get('m_UV'+str(i)) for i in range(2,8)):
        return None
    rows = _rows(geo)
    skin = geo['m_Skin']
    inputs = list(rows.values()) + [np.asarray([s[k] for s in skin],dtype=dtype)
                                    for k,dtype in [('weight','<f4'),('boneIndex','<i4')]]
    if masks is not None:
        inputs.append(np.asarray(masks,dtype='u1')[:,None])
    packed = np.concatenate([np.ascontiguousarray(x).view('u1') for x in inputs],axis=1)
    record = packed.view('V'+str(packed.shape[1])).ravel()
    indices, keep = [], []
    for part, group in _sections(geo):
        _, first, inv = np.unique(record[group],return_index=True,return_inverse=True)
        order = first.argsort()
        new = group[first[order]]
        remap = np.argsort(order)[inv.ravel()]
        if not np.array_equal(record[new[remap]], record[group]):
            raise ValueError('Triangle attributes changed during indexing')
        part.update(firstByte=len(indices)*2,firstVertex=len(keep) if len(new) else 0,
                    vertexCount=len(new),baseVertex=0)
        indices.extend((remap+len(keep)).tolist())
        keep.extend(new.tolist())
    old = geo['m_VertexCount']
    if not keep:
        return None
    for key, data in rows.items():
        geo[key] = data[keep].ravel().tolist()
    geo.update(m_VertexCount=len(keep), m_Skin=[skin[i] for i in keep], m_Indices=indices)
    if masks is not None:
        masks[:] = [masks[i] for i in keep]
    return old, len(keep)


def _unit(v):
    return v/np.maximum(np.linalg.norm(v,axis=1,keepdims=True),1e-9)


def _neighbours(points, reference):
    """Exact k-nearest with a spatial split and small numpy leaves, also in stock Blender."""
    k = min(8,len(reference))
    result = np.empty((len(points), k),dtype=np.int32)
    def visit(q, r):
        if len(q)*len(r) <= 90000 or len(q)<=16:
            delta = points[q,None,:]-reference[r][None,:,:]
            dist = np.einsum('ijk,ijk->ij',delta,delta)
            result[q] = r[np.argpartition(dist,k-1,axis=1)[:,:k]]
            return
        xyz = points[q]
        axis = np.ptp(xyz,axis=0).argmax()
        mid = len(q)//2
        order = q[np.argpartition(xyz[:,axis],mid)]
        for group in (order[:mid],order[mid:]):
            box = points[group]
            lo,hi = box.min(0),box.max(0)
            center = (lo+hi)*.5
            delta = reference[r]-center
            distances = np.einsum('ij,ij->i',delta,delta)
            bound = np.sqrt(np.partition(distances,k-1)[k-1])+np.linalg.norm(hi-lo)+1e-7
            visit(group,r[distances<=bound*bound])
    if len(points) and k:
        visit(np.arange(len(points)),np.arange(len(reference)))
    return result


def _weights(mesh):
    skin = mesh.get('m_Skin')
    names = mesh.get('m_BoneNameHashes')
    if not skin or not names:
        return None
    hashes = np.asarray(names,dtype='i8') & 0xffffffff
    bone = np.asarray([s['boneIndex'] for s in skin])
    w = np.asarray([s['weight'] for s in skin])
    dominant = bone[np.arange(len(w)),w.argmax(1)]
    return np.where((dominant>=0)&(dominant<len(hashes)),hashes[dominant.clip(0,len(hashes)-1)],0)


def hair_streams(geo, source, indices, masks=None, preserve_tangent=False):
    """Transfer one renderer at a time. Packed hair fields must never be averaged."""
    if not source.get('m_VertexCount') or not source.get('m_Colors'):
        raise ValueError("发型或发饰模板缺少原版 COLOR，请检查对应网格 JSON")
    src, dst = _rows(source), _rows(geo)
    p, s = dst['m_Vertices'], src['m_Vertices']
    ix = np.asarray(indices, dtype=np.int64)
    direct = (ix.shape == (len(p),) and np.all((ix >= 0) & (ix < len(s)))
              and np.allclose(p, s[ix], atol=1e-5, rtol=0))
    if not direct:
        # Choose a single sample. Opposite sides of thin strands often coincide.
        normals, ref_normals = _unit(dst['m_Normals']), _unit(src['m_Normals'])
        _, first, rev = np.unique(np.column_stack((p,normals)), axis=0,
                                  return_index=True, return_inverse=True)
        candidates = _neighbours(p[first], s)
        distance = np.linalg.norm(p[first,None] - s[candidates], axis=2)
        alignment = (normals[first,None] * ref_normals[candidates]).sum(2).clip(-1,1)
        score = distance + .022 * (1 - alignment)
        ix = candidates[np.arange(len(first)),score.argmin(1)][rev.ravel()]
    rgba = src['m_Colors'][ix].copy()
    if masks is not None and np.any(masks):
        flags = np.asarray(masks,dtype='u1')
        packed = np.rint(np.clip(rgba,0,1)*255).astype('u1')
        authored = np.rint(np.clip(dst['m_Colors'],0,1)*255).astype('u1')
        for bit, channel, bits in [(1,0,255),(1,1,240),(2,1,15),(4,2,15),(8,3,240)]:
            sel = (flags & bit) != 0
            packed[sel,channel] = (packed[sel,channel] & (255 ^ bits)) | (authored[sel,channel] & bits)
        rgba = packed.astype('f4')/255
    geo['m_Colors'] = rgba.ravel().tolist()
    if direct and 'm_Tangents' in src:
        geo['m_Tangents'] = src['m_Tangents'][ix].ravel().tolist()
    elif not preserve_tangent and 'm_Tangents' in src:
        # Fade the reference smoothing correction out on unrelated surfaces.
        ref = _unit(src['m_Tangents'][ix,:3])
        t = dst['m_Tangents']
        blend = np.clip(1-np.linalg.norm(p-s[ix],axis=1)/.026,0,1)
        blend *= (ref*normals).sum(1) > .4
        t[:,:3] = _unit(t[:,:3] + (ref-ref_normals[ix])*blend[:,None])
        geo['m_Tangents'] = t.ravel().tolist()
    return bool(direct)


def transfer(geo, source, component, *, masks=None, preserve_tangent=False):
    """Use close surfaces of the same host section. Do not paint extra transparent slots."""
    if not source.get('m_Colors') or not source.get('m_Normals') or not source.get('m_Indices'):
        return {}
    src, dst = _rows(source), _rows(geo)
    s, p = src['m_Vertices'], dst['m_Vertices']
    sn, n = _unit(src['m_Normals']), _unit(dst['m_Normals'])
    rgba = np.rint(np.clip(dst['m_Colors'],0,1)*255).astype('u1')
    original = rgba.copy()
    ref = np.rint(np.clip(src['m_Colors'],0,1)*255).astype('u1')
    mask = np.zeros(len(p),dtype='u1') if masks is None else np.asarray(masks,dtype='u1')
    sb, db = _weights(source), _weights(geo)
    changed = 0
    # AssetStudio firstByte reflects the real index format. The authoring JSON uses R16 offsets.
    for (part,ix), host in zip(_sections(geo),source.get('m_SubMeshes',[])):
        first = host['firstByte']//(4 if source['m_VertexCount']>65535 else 2)
        ids = np.unique(source['m_Indices'][first:first+host['indexCount']])+host.get('baseVertex',0)
        ix = np.unique(ix)
        if not len(ids) or not len(ix) or ids.max()>=len(s):
            continue
        # Expanded loops share queries. Keep sides of a hard edge separate.
        f = np.column_stack((p[ix],n[ix]))
        _, unique, inv = np.unique(f,axis=0,return_index=True,return_inverse=True)
        cand = ids[_neighbours(p[ix[unique]],s[ids])[inv.ravel()]]
        dist = np.linalg.norm(p[ix,None]-s[cand],axis=2)
        dot = (n[ix,None]*sn[cand]).sum(2).clip(-1,1)
        score = dist + (1-dot)*.022
        if sb is not None and db is not None:
            score += ((sb[cand]!=db[ix,None]) & (db[ix,None]!=0))*.012
        scale = .045 if component=='body' else .026
        weights = np.exp(-score/.009) * np.clip((dot-.15)/.55,0,1)
        total = weights.sum(1)
        weights /= np.maximum(total[:,None],1e-20)
        best = cand[np.arange(len(ix)),weights.argmax(1)]
        alpha = np.clip(1-score.min(1)/scale,0,1)*(total>1e-9)
        alpha = np.where((score.min(1)<.002)&(total>1e-9),1.,alpha)
        changed += int((alpha>0).sum())
        # m_bdy contains skin AND cloth. A nearby sleeve or skirt is not a
        # material match. Even discrete LUT choices interpolate in the PS.
        if component != 'body':
            strong = alpha>.55
            k = ix[strong]
            b = ref[best[strong]]
            rgba[k,1] = (rgba[k,1]&240)|(b[:,1]&15)
            rgba[k,2] = (b[:,2]&240)|(rgba[k,2]&15)
        for channel,shift in ([(2,0)] if component=='body' else [(2,0),(3,4)]):
            values = (ref[cand,channel]>>shift)&15
            avg = (values*weights).sum(1)
            avg = np.where(alpha==1,(ref[best,channel]>>shift)&15,avg)
            old = (rgba[ix,channel]>>shift)&15
            val = np.rint(old+(avg-old)*alpha).astype('u1')
            rgba[ix,channel] = (rgba[ix,channel] & (255 ^ (15<<shift))) | (val<<shift)
        if not preserve_tangent and 'm_Tangents' in src:
            refdir = _unit(src['m_Tangents'][best,:3])
            t = dst['m_Tangents'][ix,:3]
            good = (refdir*n[ix]).sum(1)>.4
            # Transfer the smoothing correction relative to the local surface.
            dst['m_Tangents'][ix,:3] = _unit(t+(refdir-sn[best])*(alpha*good)[:,None])
    # Preserve garment-specific outline hue, handwritten fields and overrides.
    for bit,channel,bits in [(2,1,15),(4,2,15),(8,3,240)]:
        selected = (mask&bit)!=0
        rgba[selected,channel] = (original[selected,channel]&bits)|(rgba[selected,channel]&(255^bits))
    geo['m_Colors'] = (rgba.astype('f4')/255).ravel().tolist()
    geo['m_Tangents'] = dst['m_Tangents'].ravel().tolist()
    return dict(matched=changed, widths=len(np.unique(rgba[:,2]&15)),
                lut=len(np.unique(rgba[:,1]&15)), rim=len(np.unique(rgba[:,3]>>4)))
