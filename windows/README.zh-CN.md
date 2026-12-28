# SageMath Windows x64 便携版

本说明适用于安装完成后可整体移动的 `SageMath-<版本>-win64` 运行目录。公开发行的扩展包单独解压后无法运行。请先按[项目安装指南](https://github.com/DDEEII/sagemath-windows-native#安装或从源码构建)下载并验证安装脚本。脚本还需联网下载依赖，在本机编译外部组件。安装和编译请使用可写的短路径，例如 `D:\SageBuild`，上级目录也须使用 ASCII 字符。

目标平台为 Windows 11 x64。此为社区源码基础上的本地移植，未获 SageMath 官方发布或认证。安装完成的运行目录自带 UCRT64 Python 3.14.11、数学库、Jupyter 和用于常见 Cython 扩展的 GCC。运行时无需 WSL、Cygwin、MSYS2 终端、管理员权限或另装 Python。

## 第一次运行

使用安装脚本或从源码构建成功后，直接打开生成的运行目录。若已另行取得完整便携版压缩包，可用 7-Zip 将其完整解压到有写入权限的本地目录。便携版建议预留 6 GB 以上空间，移动时保留整个目录。建议使用简短的 ASCII 路径以兼容第三方工具。请勿在压缩包内直接运行或只复制 `sage.exe`。

双击 `sage.exe` 可进入交互界面，也可在该文件所在文件夹打开 PowerShell，依次运行以下命令。

```powershell
.\sage.exe --version
.\sage.exe -c "print(integral(sin(x),x)); print(matrix(ZZ,2,[1..4]).minpoly()); print(SymmetricGroup(5).order())"
```

第一条命令显示本次构建采用的 Sage 源码版本。可在 `share\sage\windows-build.json` 中核对上游版本、发布日期和构建范围。第二条命令依次输出 `-cos(x)`、`x^2 - 5*x - 2` 和 `120`。第一次启动需要建立缓存。按 Ctrl+C 可以尝试中断当前计算，输入 `exit` 可退出交互界面。

## 使用笔记本

```powershell
.\sage.exe -n jupyterlab
```

在浏览器中打开随包的 [SageMath-Windows.ipynb](SageMath-Windows.ipynb)，选择与 `--version` 输出一致的 **SageMath** 内核。按 Shift+Enter 运行多项式、矩阵、积分和绘图示例。若浏览器未自动打开，请复制终端显示的本地登录地址到浏览器，并将地址保密。用 `.\sage.exe -n` 可以启动 Notebook。使用完成后，在运行服务的终端按 Ctrl+C，按提示确认关闭。

## 脚本和本地编译

将自己的脚本保存在工作目录，可以用可执行文件的完整路径启动。下列示例在便携版目录内执行。

```powershell
.\sage.exe ".\我的计算.sage"
.\sage.exe --python -c "from sage.all import QQ; print(QQ(1)/3 + QQ(1)/6)"
.\sage.exe -t .\lib\python3.14\site-packages\sage\misc\functional.py
```

在 Sage 提示符、Sage 内核和 .sage 文件中，`^` 表示乘方，`1/3` 表示精确分数。使用 `--python` 时遵循 Python 语法，可用 `**` 和 `QQ(1)/3`。请只运行可信的代码和笔记本。

把以下代码以 UTF-8 保存为 `平方.spyx`，然后运行 `.\sage.exe ".\平方.spyx"`。编译成功后会输出 529。

```cython
def square(int n):
    return n * n

print(square(23))
```

编译器在 `tools\ucrt64`。支持 C、C++、OpenMP 和部分数学库的头文件，未包含所有第三方库的开发环境，例如 PARI 开发头。普通 PARI 计算使用随包运行库。若在环境中设置了 `SAGE_UCRT64`，会优先使用该路径的工具链。

## 已知差异与限制

- 本移植在第三方 11.0.rc0 便携包上构建，保留部分预编译依赖。构建记录中的 `incremental` 表示安装后仍有 Sage 扩展来自基础包。`all-sage-extensions` 表示所有已安装的 Sage 扩展均与全量编译报告逐一核对通过。请结合配套的验收报告判断功能覆盖范围。构建方法及来源见配套源码的 `windows/README.md`。
- NumPy 2.4.4 在 MinGW-w64 上会发出实验性构建警告，可能崩溃。保留了原始警告。请保存好工作，对重要数值结果进行独立复核。本包未经过完整的上游长测或跨机器验收。
- Windows 没有 POSIX 的进程复制语义。Sage 的并行接口通过启动新进程并传递可序列化对象工作，超时包含启动开销。文档测试串行运行。进程信号和部分中断测试仅适用于 Unix。
- 稠密整数矩阵的 LinBox 适配层改用 FLINT 计算，显式选择对应 LinBox 算法时也适用。稀疏矩阵路径保持不变。
- Sage 内置 PARI 2.17.1 以单线程运行，独立 GP 使用隔离的 2.17.3。GAP 4.16.1 的 Runtime() 在内核计时为零时使用经过的毫秒数，RUNTIMES() 的 CPU 时间字段仍为零。
- Singular 4.4.1 的任务队列串行执行，超时仅在任务之间检查。支持 SSI 文件和本地管道。SSI 的 fork、tcp、connect 及 alarm 仍不可用。
- 未打包所有可选程序、数据集、商业求解器或完整 LaTeX 系统。MinGW Python 扩展与普通 python.org 的 Windows 二进制扩展不一定兼容。请保留原包，避免直接升级其中的 Python 和数值库。

许可证见 `share\licenses`、`tools\ucrt64\share\licenses` 及各软件自己的许可文件。移除便携目录前请先关闭 Sage 和笔记本服务，并备份自己的文件。用户目录中的配置和缓存会保留。
