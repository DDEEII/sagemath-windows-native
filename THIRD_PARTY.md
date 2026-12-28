# 第三方代码、许可与对应源码

本仓库维护非官方的 Windows x64 移植。2026 年 12 月 28 日的修改涉及 Sage 的 Windows 路径、子进程、数值类型、Cython 和 C/C++ 接口、依赖适配、构建与测试。逐文件差异见 [补丁序列](patches/series.json)，构建时追加的修改见 [Windows 脚本](windows/) 和 [编译修正](ci/compiler/fixes/)。后续变更见各提交记录和发行版构建报告。所有原作者保留其著作权。软件依相应许可提供，不附保证。

## 上游与归属

- [SageMath 11.0](https://github.com/sagemath/sage/tree/592a6a7341d3063dfc135deed2946b029a629eb5) 是本移植的起始基线。[COPYING.txt](COPYING.txt) 保留上游的版权及许可说明。Sage 发行整体使用 [GNU GPL 第 3 版](LICENSE)，仅适用该版。Sage 原创库代码依 [GNU GPL 第 2 版](licenses/GPL-2.0.txt) 或更高版本提供。文档依 [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) 提供。原始文件中的作者和许可说明继续适用。另见 [上游作者](https://github.com/sagemath/sage/blob/592a6a7341d3063dfc135deed2946b029a629eb5/AUTHORS.md)。
- [SageMath Windows build](https://github.com/liyiliuxingyu/sagemath-windows-build/tree/b49a9d048f1fe17192e113a2301d0505225dff9a) 为 Windows 构建提供了参考实现和预编译基础。Copyright (c) 2026 SageMath Windows build project contributors。其贡献的 MIT 许可全文见 [windows/PORT-LICENSE.txt](windows/PORT-LICENSE.txt)。该许可限于相应贡献，基础包中的 Sage 和依赖各自保留原许可。
- [Singular 4.4.1](https://github.com/Singular/Singular/tree/fc93f43aefd9c6fa6a606ce46eb9f34864d8baee) 提供 Factory 等头文件和待修补的脚本。主要代码采用 GPL 第 2 或第 3 版，组件例外与作者见 [licenses/Singular-COPYING.txt](licenses/Singular-COPYING.txt)。
- GAP 4.16.1 核心的脚本、计时接口及文档相关修改适用 GPL 第 2 版或更高版本。原作者见 [licenses/GAP-COPYRIGHT](licenses/GAP-COPYRIGHT)。GAP 另行安装的软件包有各自的许可。
- nauty 2.9.3 的 shortg 排序与工具构建涉及上游源码。见 [原版权声明](licenses/nauty-COPYRIGHT) 和 [Apache License 2.0](licenses/nauty-LICENSE-2.0.txt)。对 shortg 的修改位于 windows/build_generators.py 和 windows/shortg_windows.c。
- LinBox 和 FFLAS-FFPACK 的模板及头文件可在编译时进入扩展。参见 [LinBox 作者](licenses/LinBox-AUTHORS)、[FFLAS-FFPACK 作者](licenses/FFLAS-FFPACK-AUTHORS) 和 [LGPL 第 2.1 版](licenses/LGPL-2.1.txt)。HiGHS 配置头文件对应的 MIT 许可见 [licenses/HiGHS-LICENSE.txt](licenses/HiGHS-LICENSE.txt)。各源码包及文件内的完整声明继续适用。
- 编译使用 CPython 和 Boost 的开发头文件，参见 [Python 许可](licenses/Python-LICENSE.txt) 和 [Boost 许可](licenses/Boost-LICENSE.txt)。生成 C 和 C++ 的工具采用基础包中的 [Cython 3.2.4](https://github.com/cython/cython/blob/3.2.4/LICENSE.txt)，作者包括 Robert Bradshaw、Stefan Behnel、David Woods 和 Greg Ewing，采用 Apache License 2.0。

## Windows 扩展的对应源码

检查 11.0 构建计划时，以下代码直接参与了扩展链接。发布这些扩展时，应让使用者能从同一发行页获得相应版本的源码、修改、构建脚本和许可。应保留整个 [licenses](licenses/) 目录，包含下列两个未经修改的源码归档。

| 扩展 | 代码来源与复建路径 |
| --- | --- |
| sage.libs.coxeter3.coxeter | [coxeter.tar.bz2](licenses/static-sources/coxeter.tar.bz2) 来自 [Coxeter 3](https://github.com/tscrim/coxeter/tree/8ac9c71723c8ca57a836d6381aed125261e44e9e)。Copyright (c) 2002 Fokko du Cloux。ci/headers/coxeter 保留 Mike Hansen 和 Travis Scrimshaw 的头文件贡献及原声明。GNU GPL 声明及条文在归档的 main.cpp。另见 Sage 的 build/pkgs/coxeter3/patches 和 windows/build_optional.py，后者调整目录定位与包装器，编译后链接 cox-*.o。 |
| sage.libs.sirocco | [mingw-w64-sirocco-2.1.1-1.src.tar.zst](licenses/static-sources/mingw-w64-sirocco-2.1.1-1.src.tar.zst) 包含 MSYS2 的 PKGBUILD、.SRCINFO 及 [Sirocco 2.1.1](https://github.com/miguelmarco/SIROCCO2/tree/2.1.1) 原始源码包和 GPL 第 3 版许可。MSYS2 记录为 GPL-3.0-only。该配方生成静态库 libsirocco.a。可在 MSYS2 UCRT64 构建环境用 makepkg-mingw 复建，取生成的 UCRT64 包中的库与头文件供编译使用。 |
| sage.symbolic.expression | windows/build_ginac.py 将 Sage 的 src/sage/symbolic/ginac 源码编译成 libpynac.a。GiNaC 含 Johannes Gutenberg University Mainz 及其他作者的贡献，参见各源文件的 GPL 第 2 版或更高版本声明。分发时必须保留移植修改。 |
| 其他直接编译的源文件 | 三角剖分、Farey 符号、Bernoulli 数、hypellfrob 和离散高斯采样的附加 C、C++ 源码均在 Sage 源码树。libgap.dll.a 由 GAP 导出表生成，用于从 libgap.dll 导入符号。 |

[编译脚本](ci/compile_all.py) 与 [扩展清单](ci/extensions-lock.json) 记录模块、编译选项与源码输入。对不同 Sage 版本需重新检查附加源文件、静态库、模板和头文件。对应源码还应涵盖为构建该版本所需的接口定义和脚本。见 [生成头文件的来源](ci/headers/sources.json)、[头文件修改与安装步骤](ci/devheaders.py) 和 [GNU GPL 第 3 版第 1、6 节](https://www.gnu.org/licenses/gpl-3.0.html#section6)。请保留明确的源码获取方式，并按实际发布内容提供相关源码和声明。归档哈希和配方匹配本身无法证明发布条件已经满足。

## 在用户机器上取得的第三方输入

[windows/windows-cache.json](windows/windows-cache.json) 保存下载地址和 SHA-256。[licenses/source-inputs.json](licenses/source-inputs.json) 用同一路径关联第三方来源。[依赖锁定文件](ci/dependencies-lock.json) 记录构建阶段和版本。11.0 的这组输入含 178 个归档及一个 Singular 检出。缓存包含编译工具和构建用文件，最终安装的文件集合另行确定。

| 分组 | 内容和证据 |
| --- | --- |
| source_archives | 21 个直接输入的源包。按路径从 windows/windows-cache.json 取得下载地址，包内的声明及补丁决定具体适用条款。 |
| msys2 | 148 个 UCRT64 包，对应 137 个源包。二进制包中的 .BUILDINFO 记录包名、版本和 PKGBUILD 的 SHA-256，.PKGINFO 记录许可及主页。源包须从 [MSYS2 sources](https://repo.msys2.org/mingw/sources/) 获取。pkgbuild_sha256 仅对应配方内容。记录 sha256 的源包可另核整个归档。 |
| wheels | 6 个 wheel，按 PyPI 发布信息匹配源码包和 SHA-256。bundled_dlls 列出 wheel 中的 DLL。NumPy 及 PySCIPOpt 包含额外组件，如 OpenBLAS、SCIP、Ipopt、MUMPS、Intel 和 Microsoft 运行库，分别核对其许可、来源和再分发条件。 |
| conda | 独立 GP 来自 conda-forge 的 PARI 2.17.3。清单列出其源码、固定的配方提交及四个应用补丁。另一个用于库接口的 PARI 2.17.1 有独立源码。VC 运行库为 Microsoft 的二进制软件，条款见包内 info/licenses，另见 [微软再分发说明](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)。 |
| runtime | [11.0.rc0 基础包](https://github.com/liyiliuxingyu/sagemath-windows-build/releases/tag/mingw64-sage-11.0rc0-2026-12-16) 在本地提供预编译依赖。其内部软件、嵌套软件包、实际编译时的补丁、对应源码和再分发条件尚未逐件确认。 |

仅发布 Windows 构建脚本、源码和从该源码生成的 Sage 扩展时，第三方完整运行目录和构建缓存不随扩展一起提供。若再分发本地生成的运行目录或整个缓存，需单独核查所有实际随附的二进制、数据库和文档，保留适用声明，准备对应源码并确认受限运行库的再分发权。MIT 许可或包管理器元数据均无法单独证明已取得这些权利。

## 离线复核

在本仓库根目录用宿主 Python 3.12 或更新版本运行。第一条命令只使用标准库。读取 zstd 档案时，Python 3.12 和 3.13 需要 zstandard 包。脚本不会联网，也不会执行归档内的安装或构建脚本。

```powershell
python -B ci/license_audit.py
python -B ci/license_audit.py --work work --headers work/fullcc/full-deps/cache
python -B ci/license_audit.py --sources external-sources
```

默认检查 11.0 基线、归属文件、补丁、静态源码归档和各输入清单的一致性。--work 检查 178 个缓存归档及其内部元数据。--headers 核对额外的头文件源码包。--sources 从同一目录按原文件名检查所有 MSYS2 源包的配方、PyPI 源包和 PARI 2.17.3 源包。仅抽查已下载的部分源包时可增加 --partial，输出会报告实际检查数量。结果只反映这些检查的范围。
