# Third-party notices

本仓库自有代码以 [GPL-3.0](LICENSE) 发布。工具包根目录附带 `LICENSE` 和本文件。

## 1.10.0 RC4 完整插件

插件在 `gakumas_mi/vendor/` 内置 UnityPy、Pillow 及其依赖。各组件保留上游包内的许可证，详见对应的 `.dist-info` 目录。
本次公开测试包不含 3DMigoto、ShaderFixes 或下列抓帧 DLL。相关说明仅适用于源码仓库和旧工具包。

## 仓库内再分发的二进制

| 组件 | 位置 | 许可证 | 来源 |
|---|---|---|---|
| 3DMigoto v1.4.9（**修改版**） | `3dmigoto_gkms/d3d11.dll` | GPL-3.0 | <https://github.com/bo3b/3Dmigoto> |
| 3DMigoto ShaderFixes | `3dmigoto_gkms/ShaderFixes/` | GPL-3.0 | 同上 |

### 修改版 `d3d11.dll` 的源码

GPL-3.0 要求随二进制提供对应的完整源码。本仓库的 `d3d11.dll` 相对上游 v1.4.9 只有一处
改动：`DirectX11/HackerDXGI.cpp` 的 `HackerSwapChain::ResizeBuffers` 补回 FLIP swap chain
的 `FRAME_LATENCY_WAITABLE_OBJECT` 标志。**完整补丁内容、插入位置与重编译命令见**
[`3dmigoto_gkms/FLIP-RESIZE-PATCH.md`](3dmigoto_gkms/FLIP-RESIZE-PATCH.md)，
按该文档在上游 v1.4.9 源码树上可逐字复现本二进制。

> **本仓库的 corresponding source = 上游 v1.4.9 源码 + 上面那份补丁文档。**
> 上游源码在 <https://github.com/bo3b/3Dmigoto> 公开可取，版本已固定为 v1.4.9；
> `FLIP-RESIZE-PATCH.md` 写明了改动的确切文件、插入位置、改动内容和重编译命令，
> 按它可在上游源码树上**逐字复现**本仓库分发的 `d3d11.dll`。改动只有一处、十余行，
> 以「上游 + 完整补丁」的形式提供是发行版常见做法，不另开 fork 仓库。
>
> 需要一份可直接 clone 的完整源码树，开 issue 说明即可。

正式发布包必须同时包含：

- 根目录 `LICENSE` 与 `third-party-notices.md`；
- `3dmigoto_gkms/FLIP-RESIZE-PATCH.md`；
- 与本文件所列固定上游版本相匹配的第三方二进制。

## 旧版抓帧工具包使用的二进制

由 [`.github/workflows/release.yml`](.github/workflows/release.yml) 在 CI 上从上游
Release 下载后打进 `gakumas-mod-toolkit-<版本>.zip`，本仓库不提交这两个文件：

| 组件 | 许可证 | 来源 |
|---|---|---|
| `nvapi64.dll`（3DMigoto v1.4.9 附带） | 见上游仓库 | <https://github.com/bo3b/3Dmigoto> |
| `d3dcompiler_47.dll`（3DMigoto v1.4.9 附带） | Microsoft 可再分发组件 | 同上 |

## 已移除的依赖

0.7.0 起 WPF Mod 管理器整体废弃，随之不再需要 Stylet / HandyControl
这两个 NuGet 包，也不再需要 .NET 构建：

| 组件 | 版本 | 许可证 | 来源 |
|---|---|---|---|
| Stylet | 1.3.7 | MIT | <https://github.com/canton7/Stylet> |
| HandyControl | 3.5.1 | MIT | <https://github.com/HandyOrg/HandyControl> |

## 只调用、不再分发的外部工具

| 组件 | 用途 |
|---|---|
| AssetStudio (CLI) | 从游戏包导出 `Geo_*.json` 与贴图；由作者本机安装，路径经 `--assetstudio` 传入 |
| Blender 4.2 LTS / 4.5 LTS | 插件宿主 |

## 同级仓库

`../gakumas-mod-runtime/` 是独立仓库，自带 LICENSE 与 third-party notices，
其依赖不在本文范围内。
