"""Read-only actor pipeline evidence from an existing local IL2CPP Inspector workspace.

Requires Python capstone for ARM64. No live game, IDA session or extraction step.
Inputs: an existing 3.x iOS workspace with inspector/*.json, input/UnityFramework,
decrypted/global-metadata.dec.dat, and optionally DMM v31 metadata and UnityPy shader.
"""
import argparse
import json
import mmap
from pathlib import Path
import re
import struct


def mapping(path):
    with path.open('rb') as src:
        return mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ)


RENDER_TYPES = {
    'CampusActorParameterPass', 'CampusActorRenderPass', 'CampusActorRendererFeature',
    'CampusActorMaterialEffect', 'CampusActorMaterialProperty', 'VLActorParameterPass',
    'VLActorGBuffer', 'VLActorTransparentPass', 'VLActorSkinningModel', 'VLActorSkinningSystem',
    'VLSRPRenderer', 'VLSimpleRenderer', 'VLDeferredPass', 'VLPreDepthIDPass',
    'VLMotionVectorRenderPass', 'VLVirtualEffectGBuffer', 'VLOutline', 'VLJumpFloodOutline',
    'VLPostProcessPass', 'PostProcessPass', 'VLDOFPasses', 'VLActorShadow', 'ActorShadowPass',
    'VLActorShadowGroup', 'VLScreenSpaceReflection', 'VLGlobalLightProbe', 'ActorLightingSettingData',
    'ActorShadowSettingData', 'ActorRendererCommand', 'ActorColorCommand', 'ActorLightingCommand',
    'DownscaleTransparentPass', 'PlanarReflection', 'PlanarReflectionDrawSystem',
    'PlanarReflectionCullingSystem', 'PlanarReflectionUtility', 'PlanarReflectionVolumeComponent',
    'CampusActorController', 'CampusActorControllerUtility', 'CampusVirtualActorController',
    'CampusActorShader', 'OverrideActorMaterialPropertyData', 'CampusActorEyeHighlight',
    'CampusActorFaceCorrection', 'VLActorController', 'VLActorModelParts', 'VLActorFaceModel',
    'VLActorFaceBindVertex', 'VLActorExpressionJob', 'VLActorEyeHighlight',
    'VLActorFaceTargetCorrection', 'VLActorExpressionUtility', 'VLActorExpression',
    'VLActorBodyAdditiveAnimation', 'VLActorFullBodyIK', 'VLActorTalkJob',
    'VLBloom', 'VLDecalPass', 'VLCapturePass', 'VLMaterialLibrary', 'VLRenderQueue',
    'VLVirtualEffect', 'VLMotionBlur', 'VLSkyPass', 'CampusLightMixerBehaviour',
    'CampusActorMaterialEffectPlayable', 'ActorColorMixerPlayable', 'ActorLightingMixerPlayable',
    'ActorRendererMixerPlayable', 'CampusLightAnchorGroup',
    'AABBJobData', 'VLMeshUtility', 'VLSkinningModel', 'MaterialInfo',
    'ShaderVariablesActorLighting', 'VLActorFaceModelEyeBlinkDataRuntime',
    'VLActorFaceModelBlendShapeLimitDataRuntime', 'VLActorFaceClip', 'VLActorFaceBehaviour',
}


