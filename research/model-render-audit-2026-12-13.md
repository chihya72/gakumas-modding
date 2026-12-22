# 角色模型渲染审计 · 2026-12-13

本轮检查的是本机可见的角色渲染链路。结论分为资源事实、程序路径、历史运行记录和待实测项。没有启动或操作游戏，没有改动现网 DLL、包、Blender 配置或图形开关。

## 覆盖范围和边界

- iOS 3.7.1 的 UnityFramework 和 Inspector 索引，与 DMM 本机元数据交叉检查。扩展工具共读取 86 个类型，输出 844 个方法条目，含上一轮物理相关类型。方法索引用来定位关键代码，不能代表每条分支都经过动态验证。9 个类型的字段列表不同，涉及渲染队列、GBuffer、延迟渲染、特效、反射、后处理和摇物。iOS 虚拟地址只用于本镜像。
- DMM 的 ShaderCache 有 115 份 VS、330 份 PS、8 份 CS 原始文本。用输入签名、采样和指令筛选，再结合配置档中保留的 draw 映射核实关键样本。未把全部缓存都归到角色。身体两个 profile 已标为 reconstructed，缺少完整历史帧。发型 profile 保留了配对。未把静态着色器存在当成当前相机实际提交。
- 原版库共读入 576 份身体、397 份头发、397 份发饰的顶点颜色。对游戏目录 17 份 R3 包的 21 个网格单独读取了原版参考网格、实际打包后的顶点流和 102 张贴图。17 份里有 14 份启用。另读了已禁用的 hmsz-native-skirt-ribbon 和 3 份 R3.4 离线包，均未计入下表。
- mod-plugin.log 存有 8 段启动记录。日志只能证明程序曾走到记录点。没有本轮同帧原版与 MOD 的颜色、深度、法线、运动矢量、中间渲染目标或 GPU 计时。R3.4 仍是离线候选。

## 成品实测

每行先列包内保存的顶点记录数与所有已存通道完全相同的记录合并后的理论数量，再列原版顶点数。后三组均为 MOD / 原版的不同编码取值数量。宽度取 B 低位，LUT 取 G 低位，边缘光取 A 高位。贴图大小是包内 m_CompleteImageSize 求和，不含驱动、运行时副本和中间缓冲。

| 包 | 网格 | 记录 / 唯一 | 原版 | 宽度 | LUT | 边缘光 | 贴图 MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| atbm-chisaki-swimsuit | Body | 170292 / 41808 | 18972 | 1 / 16 | 1 / 8 | 2 / 6 | 240 |
| chs-sucu-0820 | Body | 45444 / 11875 | 19440 | 1 / 15 | 1 / 6 | 1 / 10 | 54 |
| chs-sucu-0821 | Body | 45444 / 11875 | 19440 | 1 / 15 | 16 / 6 | 15 / 10 | 54 |
| fktn-daikokushu-rabbit | Body | 57930 / 13053 | 12886 | 1 / 16 | 3 / 4 | 2 / 2 | 48 |
| fktn-miku | Body | 43524 / 10022 | 16781 | 1 / 16 | 1 / 5 | 1 / 10 | 108 |
| hmsz-icu | Body | 89748 / 30021 | 19440 | 1 / 15 | 1 / 6 | 2 / 10 | 240 |
| hmsz-icu-transparent | Body | 90987 / 30033 | 19440 | 1 / 15 | 1 / 6 | 2 / 10 | 240 |
| hmsz-wedding-veil | HairProp | 13431 / 3815 | 3971 | 1 / 7 | 1 / 2 | 2 / 2 | 63 |
| hmsz-wedding-veil | Hair | 47196 / 11567 | 11561 | 16 / 16 | 1 / 1 | 10 / 10 | 同包 |
| hski-akikuri | Body | 123591 / 43853 | 16846 | 1 / 14 | 1 / 6 | 2 / 9 | 96 |
| hski-miku-hair | Hair | 5817 / 1589 | 16345 | 16 / 16 | 1 / 1 | 5 / 10 | 15 |
| hski-miku-hair | HairProp | 4092 / 1262 | 954 | 1 / 2 | 1 / 1 | 1 / 1 | 同包 |
| hski-miku-nyan | Body | 22851 / 7461 | 16608 | 1 / 16 | 1 / 5 | 2 / 10 | 24 |
| hume-wedding-veil | Hair | 67680 / 16786 | 16781 | 16 / 16 | 1 / 1 | 10 / 10 | 60 |
| hume-wedding-veil | HairProp | 13431 / 3815 | 1085 | 1 / 1 | 1 / 1 | 2 / 1 | 同包 |
| jsna-oblivious | Body | 402300 / 94410 | 17452 | 1 / 16 | 2 / 6 | 2 / 10 | 768 |
| kcna-mika | Body | 286218 / 54936 | 18508 | 1 / 16 | 2 / 6 | 2 / 9 | 240 |
| ttmr-hair-madoka-swimsuit | HairProp | 7806 / 2462 | 3634 | 1 / 1 | 1 / 5 | 2 / 1 | 15 |
| ttmr-hair-madoka-swimsuit | Hair | 26496 / 8492 | 17511 | 16 / 16 | 1 / 1 | 3 / 9 | 同包 |
| ttmr-madoka-swimsuit | Body | 63258 / 16080 | 16395 | 1 / 16 | 1 / 4 | 2 / 9 | 192 |
| ttmr-mltd-stage | Body | 58665 / 15222 | 16778 | 1 / 16 | 1 / 5 | 2 / 10 | 288 |

