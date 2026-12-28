# Windows 发布维护

## 工作流入口

在 [Actions](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml) 选择 Run workflow。默认分支的推送与拉取请求执行 check。每天 03:17 UTC 的定时任务使用 auto。GitHub 的定时任务可能延迟，无活动时请确认工作流没有被平台自动暂停。

| 模式 | 默认上游版本 | 成功结果 |
| --- | --- | --- |
| check | 当前审查基线 | 单元测试、补丁重放、完整 Git tree 对比和两份变更报告 |
| build | 最新稳定版 | 从上游源码完整编译、运行测试、打包并保存 Actions 产物 |
| source | 最新稳定版 | 完成 check 后发布源码预览，标签与正式版隔离 |
| publish、auto | 最新稳定版 | 完成 build 后发布 Windows 原生扩展和安装脚本 |

可手动输入纯数字稳定版本。检测器对附注标签取实际提交，忽略开发版、候选版与测试版，拒绝基线被重写、版本倒退、跨主版本和超出许可的小版本跨度。定时任务选取当时最新的稳定版本。已发布且上游提交一致时跳过，网络或 API 错误会重试并最终报错。没有成功发布的版本会在下一次轮询重试。

代码检出、编译和测试只有读取权限。发布在独立 Ubuntu 作业中进行，仅使用当前工作流的产物 ID，执行仓库内的发布代码。此作业要求默认分支仍指向构建提交。先生成草稿，校验文件名、大小和 GitHub 返回的 SHA-256，再验证标签、公开发行版并复查。中断后相同构建可继续上传缺失资产。已有文件不匹配时不会覆盖，需人工核实草稿归属。标签指向移植仓库提交，来源清单另存上游提交。

## 处理失败

1. 看失败步骤和 Actions 摘要。下载 `checks-...`，先读 `reports/extensions.json` 和 `reports/dependencies.json` 中的 `blockers`、`changes` 与 `warnings`。两份静态检查都会运行。源码冲突会更早停止，请看 `git apply` 的错误路径。
2. 遇到新 Meson 语法、目标移除或改名、新库、编译器参数、ABI 或开发头变化，分别检查 `ci/extensions.py`、`ci/compile_all.py`、`ci/compiler/fixes/`、`ci/headers/` 和 `windows/`。无需新映射的新增扩展可以自动进入全量计划。每次编译全体扩展，不复用上次构建的 Sage 二进制。
3. 依赖分析读取上游 Meson、Python 元数据和 `build/pkgs` 配方并与 Windows 固定输入及真实运行环境比对。11.0 中有 43 项活动声明缺少直接版本证据，会在报告中保留警告。另有两项 `source_compatible` 仅核验 `sage-docbuild` 和 `sage-setup` 各自指向本次源码版本的约束，不能作为运行包已安装这些组件的证据。新增未满足的必需条件、包主版本变动或未审查的锁变更会失败。不要仅为消除报错而去掉约束。
4. 对编译错误，先查 `work/full-build.json` 和 `reports/failures`。完整日志在构建机的 `work/fullcc/logs`。单模块复现可运行下方命令，诊断产物不能用于发布。运行时问题看 `reports/tests/summary.json` 与相应阶段日志。测试脚本拒绝不完整、超时或失败的结果。
5. 对下载失败，检查归档是否过期、镜像是否提供同一版本、SHA-256 是否仍匹配。更新来源前在独立目录复核内容和许可。缓存包含 178 份基础归档、17 份额外开发源码和一个固定提交的 Singular 检出。使用新的构建目录，仅复制已锁定的原始输入。可用 `ci/build.py --offline` 复建。不要把已安装运行包、工作目录或令牌提交到仓库。

```powershell
$root = 'D:\SageBuild'
$rt = Join-Path $root 'SageMath-11.0-win64'
python ci\compile_all.py --source "$root\sage" --runtime $rt --work "$root\work" --plan "$root\reports\extensions.json" --no-install --scratch diagnose --only sage.matrix.matrix0
```

## 更新补丁与基线

解释器生成器由 `src/sage/ext/interpreters/meson.build` 的命令选择。支持 `src/sage_setup/autogen/interpreters` 和 `tools/interpreters-autogen`。生成器入口和源码摘要须与编译计划一致。新位置或命令格式需要人工检查。

11.1.beta0 的预演发现 `split_decomposition` 和 `coin_backend` 两个新扩展。后者需要 CBC。即使上游将 CBC 标为可选依赖，全量 Windows 编译仍需先审查其源码、许可、头文件、链接库和运行测试。预演结果不代表后续稳定版的实际目标清单。

用 `python ci/upstream.py --mode build` 取得目标稳定版与提交。向 `ci/prepare.py` 显式传入这两个值。基线外版本须先独立核实上游标签、迁移范围和运行时 ABI。在维护分支更新 `ci/baseline.json` 后提交，在干净的工作树验证。对照上游源码修复 `patches/` 中的补丁。使用 `git diff --binary --full-index --no-renames` 导出，在 `series.json` 更新顺序、SHA-256 和文件数。Windows 文件由准备脚本从移植仓库提交中导出。完整合并补丁可以对同一上游提交执行 `git apply --index`。构建时的 Cython 和头文件修正还需要源包里的 `port/ci`。

只有在检查新配方和运行时版本证据后，才在维护分支手动刷新相应清单。以下命令假设已获取新源码和匹配的测试运行目录。检查差异后重新用默认严格模式跑一遍，执行全量构建和运行时验收再合并。

```powershell
python ci\extensions.py --source "$root\sage" --freeze --out "$root\extensions-review.json"
python ci\dependencies.py --source "$root\sage" --runtime $rt --freeze --out "$root\dependencies-review.json"
git diff -- ci/extensions-lock.json ci/dependencies-lock.json
python -m unittest discover -s tests -v
python ci\license_audit.py
```

自动流程从不运行 `--freeze`，也不会自动改写默认分支。版本更新结果保存在相应 Release 的源码、补丁、编译报告和 `provenance.json` 中。
