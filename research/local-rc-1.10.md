# 1.10.0 本地候选版

此版本只用于 Windows x64 本地验证。没有创建发布标签。运行时协议保持 1，身体预测只发生在 Blender 导出时。

## 打包输入

在 Blender 插件目录保留以下四个构建产物。它们已随本地安装包提供，普通作者不需要训练。

|产物|来源|
|---|---|
|direction.npz|[方向训练](../tools/fit_direction_mlp.py) 使用 --quad --export，第六轮纯网络|
|width.npz|[宽度训练](../tools/fit_body_width_mlp.py) 使用 --visibility --mixed --export，联合阈值 0.55|
|ink.npz|[配色训练](../tools/fit_body_ink.py) 使用 --export，保留前四张配色表|
|width_visibility.dll|[射线模块](../tools/width_visibility.cpp) 使用 MSVC x64 /O2 /LD /MT /EHsc 编译，研究脚本从 build 目录读取，插件从自身目录读取|

内置打包器的本地包使用已有 vendor 目录并传入 --with-unitypy existing。打包器依赖 UnityPy 1.10.18 和 Pillow。研究阶段的 641 套模型不进入安装包。打包后的两个 Blender 版本使用相同权重。

## 游戏对照

作者工程 hmsz-cstm-0167_body_yuika-1819 的 authoring-r5.blend。仅在内存清除 GMI_COLOR_MASK 中的描边覆盖位，不保存工程。保留原有服装、蒙皮与已绑定物理。关闭本次动作记录，使用内置打包器导出。两版 Blender 的 COLOR 字节和 TANGENT 浮点值相同。

游戏加载 hmsz.yuika1819，目标 mdl_chr_hmsz-cstm-0167_body，buildId 为 db39c7177aa348f6。总计 28,049 点，8,259 点为零宽度，3 个子网格，其中 1 个自建半透明段。核包后从 UnityFS 读回并验证颜色和方向。旧包与新包使用同一模组标识，仅看模组名不能确认更新。

进游戏后检查待机、抬手、转身时的肩部、胸前交叉、袖口与裙摆。检查半透明纱层能否透出背景，细节是否有误描粗线或漏线。宽袖和身体之间的穿模仍需与描边分开评价。此版本没有新加宽袖碰撞或修模逻辑。

## 兼容性范围

原版身体通过对象类型、原始计数和属性完整性判断可保留的数据，未检测同计数下的顶点重新排序。旧工程显式 SOURCE 模式要求存在原始 COLOR。身体以外的发型、发饰继续使用原有专用路径。0059 旧样本中缺失矫正骨权重的情况仍会报告错误，回归用临时表单将已有左右 Arm3_rot_1 映射到对应的 Arm_Roll_H，不改源工程。