def metadata(buf):
    h = struct.unpack_from('<64I', buf)
    if h[:2] != (0xfab11baf,31) or h[41]%88 or h[13]%36:
        raise ValueError('Expected IL2CPP metadata v31 with 88 byte types and 36 byte methods')
    def string(i):
        start = h[6]+i
        return buf[start:buf.find(b'\0',start)].decode('utf8')
    wanted = {'ActorSwingDynamicBone','ActorSwingJobDynamicBone','ActorSwingJobDynamicBoneCash',
              'ActorAnimationSwingJobSkeleton','ActorSwingUtility','ActorSwingJobChainBone',
              'ActorAnimationManagePropertyData'} | RENDER_TYPES
    values={i:p for i,t,p in struct.iter_unpack('<iii',buf[h[16]:h[16]+h[17]]) if p>=0}
    result={}
    for i in range(h[41]//88):
        d=struct.unpack_from('<16I8HII',buf,h[40]+i*88)
        n=string(d[0])
        if n not in wanted:
            continue
        fields=[]
        constants={}
        for j in range(d[8],d[8]+d[18]):
            field=string(struct.unpack_from('<I',buf,h[24]+12*j)[0])
            fields.append(field)
            if field in ('FixedDt','DampFactor') and j in values:
                constants[field]=struct.unpack_from('<f',buf,h[18]+values[j])[0]
        methods=[string(struct.unpack_from('<I',buf,h[12]+36*j)[0]) for j in range(d[9],d[9]+d[16])]
        result[n]=dict(index=i,fields=fields,methods=methods,constants=constants)
    return result


def segments(buf):
    if struct.unpack_from('<II',buf)!=(0xfeedfacf,0x100000c):
        raise ValueError('Expected thin ARM64 Mach-O')
    start=32
    for _ in range(struct.unpack_from('<I',buf,16)[0]):
        cmd,size=struct.unpack_from('<II',buf,start)
        if cmd==25:
            addr,_,pos,length=struct.unpack_from('<4Q',buf,start+24)
            yield addr,pos,length
        start+=size


def inspect(root,dmm):
    import capstone
    binary=mapping(root/'input'/'UnityFramework')
    layout=list(segments(binary))
    def offset(addr):
        for base,start,size in layout:
            if base<=addr<base+size:
                return start+addr-base
        raise ValueError(f'Address outside file-backed segments {addr:x}')
    def pointer(addr):
        # The supplied arm64 image stores chained rebases with a low image offset.
        return struct.unpack_from('<Q',binary,offset(addr))[0]&0xffffffff

    types=metadata(mapping(root/'decrypted'/'global-metadata.dec.dat'))
    info=mapping(root/'inspector'/'metadata.json')
    pos=info.find(b'"typeMetadata":')
    registration=re.search(rb'"virtualAddress":\s*"(0x[\da-fA-F]+)",\s*"name":\s*"g_MetadataRegistration"',info[pos:pos+8192])
    if not registration:
        raise ValueError('No Inspector metadata registration')
    field_table=pointer(int(registration[1],16)+11*8)
    for k,t in types.items():
        address=pointer(field_table+8*t['index'])
        if address:
            t['boxedOffsets']=dict(zip(t['fields'],struct.unpack_from('<%di'%len(t['fields']),binary,offset(address))))
    result={'types':types,'methods':{}}
    if dmm:
        windows=metadata(mapping(dmm))
        result['metadataComparison']={}
        for k,t in types.items():
            if k not in windows:
                result['metadataComparison'][k]={'missing':True}
                continue
            other=windows[k]
            result['metadataComparison'][k]=dict(
                sameFieldOrder=t['fields']==other['fields'],sameMethods=t['methods']==other['methods'],
                windowsOnly=sorted(set(other['fields']+other['methods'])-set(t['fields']+t['methods'])),
                iosOnly=sorted(set(t['fields']+t['methods'])-set(other['fields']+other['methods'])),
                constants=other['constants'])
    index=mapping(root/'inspector'/'il2cpp.json')
    symbols={}
    for m in re.finditer(rb'\{"virtualAddress":"(0x[0-9A-Fa-f]+)","name":"[^"]*","signature":"([^"]+)"',index):
        symbols[int(m[1],16)]=m[2].decode().split('(')[0].split()[-1]
    md=capstone.Cs(capstone.CS_ARCH_ARM64,capstone.CS_MODE_LITTLE_ENDIAN)
    def dis(addr,count):
        pos=offset(addr)
        return md.disasm_lite(binary[pos:pos+count],addr)
    def resolve(addr):
        for _ in range(4):
            if addr in symbols:
                return symbols[addr]
            first=next(dis(addr,4),None)
            if not first or first[2]!='b':
                break
            addr=int(first[3].lstrip('#'),0)
        return hex(addr)
    strings_start=info.find(b'"stringLiterals":')
    strings_end=info.find(b'"typeInfoPointers":',strings_start)
    def literal(addr):
        ptr=('"0x%08X"'%addr).encode()
        pos=info.find(ptr,strings_start,strings_end)
        if pos>=0:
            x=re.search(rb'"string":\s*"([^"]+)"',info[pos:pos+350])
            if x:
                return x[1].decode()
    names=sorted(symbols)
    for addr,end in zip(names,names[1:]):
        name=symbols[addr]
        if name.split('_',1)[0] not in RENDER_TYPES and not re.match(
                r'ActorAnimationSwingJobSkeleton_(ProcessDynamicBones|ProcessDynamicBoneLayer|CalcDynamicSwing|CalcStiffnessPendulum|ProcessChainBone)|ActorSwingUtility_(GetRootCorrectionCancelPosition|UpdateSpringPosition)|ActorSwingJobDynamicBoneCash_IsAlreadyStable',name):
            continue
        calls=[]
        tags=[]
        registers={}
        accesses=[]
        offsets=types['ActorSwingJobDynamicBone']['boxedOffsets']
        value_fields={v-16:k for k,v in offsets.items()}
        for pc,_,op,args in dis(addr,min(end-addr,0x4000)):
            parts=args.split(', ')
            if op=='adrp':
                registers[parts[0]]=int(parts[1][1:],0)
            elif op=='add' and len(parts)==3 and parts[1] in registers and parts[2].startswith('#'):
                registers[parts[0]]=registers[parts[1]]+int(parts[2][1:],0)
            elif op=='ldr' and parts[0]=='x1' and len(parts)==2:
                registers['literal']=registers.get(parts[1].strip('[]'))
            if name.endswith('_ProcessDynamicBones') and op in ('ldr','ldrsw','str'):
                use=re.search(r'\[(x19|x28), #(0x[0-9a-f]+)\]',args)
                if use and int(use[2],16) in value_fields:
                    accesses.append([hex(pc),op,use[1],value_fields[int(use[2],16)]])
            if op not in ('bl','b') or not args.startswith('#0x'):
                continue
            target=int(args[1:],16)
            if addr<=target<end:
                continue
            callee=resolve(target)
            if callee.startswith('ShaderTagId__ctor') and registers.get('literal'):
                tag=literal(registers['literal'])
                if tag:
                    tags.append(tag)
            if not callee.startswith('0x'):
                calls.append([hex(pc),callee])
        result['methods'][name]=dict(address=hex(addr),calls=calls,tagLiterals=tags,
                                     dynamicBoneAccesses=accesses)
    return result


def shader_layout(path):
    import UnityPy
    env=UnityPy.load(str(path))
    for obj in env.objects:
        if obj.type.name!='Shader':
            continue
        form=obj.read_typetree()['m_ParsedForm']
        if form['m_Name']=='Gmi/Transparent':
            return dict(properties={p['m_Name']:p.get('m_DefValue[0]') for p in form['m_PropInfo']['m_Props']},
                        passes={p['m_State']['m_Name']:dict(p['m_State']['m_Tags']['tags'])
                                for sub in form['m_SubShaders'] for p in sub['m_Passes']})


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('workspace',type=Path)
    p.add_argument('--dmm-metadata',type=Path)
    p.add_argument('--shader',type=Path)
    options=p.parse_args()
    report=inspect(options.workspace,options.dmm_metadata)
    if options.shader:
        report['shader']=shader_layout(options.shader)
    print(json.dumps(report,ensure_ascii=False,indent=2))
