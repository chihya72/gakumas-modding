# 学偶原生描边的输入和复核结果

## 已确认的渲染行为

沿用[12 月 13 日的 DMM 抓帧分析](model-render-audit-2026-12-13.md)。这里讨论的是不透明角色外扩描边的 VS e0ceaa854f457e74 和 PS 58352a72263d897c。屏幕后处理、其他变体和自建透明段需独立验证。

| 输入 | 用法 |
|---|---|
| COLOR.R 高、R 低、G 高各四位 | 分别编码 RGB，除以 15 后再参与材质和全局调色 |
| COLOR.B 低四位 | 宽度除以 15，零表示该点没有外扩 |
| COLOR.B 高四位 | 控制裁剪空间深度偏移 |
| TANGENT.xyz | 描边外扩方向 |
| 相机和游戏全局参数 | 控制距离、视野相关的缩放 |

该变体沿 TANGENT.xyz 外扩，位移等于方向乘以归一化宽度再乘以距离相关的比例。配对像素着色器不采样 t0。用基础色曲线猜描边、用 UV 切线外扩都缺乏依据。应逐字段读写，保留 G 低位、B 高位和 A 等其他控制位。按字节解码前先对 COLOR × 255 四舍五入。

## iOS 3.7.3 的相机参数

本机 workspace 下 3.7.3 的 input/UnityFramework 与 inspector/il2cpp.json 显示，VLOutline.OnBeginCameraRendering（0xB262C94）从 CommandBufferPool 取缓冲，调用 UpdateOutlineParameter（0xB262B84），由 ScriptableRenderContext 提交后释放。之前记录的 0xB262808 属于 3.7.1。

构造函数 0xB262D5C 从 0xBF172D0 加载 0.15 和 2.0，再写入 10.0。UpdateOutlineParameter 调用 Camera.get_fieldOfView（0xAD6B710），有曲线时还调用 AnimationCurve.Evaluate（0xAD65C70）。最终向 CommandBuffer.SetGlobalVector（0xAE4D51C）传入如下四个分量。

| 分量 | 输入 | 无覆盖、无曲线时 |
|---|---|---|
| X | outlineRangeMinSize | 0.15 |
| Y | outlineRangeMaxSize | 2.0 |
| Z | 1 / outlineRangeDistance | 0.1 |
| W | FOV / outlineFOVScale.Evaluate(FOV)，无曲线时用 FOV / 60 | 视野角 60° 时为 1 |

在 data.unity3d 中找到了 globalgamemanagers.assets 的 VL.VLOutline 脚本（PathID 2944）。按常见 MonoBehaviour 布局扫描未命中对应的场景实例，尚未确认实际镜头使用的覆盖值。不能把上述默认值写死在 Blender 中。相机参数在运行时计算，不应重复烘进模型宽度。上述方法没有生成顶点颜色、宽度分区或切线，仍需与原版网格及目标平台着色器对照。

## COLOR 和 TANGENT 的来源

**iOS 3.7.3 安装包范围。** 本地 extracted-app 的 data.unity3d 枚举到 162 个 Shader、184 个 Material、2 个 Mesh（WaterTile、InfiniteSea），没有 SkinnedMeshRenderer。直接查 Shader 序列化字符串可见 Jump Flood Outline、ActorAO、VL/Actor/FootShadow 等，未定位角色身体主 Shader。Octo 中能按 UnityFS 直接读取的三个包都是 env_3d_warmup 场景。不能把这些资源当成 iOS 服装样本，也不能从未命中推断其他文件没有角色资源。

**iOS 代码。** Inspector 方法地址与 UnityFramework 的 ARM64 直接分支对照如下。

| 方法 | 地址 | 观察 |
|---|---|---|
| VLPrefabActorController.BuildModel | 0xB262DF8 | 组装部件、挂接 Transform、建立 Avatar |
| VLPrefabActorController.InitializeData | 0xB26467C | 建立骨骼字典并调用基类初始化 |
| VLActorModelParts.UpdateSkinnedMeshRenderers | 0xB29C7F4 | 读取根骨和骨表，调用 ProcessSkinningBones，设置 bones 和离屏更新 |
| VLActorModelParts.ProcessSkinningBones | 0xB29DB5C | 按名字取得缺省骨骼信息 |
| VLActorModelParts.InitializeMaterials | 0xB29CD24 | 获取材质或共享材质并管理实例 |
| VLMeshUtility.CopyMesh | 0xB269990 | 读取顶点属性、分配缓冲、复制数据和绑定信息。已定位的调用者含观众和荧光棒，另有未归属调用点 |

上述角色方法未观察到 COLOR 或 TANGENT 写入。对 Mesh 的 set_colors、set_colors32、SetColors、set_tangents、SetTangents、RecalculateTangents 等入口扫描直接分支，已识别的外部调用属于文字、UI、光晕或 Billboard。未排除泛型、间接调用、底层缓冲写入和 GPU 变形。扫描不能证明整个生命周期逐字节不变。

**独立的本地服装 AB 证据。** libraries/all_body/mdl_chr_hmsz-cstm-0167_body 的 Geo_Body（PathID -6959349972837049324）有 19,292 点。序列化 m_VertexData 第 2 通道是 stream 0、offset 24、Float32 × 4 的切线，第 3 通道是 stream 1、offset 0、UNorm8 × 4 的颜色。SkinnedMeshRenderer 引用了同一 Mesh。m_bdy 和 m_bdyco 都引用外部 Shader（FileID 1、PathID -5248921323855943590）。该包未确认为 iOS 来源。这里能证明两个通道在此样本加载之前已存在，尚不能证明 iOS 真机在提交绘制前没有覆盖。下一步需要同一 iOS 角色下载包及对应绘制的蒙皮前输入对照。

