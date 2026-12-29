# SageMath 原生 Windows x64 版

[![Windows 构建与测试](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml/badge.svg)](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml)
[下载发行版](https://github.com/DDEEII/sagemath-windows-native/releases) · [安装指南](#安装指南) · [源码构建](#从源码构建) · [反馈问题](https://github.com/DDEEII/sagemath-windows-native/issues) · [English](README.md)

在 Windows 11 x64 上直接运行 [SageMath](https://github.com/sagemath/sage)。你可以在交互终端、`.sage` 脚本或 JupyterLab 笔记本中进行精确运算、符号计算、矩阵运算和绘图。安装后的目录自带 Python 解释器、数学库和 C/C++ 编译器，运行时无需 WSL、Cygwin 或 MSYS2 终端。

本项目由社区独立维护，采用 MinGW-w64 和 Windows 通用 C 运行库（UCRT），未经 SageMath 官方发布或认证。

> **首次安装请从[扩展发行版](https://github.com/DDEEII/sagemath-windows-native/releases/latest)下载安装脚本和校验清单。** 脚本会下载匹配的源码和扩展，在本机编译部分依赖，最后运行测试。单独解压扩展包无法启动 SageMath。

## 安装指南

### 环境要求

- Windows 11 x64、PowerShell 5.1 或更高版本，以及系统自带的 `curl.exe` 和 `tar.exe`。
- 安装时需要 **64 位 Python 3.12 或 3.13**、Git 和 7-Zip。安装完成后，SageMath 11.0 使用自带的 Python 3.14。
- 需要联网下载约 2 GB 的文件，另需检出源码。建议预留约 30 GB 可用磁盘空间。
- 选择可写的新目录或空目录，例如 `D:\SageInstall`。请按实际情况替换盘符，尽量缩短路径。**整个路径只能使用 ASCII 字符**，上级目录也不能含中文。

### 校验下载文件

打开[发行列表](https://github.com/DDEEII/sagemath-windows-native/releases)，选择标签以 `-win64-extensions` 结尾的版本，例如 [v11.0-win64-extensions](https://github.com/DDEEII/sagemath-windows-native/releases/tag/v11.0-win64-extensions)。从同一发行页下载 **`Install-SageMath.ps1`** 和 **`SHA256SUMS.txt`**，放到安装目录之外的同一个文件夹。仓库根目录下的同名脚本是发布模板。

在下载文件夹中打开 PowerShell，运行以下命令。

```powershell
(Get-FileHash .\SHA256SUMS.txt -Algorithm SHA256).Hash
```

将输出与发行说明中标注的 `SHA256SUMS.txt` 的 SHA-256 值逐位比对，忽略字母大小写。**如果两者不一致，请停止安装。**

### 运行安装脚本

下列命令会先根据已核对的清单校验安装脚本，通过后才开始安装。如果 `python.exe` 指向其他版本，请在脚本命令的 `-Jobs 3` 后追加 `-Python 'C:\Python313\python.exe'`，并换成实际的解释器路径。

```powershell
$hash = (Get-FileHash .\Install-SageMath.ps1 -Algorithm SHA256 -ErrorAction Stop).Hash
if ((Get-Content .\SHA256SUMS.txt -ErrorAction Stop) -contains "$hash  Install-SageMath.ps1") {
    .\Install-SageMath.ps1 -Destination D:\SageInstall -Jobs 3
} else {
    throw '安装脚本的校验值与清单不符'
}
```

安装成功后，脚本会显示 `sage.exe` 的完整路径。以 11.0 为例，运行目录是 `D:\SageInstall\SageMath-11.0-win64`。需要迁移时，请先关闭 Sage 和 Jupyter，再整体复制该目录。

## 第一次计算

在 `sage.exe` 所在目录打开 PowerShell。下面三条命令依次检查版本、计算两个分数的精确和，并求一个定积分。示例输出来自 SageMath 11.0。

```powershell
.\sage.exe --version
.\sage.exe -c "print(1/3 + 1/6)"
.\sage.exe -c "print(integral(x^2, x, 0, 1))"
```

```text
11.0
1/2
1/3
```

| 用途 | PowerShell 命令 |
| --- | --- |
| 启动交互终端 | `.\sage.exe` |
| 运行 Sage 脚本 | `.\sage.exe .\example.sage` |
| 在 JupyterLab 中打开[示例笔记本](windows/SageMath-Windows.ipynb) | 运行 `.\sage.exe -n jupyterlab`，打开 `SageMath-Windows.ipynb` 并选择 SageMath 内核 |
| 使用自带的 Python 解释器 | `.\sage.exe --python -c "from sage.all import QQ; print(QQ(1)/3)"` |

在 Sage 语法中，`^` 表示乘方，`1/3` 表示精确分数。使用 `--python` 时遵循 Python 语法，相应写法为 `**` 和 `QQ(1)/3`。

## 从源码构建

如需在本机重新编译全部 Sage 扩展，请先确认满足[环境要求](#环境要求)，再任选以下一种方式，使用全新的 `D:\SageBuild` 目录构建。

11.0 版使用预编译工具链和[第三方 11.0.rc0 基础环境](windows/prepare_runtime.py)启动构建。构建程序会应用 [Windows 编译修正](ci/compiler/fixes/)，并根据本次编译报告逐一核对已安装的扩展及其 SHA-256 校验值。

<details>
<summary><strong>使用发行版源码包构建指定版本</strong></summary>

从[发行页](https://github.com/DDEEII/sagemath-windows-native/releases)下载 `SageMath-<版本>-windows-source.7z`。先[核对校验清单](#校验下载文件)，再将压缩包的 SHA-256 值与清单中的对应条目比对。用 7-Zip 解压，确保 `D:\SageBuild\sage` 和 `D:\SageBuild\port` 是同级目录。源码包已包含所有移植补丁，无需再次应用。

```powershell
Set-Location D:\SageBuild -ErrorAction Stop
python -m venv build-python
if ($LASTEXITCODE) { throw '无法创建构建环境' }
$py = '.\build-python\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r .\port\ci\requirements.txt
if ($LASTEXITCODE) { throw '无法安装构建依赖' }
& $py -B -X utf8 .\port\ci\build.py --root D:\SageBuild --jobs 3
if ($LASTEXITCODE) { throw '构建或测试失败' }
```

GitHub 自动生成的 ZIP 和 tar.gz 源码包仅包含本移植仓库。标签以 `-windows-source` 结尾的版本是源码预览版，未提供 Windows 运行测试结果。

</details>

<details>
<summary><strong>从 Git 构建已审查的上游版本</strong></summary>

使用干净的工作树。准备脚本会核对上游标签与[锁定的提交](ci/baseline.json)，按顺序应用[补丁集](patches/series.json)，并验证合并补丁能否重现相同的源码树。

```powershell
git clone https://github.com/DDEEII/sagemath-windows-native.git D:\SagePort
if ($LASTEXITCODE) { throw '克隆仓库失败' }
Set-Location D:\SagePort -ErrorAction Stop
python -m venv .venv
if ($LASTEXITCODE) { throw '无法创建构建环境' }
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r .\ci\requirements.txt
if ($LASTEXITCODE) { throw '无法安装构建依赖' }
& $py -B -X utf8 .\ci\upstream.py --mode check
if ($LASTEXITCODE) { throw '上游版本校验失败' }
$base = Get-Content .\ci\baseline.json -Raw | ConvertFrom-Json
& $py -B -X utf8 .\ci\prepare.py --root D:\SageBuild --version $base.version --commit $base.commit
if ($LASTEXITCODE) { throw '源码准备失败' }
& $py -B -X utf8 .\ci\build.py --root D:\SageBuild --jobs 3
if ($LASTEXITCODE) { throw '构建或测试失败' }
```

</details>

两种方式生成的启动程序都位于 `D:\SageBuild\SageMath-<版本>-win64\sage.exe`。构建成功后，可按[第一次计算](#第一次计算)中的示例验证。

## 兼容性与测试范围

[11.0 发行版构建](https://github.com/DDEEII/sagemath-windows-native/actions/runs/52346408005)成功编译并导入了**全部 575 个 Sage 扩展**。九个运行测试阶段全部通过，覆盖 32 项回归检查、16 项数学与集成检查、DLL 依赖检查和部分上游文档示例。这些检查仅覆盖 SageMath 上游测试套件的一部分。

- MinGW-w64 下的 NumPy 仍属实验性构建，可能崩溃，请及时保存工作。
- 并行计算会启动新进程，中断和超时行为与 Unix 系统有差异。
- 稠密整数矩阵的 LinBox 运算由 FLINT 执行。Singular 的任务队列串行执行。
- 部分可选软件包、数据集和开发头文件未随附。为标准 Windows CPython 编译的二进制包可能与自带的解释器不兼容。

更多示例和限制见 [Windows 使用指南](windows/README.zh-CN.md)和[原生构建说明](windows/README.md)。

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 安装脚本提示模板尚未配置 | 请从扩展发行页下载作为附件发布的脚本。 |
| 安装程序拒绝目标目录 | 请使用空目录，并逐级检查路径是否含非 ASCII 字符。重试时请换用新目录。 |
| 构建或运行测试失败 | 查看构建目录下的 `reports\`。根据失败阶段检查 `extensions.json`、`dependencies.json` 或 `tests\summary.json`，再查阅对应日志。 |

## 自动构建与发布

[GitHub Actions 工作流](.github/workflows/windows.yml)每天在 UTC 03:17 检查 Sage 的稳定版标签。发现新版本后，工作流依次应用补丁、分析扩展和依赖的变化、在 Windows x64 上编译并运行测试。若标签被改写、版本超出已审查范围、补丁发生冲突、新增依赖无法满足或测试失败，工作流将停止发布并报告错误。

每个发行版的 `provenance.json` 记录源码提交，`build-reports.zip` 保存检查结果，`SHA256SUMS.txt` 列出各文件的校验值。[版本基线](ci/baseline.json)和依赖锁文件由维护者审查后更新。工作流模式和故障处理步骤见[维护指南](docs/maintenance.md)。

## 参与贡献

[提交问题](https://github.com/DDEEII/sagemath-windows-native/issues)时，请附上发行标签、Windows 版本、能够复现问题的最短示例和相关日志片段。请先移除个人路径和凭据。提交代码变更时，请补充回归测试，安装[构建依赖](ci/requirements.txt)后在仓库根目录运行 `python -m unittest discover -s tests -v`。

## 许可与致谢

本移植项目采用 [GNU GPL 第 3 版](LICENSE) 发布，基于 [SageMath](COPYING.txt) 和 [SageMath Windows 构建项目](https://github.com/liyiliuxingyu/sagemath-windows-build)（[MIT 许可](windows/PORT-LICENSE.txt)）开发。第三方组件保留各自的许可。部分依赖的再分发条件仍待核实，因此完整运行环境在用户本机组装。详见[第三方许可与源码说明](THIRD_PARTY.md)。