### 几何、蒙皮、性能与剔除

1. operators.py 按三角面角点追加记录，core._bundle_geojson 和 patch_unity_bundle._pack_vertex_data 直接保留。21 个网格合计 1,686,201 条记录，按每个网格内所有已存通道逐字节分组有 430,437 条唯一记录。理论重复比例 74.5%。实作仍需保留子网格边界、缝线、法线、颜色、骨权重、额外索引语义和可能的变形目标。不能按位置直接合点。计数不能换算为帧率。
2. 星南 Oblivious 单包 402,300 条记录，唯一 94,410 条，原版 17,452 条。3 张 8192² RGBA32 合计 768 MiB，过滤为双线性，只有一级。这是可复核的负担，历史卡顿尚缺 CPU/GPU 分项计时。全部 R3 贴图合计 2,745 MiB，包间可能重复，不能当作同时驻留显存。
3. 21 个网格未发现非有限数、正权重指向越界骨、权重和误差超过 0.001；均无形态键，配对参考网格也没有形态键。hume-wedding-veil 的 Hair 有 4 条零法线，ttmr-madoka-swimsuit 的 Body 有 1 条零法线和 1 条零切向。这些位置应先核对退化三角形、背面复制和接缝，再决定修复。权重合法不能证明肩关节变形正确。
4. VLActorSkinningModel.Setup 0xB29F0DC 读取四项权重、骨索引、绑定矩阵、rootBone、localBounds、共享材质和渲染层。VLMeshUtility.PackWeightAndIndex 0xB2695EC 将权重乘 65535 后转整数并写入高 16 位。该路径不能证明 DMM 的每个角色都启用同一蒙皮系统。
5. VLActorController.ScheduleRenderingJobs 0xB299690、RunAABBJob 0xB299790、ApplyAABB 0xB299A3C 走角色包围盒与子级包围盒。包写了静态 mesh AABB。Runtime RefreshSkinnedMeshRendererState 的 38 条记录全部是 resetBounds=0、resetLocalBounds=0。DMM Renderer 有 get/set_localBounds，但两个目标类型上都没有那两个 Reset 方法。切换 enabled 不足以证明动态范围覆盖长袖、长裙、头纱以及根骨位移。应测极端动作和镜头边缘的可见性。
6. 模型导入和 Blender 采集支持 UV1，AB 几何 JSON 和模板只写 UV0。原版主 VS 把 UV1 传到 o0.zw。39 个同类输入签名的 PS 候选中 3 个读取 zw 作左右半幅采样。21 个配对参考的 UV1 都全零，本批没有证据表明缺 UV1 导致故障。保留外模非零 UV1 时要按目标材质语义选择通道。

