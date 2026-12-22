# 从原生摇物和角色渲染到 R3.4

## 证据范围

分析对象为本地 iOS 3.7.1 build 96 的 UnityFramework、Inspector 方法索引和 v31 元数据。下列地址是该镜像中的虚拟地址。DMM 侧核对了本机 v31 元数据、实际安装的 gmi_shaders.bundle、此前逐帧记录和打包产物。未证明两端机器码完全相同。没有把 iOS 地址写入 Windows Runtime。

可用 tools\inspect_actor_pipeline.py 复查方法位置、调用目标、字段顺序、已识别的字段访问和通道名称。需要 Python、Capstone 和读取着色器时使用的 UnityPy。脚本仅解析已有文件。寄存器和重定位形式按本次镜像识别，升级后要重新检查。以下命令在 Modding 仓库内执行。

```powershell
$scriptFile = Join-Path $PWD 'tools\inspect_actor_pipeline.py'
$game = 'D:\Games\gakumas'
[string[]]$inspectArgs = @('-B','-X','utf8',$scriptFile,
    'D:\GIT\gkms-localify-ios\workspace\3.7.1',
    '--dmm-metadata',(Join-Path $game 'gakumas_Data\il2cpp_data\Metadata\global-metadata.dat'),
    '--shader',(Join-Path $game 'gakumas-mod\gmi_shaders.bundle'))
& (Get-Command python).Source @inspectArgs
if ($LASTEXITCODE -ne 0) { throw $LASTEXITCODE }
```

## 摇物

| 位置 | 本次能确认的行为 |
| --- | --- |
| ActorAnimationSwingJobSkeleton.ProcessDynamicBones 0x12E3F0C | 0x12E4720 从 x19 + 0x88 取 childIndex，按 0x3BC 步长定位子节点 x28。值类型字段相对装箱偏移减 16。 |
| 0x12E4818 至 0x12E4838 | 读子节点 +0x14C damping、+0x150 stiffness、+0x154 spring。0x12E4828 调 AnimationRuntimeUtils.Square，跳板目标 0xAAA07F8 为浮点自乘。|
| 0x12E4AF4 至 0x12E4B44 | 位置差项含 (childDefaultPosition − childPosition) × (1 − damping)²。还叠加 CalcStiffnessPendulum 的结果，时间步有 dt × 40 和 0.6668 的限制。这里仅描述局部计算。 |
| 0x12E48D8、0x12E49BC、0x12E4B70、0x12E4C20 | Y 方向含 −0.01 × mass，另有风力计算。普通迭代含 current.childSpeed × child.spring，预热有把 spring 置零的分支。 |
| 0x12E4314 和 GetRootCorrectionCancelPosition 0x12F66A8 | 当前节点的 rootWeight 参与根运动补偿，髋部水平和竖直位移分别乘以 1 减去管理权重与对应分轴权重的乘积。不能由 rootWeight 单独判断关节是否到角度上限。 |
| ProcessDynamicBoneLayer 0x12E624C | 链碰撞 0x12E71CC、列平滑 0x12E76A8 和再次碰撞，另有 Swing 与 Slide 分支。只复制单骨的阻尼无法还原裙摆列之间的约束。 |
| IsAlreadyStable 0x12E9284 | 5 个位置缓存和平方和阈值 1e-6。预热分支使用该判定，不能据此断定普通帧有休眠机制。 |

DMM 与 iOS 的 ActorSwingJobDynamicBone 46 个字段及 ActorSwingDynamicBone 21 个字段顺序一致。DMM 多出部分方法和常量，FixedDt 约 0.01667、DampFactor 为 40。字段顺序一致不能保证各平台的结构偏移、调用时机或每个分支都相同。

### 插件采用的规则

保留游戏求解及碰撞。导出阶段把每一段的反馈写到它的子节点，包括末端。限位留在当前节点。挂点区域不匹配时沿用原版参考链的响应参数。相同区域、有效同帧数据且短时角速度相关系数至少 0.65 时，才按振幅差对位置差系数做最多 12% 的单次修正。0.65、12% 和半径适配都是插件策略。不会用单一振幅同时推断弹性、刚度和根运动权重。相邻裙列只共享同源且长度相近的相对修正。原版列原位复制时跳过拟合。

## 渲染

* CampusActorParameterPass.Execute 0x3DD18B4 更新角色、特效和轮廓。UpdateOutlineCommand 0x3DD1758 使用相机和曲线参数。CampusActorRenderPass.Execute 0x3DF233C 包含剔除、角色灯光与关键字设置。只匹配贴图不能保证脸部、轮廓和光照一致。
* VLActorTransparentPass 构造函数 0xAB8AA78 在 0xAB8AD94 取 opaque 队列范围。Execute 0xAB8AE64 依次提交 Z 预通道、透明颜色组及透明轮廓。对应 VLActorTransparentZPrePass、VLActorTransparent / VLActorCoverZPrePassTransparent / VLActorCoverTransparent、VLTransparentOutline。
* VLActorGBuffer 构造函数 0xAB8B438 注册 UniversalGBufferActor、UniversalGBufferActorHair、UniversalGBufferOutline、VLActor。ExecuteTransparent 0xAB8BB70 使用透明队列和 VLActor。不能把该标签与自定义着色器的 UniversalForwardOnly 混用。
* 本机 Gmi/Transparent 实际有 7 个通道。默认打开 _ZPrePassEnable、_ActorTransparentEnable，关闭 _ForwardEnable 和 _DepthClaimEnable。没有 _ProxyEnable。检查器按材质队列和开关列出候选路径。具体相机是否实际提交只可在实机确认。
* Runtime 只在成功绑定声明 _GmiBakedAfterDof 的材质后启用场景烘焙扫描，镜面和主画面共享。为兼容预制体销毁后仍存活的场景实例，首次启用后保持至会话结束。两个旧调试开关仍可独立使用。普通半透明无需为调试额外持有渲染器句柄。

## R3.4 离线对照

| 对象 | R3.3 → R3.4 |
| --- | --- |
| 美铃 ICU 左背带 GmsKeepIcu10 第一段 | 子节点位置差系数 0.3768 → 0.2500，第二段 0.4290 → 0.2025。两侧根 Z 限位均维持 ±25°。原链在肩、外模在髋，恢复参考响应参数，保留外模挂点。 |
| 千咲 GmsKeepChi1 第 009 列 | 第一段 0.2545 → 0.2551，第二段 0.2019 → 0.2672，末段 0.2606 → 0.2500。保留原生的逐段弹性。 |
| 美铃半透明 | 2、3 槽维持 3000 队列前向颜色，4 槽 2500 队列显式只启用透明 Z 预通道。移除无效属性，避免代理槽默认参与颜色。 |

以上数值是包内参数计算值。包中的几何、权重和贴图文件与 R3.3 逐字节一致。没有 R3.4 实机轨迹，不能据此推断摆幅、回弹时间或根部顶限占比。对照时可先只换样衣，再换 Runtime，分别比较同动作下的根部贴限时长、各段角速度、停步后衰减、裙腿穿插、镜面和景深遮挡。对肩挂与髋挂链还需分开看宿主运动。
