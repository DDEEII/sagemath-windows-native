# 原生 Windows x64 构建说明

使用便携包请看[中文使用说明](README.zh-CN.md)。本目录与同一版本的移植补丁配合使用，目标为原生 Windows x64 UCRT。构建工具来自 MSYS2 的 UCRT64 软件仓库，固定为 MinGW-w64 GCC 16.2.0 和 CPython 3.14.11。运行时无需 MSYS 的 POSIX 兼容层。

## 源码版本和构建记录

`--source` 指向已应用 Windows 补丁的 [Sage 源码](https://github.com/sagemath/sage)根目录，默认使用本目录的上级目录。脚本会交叉核对 `VERSION.txt` 与 `src/sage/version.py` 的版本、日期和标题。`sage.exe --version`、`sage.config.VERSION` 和 Jupyter 内核名称沿用上游版本。Python 软件包版本按 PEP 440 规范化，附加 `+windows.ucrt64` 标明本地构建。不同 Sage 版本使用各自的工作目录和安装目录。升级源码后需重新检查依赖、补丁和测试。

固定引导包来自 [liyiliuxingyu/sagemath-windows-build](https://github.com/liyiliuxingyu/sagemath-windows-build/releases/tag/mingw64-sage-11.0rc0-2026-12-16)，参考工程提交 `b49a9d048f1fe17192e113a2301d0505225dff9a`。文件 `SageMath-11.0.rc0-win64-portable.7z` 的 SHA-256 为 `2aefc852ae6a127138e5f5ca0bef27b1fa411922f3b8562e6af763143a20e6d3`。引导包版本只标记基础环境，独立于本次选用的 Sage 源码。

运行目录中的 `share/sage/windows-build.json` 记录构建范围。

- `incremental` 表示 22 个阶段和安装步骤已完成，仍复用引导包中的部分 Sage 扩展。各阶段包括启动器、GiNaC、部分 Cython 扩展、Singular、矩阵、p-adic、BRiAl、eclib、PARI、子进程、MeatAxe、图生成程序、可选模块、SCIP 和 CVXPY。安装时追加 Jupyter。
- `all-sage-extensions` 表示全量编译报告与已安装的 Sage 扩展一一匹配，并已核验各文件的 SHA-256。记录中的 `sage_extensions` 和 `report_sha256` 给出核验数量和报告摘要。还应使用 `ci/extensions.py` 按上游构建计划核对模块集合，并独立执行运行时测试。

两种构建均使用部分预编译的第三方依赖。并行、GAP 计时、Singular 任务队列、稠密矩阵算法及 NumPy 的限制见[已知差异与限制](README.zh-CN.md#已知差异与限制)。

## 准备和增量安装

使用 Windows 11 x64、PowerShell、Git、7-Zip、系统 tar.exe、curl.exe 和宿主 Python 3.12 或更新版本。宿主 Python 需安装 pefile、zstandard 和 packaging。推荐使用较短的工作路径。

下面的示例从移植仓库根目录执行，假定 `patched-sage` 已应用补丁并包含本目录的副本。可按实际路径调整 `$src`。先按主仓库说明准备构建缓存，确保 `work/native.7z`、`work/ucrt/cache` 和 `work/ginac/Singular/.git` 等路径完整。运行目录 `work/new-runtime` 在开始时必须不存在。

```powershell
$src = 'patched-sage'
$w = "$src/windows"
$rt = 'work/new-runtime'
python -B "$w/check_cache.py" --work work
if ($LASTEXITCODE) { throw 'Cache check failed' }
python -B "$w/bootstrap.py" --offline
if ($LASTEXITCODE) { throw 'Toolchain setup failed' }
python -B "$w/prepare_runtime.py" --offline --dest $rt
if ($LASTEXITCODE) { throw 'Runtime setup failed' }
python -B "$w/compile_native.py" --source $src --runtime $rt --work work --jobs 4 --offline
if ($LASTEXITCODE) { throw 'Native build failed' }
python -B "$w/install.py" --source $src --runtime $rt --work work --offline
if ($LASTEXITCODE) { throw 'Installation failed' }
& "$rt/sage.exe" --version
```

如需在线准备基础环境，可跳过缓存检查并移除上述四处 `--offline`。各阶段按脚本中固定的版本和散列校验下载内容。依赖清单及下载位置见 [windows-cache.json](windows-cache.json)、[ucrt64.lock.json](ucrt64.lock.json)、[manifest.json](manifest.json) 和 [cvxpy_sources.json](cvxpy_sources.json)。若 7-Zip 无法自动定位，请通过 `--sevenzip 'C:\Program Files\7-Zip\7z.exe'` 指定路径。自定义 `bootstrap.py --cache` 时，给 `install.py` 传入相同的 `--toolchain-cache`。

`compile_native.py --dry-run` 列出构建顺序。`--only` 可单独重建选定组件及前置依赖。修改 C++ 头后可加 `--fresh` 刷新 GiNaC 对象。`work/native-build.json` 记录已成功完成的阶段。安装时必须具备当前源码版本的全部阶段记录。重新部署前请关闭安装目录中的 Sage、GAP、Singular 和笔记本进程。安装会覆盖目标文件，请限定在专用的解压目录中执行。

## 重编所有 Sage 扩展与验收

沿用上述变量。全量重编还需主仓库 `ci` 下的编译规则和额外开发头文件。先按仓库总说明在 `work/fullcc/full-deps/include` 准备对应依赖。涉及新增依赖或模块移除时，请检查差异报告并修改构建规则。

```powershell
python -B ci/dependencies.py --source $src --runtime $rt --out work/dependencies.json
if ($LASTEXITCODE) { throw 'Dependency review required' }
python -B ci/extensions.py --source $src --out work/plan.json
if ($LASTEXITCODE) { throw 'Extension review required' }
python -B ci/compile_all.py --source $src --runtime $rt --work work --plan work/plan.json --jobs 4
if ($LASTEXITCODE) { throw 'Full compilation failed' }
python -B ci/extensions.py --source $src --runtime $rt --build-manifest work/full-build.json --out work/extension-audit.json
if ($LASTEXITCODE) { throw 'Extension audit failed' }
python -B "$w/build_inventory.py" --work work --runtime $rt --report work/full-build.json --output work/inventory.json
if ($LASTEXITCODE) { throw 'Inventory check failed' }
python -B ci/test_runtime.py --source $src --runtime $rt --out work/runtime-tests
if ($LASTEXITCODE) { throw 'Runtime tests failed' }
```

`ci/compile_all.py` 安装成功后会自动执行 `refresh_metadata.py`，刷新 Python 包清单和构建记录。`build_inventory.py` 需要保留原始引导归档和编译目录。在全量构建之前验收增量阶段时，省略 `--report`。运行时测试可分别使用 `verify.py`、`regression.py`、`check_imports.py` 和 `pe_audit.py` 排查。单独检查源码版本可用 `python -B "$w/verify.py" $rt --source $src --output work/accept.json`。

静态导入表无法涵盖所有动态加载的可选工具，扩展导入测试也不会覆盖所有数学函数。实际测试范围和结果见本次生成的报告。

## 许可与来源

SageMath 许可见 [COPYING.txt](../COPYING.txt)，基础移植工程的 MIT 许可见 [PORT-LICENSE.txt](PORT-LICENSE.txt)。运行时的许可证保存在各组件目录和 `share/licenses`。各软件包保留自身许可条件。若另行分发，请逐项核对第三方许可和对应源码的提供要求。