### 材质、光照和角色控制

| 环节 | 证据、差异和风险 |
|---|---|
| 身体、皮肤和服装 | 全部 17 个 R3 包 replaceMaterials=false。Runtime 使用宿主材质，按槽应用副本、颜色、浮点、贴图，最后扩展透明材质。38 条槽位日志均 unpainted=0。只能排除这些记录中的缺槽，不能保证皮肤、布料、镂空和金属分区正确。 |
| 材质随场景变化 | CampusActorController.InitializeRenderer 0x3DDC74C 写渲染层、反射探针和锚点。OnUpdateMaterial 0x3DE058C、OverrideActorMaterialProperty 0x3DE0C40 会再写参数和贴图。MaterialInfo.SetTexture 0xB29ECA0 可写属性块或共享材质。Runtime 同时处理热切换和材质数组重写，需区分预制体、活体与跨场景重建，检查换装、摄影、演出后是否仍保留正确宿主值。 |
| 模型贴图 | t0 基础色、t1 控制、t4 暗面是当前打包约定。102 张均为 RGBA32、mipCount=1，命名匹配的 t0/t4 为 sRGB、t1 为线性。单级纹理缺少远距离预滤波。t1 的阈值、光滑度、金属度、遮蔽等由预设和可选几何图生成。t4.A 在原生分支中参与暗面公式选择。两个槽的颜色源、UV、控制图和 alpha 不能互相代用。 |
| 原生光照 | CampusActorRenderPass.SetupActorLighting 0x3DF2AB0 读可见灯、附加灯数据、位置、颜色、衰减和方向。VLActorParameterPass.ProcessCommand 0xAB9846C 写 MatCap、暗面、角色和眼睛反射、雾与全局光参数。原生主 PS 样本可见 t3 深度比较、多次阴影采样、坡度纹理、立方体采样。插件预览 studio.py 使用节点近似，不能据此承诺舞台一致。 |
| 发型及发饰 | 原版 397 份头发中 397 份使用多档宽度、397 份多档边缘光，只有 13 份有多档 LUT。397 份发饰中 359 份多档宽度，328 份有零宽顶点。MOD 的 4 个发饰网格只有一种宽度。两个宿主发饰整网格宽度为零。最近点搬运头发数据可能跨发束，发饰预设会抹掉局部差异。 |
| 发丝高光 | 306c290b065e95cc 和 f872756c910a6eb7 都可条件采样 t6，t7 的纵坐标取 v2.w，对应 G 低位。当前四个发型清单只替换三图。两个婚纱包 hair_slot0_t1 的 A 范围为 0–255，另外两个发型为全零。需结合原发型 UV 是否沿用再决定 HHL 遮罩。不能认定所有 A 非零都是错误。 |
| 脸、眼、表情 | VLActorFaceModel.SetupBindVertices 0xB2A2FFC、ApplySkinning 0xB2A3914 和 CampusActorController.UpdateHighLightMaterial 0x3DE0A4C 涉及绑定点、任务同步和眼部高光偏移。成品只有身体、头发和发饰替换，无替换脸样本。无法据身体测试声称眼神、口型、眨眼、脸部阴影或接缝已复刻。 |
| 抓帧归类 | core._role_for_group 用 draw 顺序推测通道。hmsz-hair-0023-hair 的发饰 draw 246 使用外扩 VS e0ceaa85 和 PS 58352a72，却标成 main。245 使用 fe50b7a8 和 306c290b 却被标为 shadow_or_depth。需要结合输入语义、纹理采样和多目标输出判别，避免从描边通道推导主材质。 |

## 描边、阴影、透明和后处理

### 哪部分真的用了原生描边