## DMM 实际提交的顶点输入

2026-07-14 17:34:49 的 fktn-cstm-0119 身体抓帧可与 libraries/all_body 下同名原始 AB 直接配对。[复核脚本](../tools/compare_fktn_outline.py) 使用原始二进制，不经过 Blender 或 AssetStudio JSON 舍入。描边 Draw 240 使用 e0ceaa854f457e74 / 58352a72263d897c，前 69,108 个索引引用 16,474 个顶点。Draw 227、233、240、250 的完整 IB、VB0、VB1 各自逐字节相同。完整 IB 与 AB 的 70,008 个 16 位索引一致。

* 全缓冲 16,781 点，VB1 与 AB 的第二条流逐字节相同，包括全部 67,124 个 COLOR 字节及两套 UV。TANGENT.w 全部数值相同。
* 描边实际引用点的 TANGENT.xyz 直接与静止模型比较，角差中位数 8.06465°。用 AB 权重、骨索引、静止 NORMAL 和抓帧 NORMAL，以最小二乘求每根骨的共同线性变换。拟合没有使用切线。设计矩阵秩 387 / 411，不能唯一还原所有骨矩阵。
* 将同一变换按相同权重应用于 AB 切线。描边实际引用点角差中位数 0.00000131°，最大 0.00000742°。整个缓冲最大角差 0.00000785°，最大分量误差 1.41 × 10⁻⁷。变化可由常规蒙皮解释，未发现需额外重建切线才能解释的残差。

这里验证的是一次 DMM 绘制的顶点着色器输入，不含着色器内部的外扩、材质调色或后处理。没有证明其他平台、其他变体或所有动作都相同。

## 这次修正的实际问题

美铃 0167 原版身体作为作者网格，保留导入的 COLOR、GMI_TANGENT 和 GMI_TANGENT_W。旧默认 NATIVE 在准备导出时按材质槽覆盖 COLOR，76,194 个三角形角点的完整 RGBA 全都发生变化。这里统计任一分量发生变化的角点，不能解读为每个角点的描边色都发生变化。

现在默认先检查身体组件、导入记录的顶点数和角点数、三个逐点属性的类型。匹配时按作者网格自己的索引读取，并跳过表面迁移。显式禁用描边和作者手绘仍然有效。数量相同不能证明网格未编辑，所以读取网格当前属性，不用目标网格的索引反查原始文件。

在 Blender 4.2.7 和 4.5.3 中执行 [0167 往返测试](../tests/blender_native_roundtrip.py)，导出几何并精确合并相同顶点后按三角形角点展开。COLOR 四通道量化到字节后差异为 0 / 76,194，TANGENT 最大分量绝对误差为 1.49 × 10⁻⁷。测试止于几何数据，未验证打包后的 GPU 输入和最终画面。

## 原版资源统计

[检查程序](../tools/audit_native_outline.py) 接收 libraries 目录。数据来自 12 月 19 日索引。对每个子网格的索引去重，同一顶点若跨子网格则分别计数。重复位置按 float32 三维坐标完全相等分组，不跨子网格。颜色及宽度的档数按整个网格统计。

| 部位 | 网格 | 多色 | 多档宽度 | 全零宽度 | 颜色档数中位数 | 宽度档数中位数 |
|---|---:|---:|---:|---:|---:|---:|
| 身体 | 641 | 641 | 641 | 0 | 8 | 16 |
| 发型 | 465 | 122 | 465 | 0 | 1 | 16 |
| 发饰 | 465 | 420 | 427 | 21 | 3 | 5 |

| 部位 | 同位置重复顶点组 | 同组有不同颜色 | 同组有不同宽度 |
|---|---:|---:|---:|
| 身体 | 2,566,758 | 603,319 | 260,888 |
| 发型 | 2,010,331 | 6,932 | 51,590 |
| 发饰 | 267,043 | 14,680 | 11,406 |

同一位置可能是不同衣层、硬边或材质分区。仅凭坐标无法决定该点的描边信息，尤其不能把同坐标的顶点直接焊接。

## 外扩方向的五种假设

在宽度非零且原版切线非零的顶点上，比较候选单位方向与原版归一化 TANGENT.xyz。表格是偏差超过 5° 的占比，越低越接近原始输入。5° 仅用于比较，不能代表画面是否可见。三角面候选先把面方向统一到存储的法线朝向，再对同坐标顶点的面贡献求和。退化或相消的零向量按不匹配计。

| 候选 | 身体 8,576,760 点 | 发型 6,057,212 点 | 发饰 1,049,443 点 |
|---|---:|---:|---:|
| 直接使用顶点法线 | 46.83% | 58.88% | 48.22% |
| 同位置存储法线等权 | 32.12% | 19.91% | 24.44% |
| 同位置三角面法线等权 | 24.85% | 28.65% | 27.68% |
| 按三角形面积加权 | 43.65% | 53.04% | 44.32% |
| 按三角形内角加权 | 20.66% | 9.74% | 20.16% |

内角加权在这五组中最接近原版，仍不足以推定官方制作方法。上表没有测量外模现用的邻近迁移流程，也不能从中推断实际画质提升。此次没有把内角加权写入导出默认值。

## 对外模制作的结论

1. 有原生数据时保留逐点属性，优先用同一模型的往返对照检查导出器。身体的验证结果不能外推到头发和发饰。
2. 无原生数据时，当前仍由材质预设和邻近参考提供近似输入。颜色分区和零宽区域应由作者指定。研究外扩方向时应区分同一连通面的 UV 缝、硬边、重叠衣层和异权重点，再比较内角加权的残差。
3. 验证画面时固定角色、服装、动作、相机与光照，分别检查 COLOR、外扩方向和深度偏移。单独记录半透明和屏幕后处理，避免把它们的轮廓算进几何描边。
