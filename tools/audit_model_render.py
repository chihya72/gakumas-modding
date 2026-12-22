"""Read-only audit of local AB mesh streams, material inputs and corresponding reference exports.

Run with a mods folder, libraries folder and optional --candidates folder.
Requires numpy, UnityPy and Pillow. No game process, vendor asset extraction or new files.
"""
import argparse
import collections
import gc
import json
import mmap
from pathlib import Path
import re

import numpy as np


def channel_ranges(image, width, height, fmt):
    """Inspect mip 0 only. Decode BC7 in strips to bound memory on 8K atlases."""
    if fmt == 4:
        pixels = np.frombuffer(image, dtype='u1', count=width*height*4).reshape(-1,4)
        return [(int(ch.min()), int(ch.max())) for ch in pixels.T]
    if fmt != 25:
        return None
    from PIL import Image
    stride = ((width + 3) // 4) * 16
    if len(image) < stride * ((height + 3) // 4):
        raise ValueError("Truncated BC7 base level")
    ranges = [(255, 0)] * 4
    for y in range(0, height, 128):
        rows = min(128, height-y)
        start = y // 4 * stride
        data = bytes(image[start:start + ((rows + 3) // 4) * stride])
        with Image.frombytes('RGBA', (width, rows), data, 'bcn', 7) as strip:
            ranges = [(min(a, c), max(b, d)) for (a,b),(c,d) in zip(ranges,strip.getextrema())]
    return ranges


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def streams(mesh):
    data = mesh['m_VertexData']
    count = data['m_VertexCount']
    raw = bytes(data['m_DataSize'])
    formats = {0: '<f4', 1: '<f2', 2: 'u1', 10: '<u4'}
    layout = {}
    sizes = {}
    for index, c in enumerate(data['m_Channels']):
        dim = c['dimension']
        if not dim:
            continue
        dtype = np.dtype(formats[c['format']])
        stream, off = c['stream'], c['offset']
        sizes[stream] = max(sizes.get(stream, 0), off + dtype.itemsize * dim)
        layout[index] = stream, off, dtype, dim
    start, base = 0, {}
    for stream in sorted(sizes):
        base[stream] = start
        start = (start + sizes[stream]*count + 15) & ~15
    if start != len(raw):
        raise ValueError(f"Unexpected vertex stream size {len(raw)} vs {start}")
    return {i: np.ndarray((count, dim), dtype, raw, base[s]+o, (sizes[s], dtype.itemsize))
            for i, (s, o, dtype, dim) in layout.items()}


def describe(n, t, color):
    # Interpret unorm8 as in the cached DMM outline VS. Report distributions
    # per stored vertex, not pixel coverage, physical width or visible artifacts.
    n, t = n.reshape(-1, 3), t.reshape(-1, 4)[:, :3]
    if color.dtype != np.uint8:
        color = np.clip(np.rint(color*255), 0, 255).astype('u1')
    r, g, b, a = color.reshape(-1, 4).T
    ink = r.astype('i4')*16 + (g >> 4)
    width = b & 15
    ln, lt = np.linalg.norm(n, axis=1), np.linalg.norm(t, axis=1)
    cos = np.sum(n*t, axis=1) / np.maximum(ln*lt, 1e-10)
    return dict(vertices=len(n), colors=len(np.unique(ink)), widths=len(np.unique(width)),
                disabled=round(float(np.mean(width == 0)*100), 2),
                full=round(float(np.mean(width == 15)*100), 2),
                black=round(float(np.mean(ink == 0)*100), 2),
                lut=len(np.unique(g & 15)), depthBias=len(np.unique(b >> 4)),
                rim=len(np.unique(a >> 4)), tangentCosMedian=round(float(np.median(cos)), 3),
                zeroNormal=int((ln < 1e-5).sum()), zeroTangent=int((lt < 1e-5).sum()))


def reference(path):
    if not path.is_file():
        return None
    v = read(path)
    if not all(v.get(k) for k in ['m_Colors','m_Tangents','m_Normals']):
        return {'incomplete': True}
    result = describe(*(np.asarray(v[k], dtype='f4') for k in ['m_Normals','m_Tangents','m_Colors']))
    uv1 = v.get('m_UV1')
    result.update(uv1=bool(uv1), nonzeroUV1=bool(uv1 and any(uv1)),
                  differentUV1=bool(uv1 and uv1 != v['m_UV0']),
                  shapes=len((v.get('m_Shapes') or {}).get('channels') or []))
    return result


def audit(path, libraries, refs):
    import UnityPy
    m = read(path)
    result = dict(id=m['id'], enabled=m.get('enabled'), build=m.get('buildId'), meshes=[],
                  textureFormats=collections.Counter(), textures=0, singleMip=0, textureBytes=0,
                  colorSpaceExceptions=[], transparent=[], replaceMaterials=[], maps=[])
    for rep in m['replacements']:
        result['replaceMaterials'].append(rep.get('replaceMaterials'))
        result['transparent'].extend([dict(slot=x['materialSlot'], renderer=x.get('rendererName'),
                                           queue=x.get('renderQueue'), props=x.get('props'))
                                      for x in rep.get('transparentMaterials', [])])
        env = UnityPy.load(str(path.parent / rep['bundle']))
        objects = {o.path_id:o for o in env.objects}
        for obj in objects.values():
            if obj.type.name == 'Texture2D':
                tex = obj.read_typetree()
                result['textures'] += 1
                result['singleMip'] += int(tex['m_MipCount'] == 1)
                result['textureFormats'][str(tex['m_TextureFormat'])] += 1
                result['textureBytes'] += tex['m_CompleteImageSize']
                name = tex['m_Name']
                image = tex.get('image data')
                entry = dict(name=name, width=tex['m_Width'], height=tex['m_Height'])
                if tex['m_TextureFormat'] in (4,25) and image and name.endswith(('_t1','_t4')):
                    entry['ranges'] = channel_ranges(image, tex['m_Width'], tex['m_Height'], tex['m_TextureFormat'])
                result['maps'].append(entry)
                if name.endswith(('_t0','_t1','_t4')) and tex['m_ColorSpace'] != int(not name.endswith('_t1')):
                    result['colorSpaceExceptions'].append(name)
            if obj.type.name != 'SkinnedMeshRenderer':
                continue
            smr = obj.read_typetree()
            name = objects[smr['m_GameObject']['m_PathID']].read_typetree()['m_Name']
            mesh = objects[smr['m_Mesh']['m_PathID']].read_typetree()
            data = streams(mesh)
            stats = describe(data[1], data[2], data[3])
            # Count only bit-identical vertex streams. Never collapse across differing
            # normals, UVs, colors, bone indices or skin weights.
            packed = np.concatenate([np.ascontiguousarray(data[i]).view('u1') for i in sorted(data)], axis=1)
            stats['uniqueStreams'] = int(len(np.unique(packed.view('V'+str(packed.shape[1])))))
            del packed
            stats.update(renderer=name, uv1=5 in data, shapes=len(mesh['m_Shapes']['channels']),
                         bindposes=len(mesh['m_BindPose']), submeshes=len(mesh['m_SubMeshes']),
                         invalidBones=int(((data[13]>=len(mesh['m_BindPose'])) & (data[12]>0)).sum()),
                         badWeightSum=int((np.abs(data[12].sum(1)-1)>.001).sum()),
                         nonfinite=sum(int((~np.isfinite(x)).sum()) for x in data.values()),
                         uvOutside=int(np.any((data[4]<0)|(data[4]>1),axis=1).sum()))
            part = 'hair' if rep['source'].endswith('_hair') else 'body'
            source = libraries / ('assetstudio-'+part+'-json') / rep['source'] / (name+'.json')
            if source not in refs:
                refs[source] = reference(source)
            stats.update(reference=refs[source], source=rep['source'])
            result['meshes'].append(stats)
    return result


def library_colors(libraries):
    """Inspect flat AssetStudio COLOR arrays without loading all skeletons or skin weights."""
    for tag in ('Body', 'Hair', 'HairProp'):
        folder = libraries / ('assetstudio-body-json' if tag == 'Body' else 'assetstudio-hair-json')
        results = []
        paths = list(folder.glob(f'*/Geo_{tag}.json'))
        for path in paths:
            if not path.stat().st_size:
                continue
            with path.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as buf:
                start = re.search(rb'"m_Colors"\s*:\s*\[', buf)
                if not start:
                    continue
                end = buf.find(b']', start.end())
                if end <= start.end():
                    continue
                values = np.fromstring(buf[start.end():end], sep=',', dtype='f4')
                if not len(values) or len(values) % 4:
                    continue
                _, g, b, a = np.rint(values.reshape(-1,4)*255).astype('u1').T
                results.append([len(np.unique(b & 15)), len(np.unique(g & 15)),
                                len(np.unique(a >> 4)), np.all((b & 15) == 15), np.any((b & 15) == 0)])
        if results:
            rows = np.array(results)
            yield dict(library=tag, files=len(paths), measured=len(rows),
                       medianWidthLutRim=np.median(rows[:,:3], axis=0).tolist(),
                       varyingWidthLutRim=(rows[:,:3]>1).sum(axis=0).tolist(),
                       allMax=int(rows[:,3].sum()), hasZero=int(rows[:,4].sum()))


def shader_inventory(cache):
    """Signature candidates are not proof of a draw or a particular material binding."""
    stages = collections.Counter()
    for path in sorted(cache.glob('*-??.txt')):
        stage = path.stem.split('-')[-1]
        stages[stage] += 1
        src = path.read_text(encoding='utf-8', errors='replace')
        inputs = src.split('Output signature', 1)[0]
        if stage == 'ps' and re.search(r'// COLOR\s+0\s+xyzw\s+2\b', inputs) and re.search(
                r'// TEXCOORD\s+2\s+xyzw\s+3\b', inputs):
            yield dict(shader=path.name, kind='surface candidate',
                       uv1=bool(re.search(r'// TEXCOORD\s+0\s+xyzw\s+0\s+NONE\s+float\s+xyzw', inputs)),
                       textures=sorted(set(re.findall(r'\bt\d+\b', src))),
                       discard='discard_' in src)
        if stage == 'vs' and '15.937500' in src and '0.06666667' in src:
            yield dict(shader=path.name, kind='packed vertex candidate',
                       usesTangent=bool(re.search(r'// TANGENT\s+0\s+xyzw\s+2\s+NONE\s+float\s+xyz', inputs)))
    yield dict(stages=stages)


def runtime_evidence(root):
    log = (root/'mod-plugin.log').read_text(encoding='utf-8',errors='replace').splitlines()
    starts = [i for i,line in enumerate(log) if '[BOOT]' in line]
    def counts(lines):
        submits=collections.Counter()
        for line in lines:
            match=re.search(r'\[GmiSubmit\].*?pass=(\w+).*?name=(\S+) slot=(\d+)',line)
            if match:
                submits['/'.join(match.groups())]+=1
        return dict(probeInstalled=sum('Hook installed: VLActorTransparentPass.Execute' in l for l in lines),
                    submittedSamples=dict(submits),
                    boundsApplied=sum('[GmiBounds] expand applied=1' in l for l in lines),
                    boundsFailed=sum('[GmiBounds] expand applied=0' in l for l in lines),
                    passExecuted=sum('VLActorTransparentPass.Execute FIRED' in l for l in lines),
                    bound=sum('Applied transparent materials:' in l for l in lines),
                    bakedSamples=sum(bool(re.search(r'\[GmiBaked\].*draws=[1-9]', l)) for l in lines),
                    mirrorSamples=sum(bool(re.search(r'\[GmiReflection\].*draws=[1-9]', l)) for l in lines),
                    noReset=sum('resetBounds=0 resetLocalBounds=0' in l for l in lines),
                    missingSlots=sum(bool(re.search(r'unpainted=[1-9]', l)) for l in lines))
    return dict(boots=len(starts), experimentalPassFile=(root/'vl-transparent-pass.on').is_file(),
                allLogs=counts(log), latest=counts(log[starts[-1]:]) if starts else None)


def run(mods, libraries, candidates=None, scan_library=False, shader_cache=None, runtime=None):
    import UnityPy
    UnityPy.config.FALLBACK_UNITY_VERSION = '2022.3.21f1'
    refs = {}
    if scan_library:
        yield from library_colors(libraries)
    if shader_cache:
        yield from shader_inventory(shader_cache)
    if runtime:
        yield runtime_evidence(runtime)
    for group, folder in [('live',mods), ('candidate',candidates)]:
        if not folder:
            continue
        for path in sorted(folder.glob('*/mod.json')):
            if not read(path).get('id','').endswith('-r3') and path.parent.name != 'hmsz-native-skirt-ribbon':
                continue
            yield dict(group=group, **audit(path, libraries, refs))
            gc.collect()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mods',type=Path)
    cli.add_argument('libraries',type=Path)
    cli.add_argument('--candidates',type=Path)
    cli.add_argument('--scan-library',action='store_true')
    cli.add_argument('--shader-cache',type=Path)
    cli.add_argument('--runtime',type=Path)
    for row in run(**vars(cli.parse_args())):
        print(json.dumps(row,ensure_ascii=False))
