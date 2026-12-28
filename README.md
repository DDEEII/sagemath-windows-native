# SageMath for Windows x64

[![Windows build](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml/badge.svg)](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml) · [Releases](https://github.com/DDEEII/sagemath-windows-native/releases) · [Actions](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml)

A community Windows port of SageMath using MinGW-w64, UCRT and native CPython. The source build recompiles every Sage extension. It uses locked third-party binaries and builds selected external components locally. A source preview contains code only. A tested extension release requires installation and dependency downloads. This project is independent of the SageMath team.

本仓库维护原生 Windows x64 移植，运行时无需 WSL、Cygwin 或 MSYS 终端。当前审查基线是 [SageMath 11.0](https://github.com/sagemath/sage/tree/592a6a7341d3063dfc135deed2946b029a629eb5)。仓库保存移植所需的[补丁](patches/series.json)、[编译适配](ci/compiler/fixes)、[启动器和原生组件](windows)、依赖锁、测试和发布工具。每次构建从上游稳定标签重新得到完整源码，并核对对应提交。

## 选择下载内容

| 发布标签 | 内容和用途 |
| --- | --- |
| `v<版本>-windows-source` | 源码预览，含已应用补丁的完整 Sage 源码、移植仓库快照、可重放的合并补丁和静态检查报告。此阶段没有 Windows 可执行程序，也没有通过运行验收的含义。 |
| `v<版本>-win64-extensions` | 全量构建和运行测试成功后发布。包含 Sage 原生扩展、安装脚本、匹配的源码包、构建报告、来源记录及 SHA-256 校验清单。扩展压缩包不能单独运行。 |

在 [Releases](https://github.com/DDEEII/sagemath-windows-native/releases) 里找相应标签。GitHub 自动附带的 Source code (zip/tar.gz) 仅含本仓库，完整上游源码在单独的 `SageMath-<版本>-windows-source.7z` 中。

## 安装或从源码构建

Choose a short, writable ASCII path such as `D:\SageBuild` for installation or compilation. This applies to every parent directory. The bootstrap version of Singular and the MinGW linker can fail on non-ASCII paths. Run `sage.exe` in the resulting `SageMath-<version>-win64` folder after installation.

建议使用 Windows 11 x64、64 位 Python 3.13、Git、7-Zip 和 curl.exe。安装和编译请使用可写的短路径，例如 `D:\SageBuild`。**包括上级目录在内，整个路径需使用 ASCII 字符**，否则引导阶段的 Singular 或 MinGW 链接器可能无法加载文件。建议预留约 30 GB 空间。下载量约 2 GB，另需检出源码。PowerShell 下执行以下命令。安装完成后，在生成的 `SageMath-<版本>-win64` 目录运行 `sage.exe`。交互、脚本、Jupyter 和本机编译示例见[中文使用说明](windows/README.zh-CN.md)。

**使用已发布的扩展。** 仅当正式扩展版存在时，从同一发行页下载 `Install-SageMath.ps1` 和 `SHA256SUMS.txt`。先对照发行正文中的清单哈希，再核对脚本哈希。仓库内同名文件是待填入版本与摘要的模板。安装会下载依赖并编译外部组件。

```powershell
Get-FileHash .\SHA256SUMS.txt, .\Install-SageMath.ps1 -Algorithm SHA256
.\Install-SageMath.ps1 -Destination D:\SageInstall -Jobs 3
```

**从完整源码压缩包编译。** 将已核对的源码包解压到新的 `D:\SageBuild`，其下应直接包含 `sage` 和 `port` 两个目录。

```powershell
Set-Location D:\SageBuild
python -m venv build-python
$py = '.\build-python\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r port\ci\requirements.txt
if ($LASTEXITCODE) { throw 'Build dependencies failed' }
& $py -B -X utf8 port\ci\build.py --root D:\SageBuild --jobs 3
if ($LASTEXITCODE) { throw 'See the failed step and reports' }
```

**直接从 Git 构建。** 以下命令选择经过审查的基线。去掉 `--mode check` 并改用 `--mode build` 可在检查更新时探测最新稳定版。如何选择提交、更新锁和处理构建失败见[维护指南](docs/maintenance.md)。

```powershell
git clone https://github.com/DDEEII/sagemath-windows-native.git D:\SagePort
Set-Location D:\SagePort
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r ci\requirements.txt
if ($LASTEXITCODE) { throw 'Build dependencies failed' }
& $py ci\upstream.py --mode check
if ($LASTEXITCODE) { throw 'Upstream check failed' }
$base = Get-Content ci\baseline.json -Raw | ConvertFrom-Json
& $py -B -X utf8 ci\prepare.py --root D:\SageBuild --version $base.version --commit $base.commit
if ($LASTEXITCODE) { throw 'Source preparation failed' }
& $py -B -X utf8 ci\build.py --root D:\SageBuild --jobs 3
if ($LASTEXITCODE) { throw 'Build or test failed' }
```

## 自动更新与边界

[工作流](.github/workflows/windows.yml) 每天 03:17 UTC 检查数字稳定标签。新版本触发补丁重放、扩展和依赖差异检查、Windows 编译、测试和发布。版本、上游提交、合并补丁、发行文件名和安装元数据随目标版本更新。每次生成版本化源码快照，审查基线与锁文件由维护者在确认兼容性后更新。

11.0 计划有 575 个 Sage 扩展，包括自动生成的解释器。全量构建在安装前重新编译所有目标，检查 Windows ABI、导出符号、文件清单和哈希。测试包括扩展导入、DLL、数学运算、Jupyter、Ctrl+C 和选定上游文档示例。未覆盖上游全部长测。版本越界、补丁冲突、依赖无法解析或测试失败时，正式发布终止。

工具链、原生 Python 3.14 和部分第三方库使用校验过的预编译输入。引导阶段使用第三方 11.0.rc0 包，最终核对所有 Sage 扩展已替换。部分外部 DLL 的完整再分发条件仍待核实，项目不发布整个第三方运行环境。NumPy MinGW 构建属实验性，进程、信号、LinBox 和 Singular 存在[已知差异](windows/README.zh-CN.md#已知差异与限制)。

## 许可与贡献

项目以 [GPL 第 3 版](LICENSE) 分发。上游、参考移植和第三方组件保留各自许可，详见 [COPYING.txt](COPYING.txt) 与 [THIRD_PARTY.md](THIRD_PARTY.md)。欢迎提交最小复现、Windows 版本、上游版本、失败阶段及已去除个人信息的日志。请勿上传凭据、用户目录或整个编译缓存。