不透明宿主走原版材质和着色器。外模给着色器的输入由插件重建。DMM e0ceaa854f457e74-vs 的输入 v2 是 TANGENT，v5 是 COLOR。对这一变体可把关键步骤写为

```text
color = (R高, R低, G高) / 15
width = B低 / 15
scale = 0.01 * lerp(C.x, C.y, min(distance * C.z * C.w, 1))
position' = position + tangent.xyz * scale * width
clipZ' = clipZ - B高 * 0.0000666666747
```

C 对应该变体 cb0[144]。VLOutline.UpdateOutlineParameter 0xB262808 读取视场角、曲线并设置全局向量。配对 PS 58352a72263d897c 不采样基础色贴图，颜色还乘材质和全局系数，同时输出运动向量、编码深度和标识。另一个 VS 49d37c76b70addad 还有颜色乘数。屏幕后处理的 Jump Flood 外轮廓另走一条分支。

- 自定义网格未携带 GMI_TANGENT 时，operators.py 在位置和材质相同的角点间平均法线作为挤出方向。已保留原版属性的路径可以搬运原始值。外模硬边、接缝、同位置内外层及不同权重需要分开处理。
- core.outline_nibbles_from_base 是基于旧样本的幂函数与暗部保底。BASECOLOR 使用一个基础色贴图采样器，传入的 color_per_slot 未在合成函数中按槽选图。多套 UV 重叠的材质可能采到错误颜色。源属性、画笔覆盖及发型有独立路径。
- 原版 576 份身体全部含零宽顶点且宽度多于一档，宽度、LUT、边缘光档数中位数分别为 16、6、9。13 份 R3 身体全部 B低=15，其中 9 份只有一种 LUT 行，12 份最多两档边缘光。B高还影响深度偏移，不能把整字节当作宽度重写。
- 千咲原版零宽 27.85%，满宽 36.61%。美铃原版零宽 23.05%，满宽 41.41%。R3.4 三个候选依然是零宽 0%、满宽 100%。这些比例按存储记录统计，受角点拆分影响。不能照抄比例来决定哪条缝该有线，也不能把它解释为屏幕上每条线都同样粗。

### 逐通道核对

| 环节 | 证据和当前限制 |
|---|---|
| 深度和阴影 | VLPreDepthIDPass 使用 DepthID。ActorShadowPass.DrawShadow 0xB27D630 和 Execute 0xB27DB48 用 ShadowCaster、光源矩阵和接收参数。配置档存在独立深度绘制，主表面还会采样阴影。Gmi/Transparent 的 7 个通道里没有 ShadowCaster 或 DepthID，不能假设透明外层独立贡献了相同阴影。 |
| 基础和头发 | VLDeferredPass.RenderActor 0xAB8EC9C 调用 ExecuteBase、ExecuteHair。DMM 日志有 _baseFilteringSettings 队列 0–2500、renderingLayerMask 0xB000 和 _transparentFilteringSettings 2501–5000、0xF000。渲染层、标签、队列和关键词一起决定是否入选。仅有队列不能证明提交。 |
| 镂空与透明 | 缓存 0493c965f3d8dc96 有 discard 分支。透明混合、镂空裁切和 prepass 必须分别核对。ICU 的 2、3 槽走 3000 队列、UniversalForwardOnly 候选，源码 ShadeToon 使用主光、阈值、暗面与 AO 近似，未采样原生完整的阴影、附加灯、反射和 COLOR。没有 VLTransparentOutline 通道。 |
| 深度代理 | R3.4 第 4 槽仅启用 VLActorTransparentZPrePass 候选。Runtime 的 VLTransparentPassSwitchOn 依赖 vl-transparent-pass.on，当前文件不存在。历史 8 段启动都有探针安装，0 段记录 Execute FIRED。先前所谓深度代理修正只确认了配置，未确认实际写入。不要为验证直接开启实验性渲染注入。 |
| 景深后补绘 | 头纱 _GmiBakedAfterDof 单独关掉普通通道，借助 BakeMesh 绘制，读取 m_MotionVectors 的编码深度并测试遮挡。GmiActorCloth 读角色灯、原生 ramp 和暗面，但 ramp 行固定为 0。和普通半透明 ShadeToon 是不同公式。此时已经错过此前的景深与运动信息写入。 |
| 镜面和反射 | PlanarReflectionUtility.RenderPlanarReflection 0xAB97028 有反转剔除、反射矩阵及独立剔除。烘焙透明另走 GmiBakedReflection，使用镜面深度，主画面用编码深度。历史存在 8 条烘焙主画面、14 条镜面正绘制数采样。不能据此保证普通 ICU、所有镜面、探针反射或屏幕空间反射一致。 |
| 运动信息 | VLMotionVectorRenderPass 有 MotionVectors 与 OutlineMotionVectors 标签。原版两个 VS 样本有当前帧和上一帧位置分支，PS 写多目标。Gmi/Transparent 未声明这两个专用标签。直接混色与手工深度比较都不等于原生运动写入。 |
| 后处理和运镜 | VLPostProcessPass.Render 0xABA5FBC 可进入景深、运动模糊、纹理模糊、Jump Flood、虚拟特效、加色、噪声、色差、扩散、最终缩放等分支。主画面补绘在 SetupVLBloom 前，无法追补更早发生的效果。演出、摄影、换装和镜像可能用不同相机设置。 |
| 特效与替换生命周期 | VLVirtualEffectGBuffer 注册 UniversalGBufferVirtualEffect、VirtualHair、VirtualOutline 和 PreDepth 对应标签。整对象替换另有原材质继承逻辑。本批均未验证全对象替换、虚拟角色、特殊演出、远景 LOD、动态换色及热重载后每个属性块的最终值。 |

## 建议开发顺序

1. 先纠正抓帧分类和实际通道诊断。对未观察到执行的深度代理报告未验证。记录宿主材质最终绑定的纹理、层、关键词、顶点字段及当前相机。保留当前可见的透明路径，禁止用通道存在推断已绘制。
2. 从参考部位转移整组着色字段，匹配材料区域、法线、骨权重和缝线。将宽度、偏移、描边色、LUT 和边缘光分开迁移，保留作者局部覆盖。不同拓扑低置信区域用按槽基础色和材质预设兜底。发型先保护发束与 HHL 的对应关系。
3. 以星南做索引复用、纹理压缩与 mip 对照。先保留分辨率和所有通道，仅合并等价记录，并回读逐三角形所有属性，再单独比较纹理策略。需要对照游戏线程、GPU、显存峰值、加载时间和运动时锯齿。不能用缩小贴图掩盖软件蒙皮开销。
4. 明确包围盒在绑定空间及动画空间的来源，核对角色 AABB 是否覆盖外模。单测远景、相机边缘、下蹲、转身和长飘带。再验证透明受光、深度、镜面、景深、轮廓和阴影。需要同动作同镜头中间缓冲才能对画面还原度下结论。

## 复查入口

在 gakumas-modding 子仓库内运行。工具打印 JSON 行，只读取已有包和本地参考。需 Python、numpy 和 UnityPy。原生方法索引另见 actor-pipeline-3.7.1.md 的命令。

```powershell
$workspace = Join-Path (Split-Path -LiteralPath $PWD.Path) 'mod-workspace'
$game = 'D:\Games\gakumas'
$runtime = Join-Path $game 'gakumas-mod'
[string[]]$auditArgs = @('-B','-X','utf8',(Join-Path $PWD 'tools\audit_model_render.py'),
    (Join-Path $runtime 'mods'),(Join-Path $workspace 'libraries'),
    '--candidates',(Join-Path $workspace 'mods\rebuild-r3\motion-r34'),
    '--scan-library','--shader-cache',(Join-Path $game 'ShaderCache'),'--runtime',$runtime)
& (Get-Command python).Source @auditArgs
if ($LASTEXITCODE -ne 0) { throw $LASTEXITCODE }
```
