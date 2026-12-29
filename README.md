# SageMath for Windows x64

[![Windows CI](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml/badge.svg)](https://github.com/DDEEII/sagemath-windows-native/actions/workflows/windows.yml)
[Releases](https://github.com/DDEEII/sagemath-windows-native/releases) · [Installation](#installation) · [Build from source](#build-from-source) · [Report an issue](https://github.com/DDEEII/sagemath-windows-native/issues) · [简体中文](README.zh-CN.md)

Run [SageMath](https://github.com/sagemath/sage) directly on Windows 11 x64. Work with exact arithmetic, symbolic expressions, matrices, and plots in the interactive shell, in `.sage` scripts, or in JupyterLab. The installation includes Python, mathematical libraries, and a C/C++ compiler. Sage runs without WSL, Cygwin, or an MSYS2 shell.

This community port is independent of the SageMath project. It uses MinGW-w64 and the Windows Universal C Runtime (UCRT).

> **Installing SageMath?** Start with the [Windows extension release](https://github.com/DDEEII/sagemath-windows-native/releases/latest). Download the installer and checksum file. The installer fetches the matching archives, builds several dependencies locally, and tests the result. The extension archive alone cannot run Sage.

<a name="安装或从源码构建"></a>

## Installation

### Requirements

- Windows 11 x64 with PowerShell 5.1 or later, `curl.exe`, and `tar.exe`.
- **64-bit Python 3.12 or 3.13** for installation, plus Git and 7-Zip. The SageMath 11.0 runtime includes its own Python 3.14.
- Internet access for roughly 2 GB of downloads plus source checkouts. Allow about 30 GB of free disk space for the build.
- A new or empty, writable directory such as `D:\SageInstall`. Keep the path short and use **ASCII characters in every folder name**, including parent directories. Substitute a writable drive on your machine.

### Verify the download

Open [Releases](https://github.com/DDEEII/sagemath-windows-native/releases) and choose a tag ending in `-win64-extensions`, such as [v11.0-win64-extensions](https://github.com/DDEEII/sagemath-windows-native/releases/tag/v11.0-win64-extensions). Save **`Install-SageMath.ps1`** and **`SHA256SUMS.txt`** from the same release together in a folder outside the installation directory. The script in the repository is a template.

Open PowerShell in the download folder and run the following command.

```powershell
(Get-FileHash .\SHA256SUMS.txt -Algorithm SHA256).Hash
```

Compare the result with the SHA-256 for `SHA256SUMS.txt` printed in the release notes. Ignore letter case. **Stop if the values differ.**

### Run the installer

The following block checks the installer against the verified checksum file before running it. If `python.exe` points to another version, add `-Python 'C:\Python313\python.exe'` to the installer command, using your interpreter's actual path.

```powershell
$hash = (Get-FileHash .\Install-SageMath.ps1 -Algorithm SHA256 -ErrorAction Stop).Hash
if ((Get-Content .\SHA256SUMS.txt -ErrorAction Stop) -contains "$hash  Install-SageMath.ps1") {
    .\Install-SageMath.ps1 -Destination D:\SageInstall -Jobs 3
} else {
    throw 'Installer checksum mismatch'
}
```

On success, the installer prints the path to `sage.exe`. For 11.0, the example above creates `D:\SageInstall\SageMath-11.0-win64`. To relocate Sage, close Sage and Jupyter, then move the entire folder.

## First calculation

Open PowerShell in the folder containing `sage.exe`. These commands check the version, add two exact fractions, and evaluate a definite integral. The output shown is for SageMath 11.0.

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

| Task | PowerShell command |
| --- | --- |
| Start the interactive shell | `.\sage.exe` |
| Run a Sage script | `.\sage.exe .\example.sage` |
| Open [the example notebook](windows/SageMath-Windows.ipynb) in JupyterLab | `.\sage.exe -n jupyterlab`, then select `SageMath-Windows.ipynb` and the SageMath kernel |
| Use the bundled Python interpreter | `.\sage.exe --python -c "from sage.all import QQ; print(QQ(1)/3)"` |

In Sage syntax, `^` means exponentiation and `1/3` stays exact. With `--python`, use Python syntax such as `**` and `QQ(1)/3`.

## Build from source

Use either method below to recompile every Sage extension. Start with the [installation prerequisites](#requirements) and a fresh `D:\SageBuild` directory.

The 11.0 build uses a prebuilt toolchain and [a third-party 11.0.rc0 environment](windows/prepare_runtime.py) to bootstrap the build. It applies [Windows compiler fixes](ci/compiler/fixes/), then checks the installed extensions against the new build report, including each file's SHA-256.

<details>
<summary><strong>Build a specific release from its source archive</strong></summary>

Download `SageMath-<version>-windows-source.7z` from the [release assets](https://github.com/DDEEII/sagemath-windows-native/releases). Verify the [checksum file](#verify-the-download) and compare the archive's SHA-256 with its entry in that file. Extract the archive with 7-Zip so that `D:\SageBuild\sage` and `D:\SageBuild\port` are siblings. The patches are already applied.

```powershell
Set-Location D:\SageBuild -ErrorAction Stop
python -m venv build-python
if ($LASTEXITCODE) { throw 'Could not create the build environment' }
$py = '.\build-python\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r .\port\ci\requirements.txt
if ($LASTEXITCODE) { throw 'Could not install build dependencies' }
& $py -B -X utf8 .\port\ci\build.py --root D:\SageBuild --jobs 3
if ($LASTEXITCODE) { throw 'Build or tests failed' }
```

GitHub's automatic source ZIP and tarball contain only this port repository. Tags ending in `-windows-source` are source previews and carry no Windows runtime test result.

</details>

<details>
<summary><strong>Build the reviewed upstream version from Git</strong></summary>

Use a clean checkout. The preparation step checks the upstream tag against [the pinned commit](ci/baseline.json), applies the [patch series](patches/series.json), and verifies that the combined patch reproduces the same source tree.

```powershell
git clone https://github.com/DDEEII/sagemath-windows-native.git D:\SagePort
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location D:\SagePort -ErrorAction Stop
python -m venv .venv
if ($LASTEXITCODE) { throw 'Could not create the build environment' }
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r .\ci\requirements.txt
if ($LASTEXITCODE) { throw 'Could not install build dependencies' }
& $py -B -X utf8 .\ci\upstream.py --mode check
if ($LASTEXITCODE) { throw 'Upstream check failed' }
$base = Get-Content .\ci\baseline.json -Raw | ConvertFrom-Json
& $py -B -X utf8 .\ci\prepare.py --root D:\SageBuild --version $base.version --commit $base.commit
if ($LASTEXITCODE) { throw 'Source preparation failed' }
& $py -B -X utf8 .\ci\build.py --root D:\SageBuild --jobs 3
if ($LASTEXITCODE) { throw 'Build or tests failed' }
```

</details>

Both methods produce `D:\SageBuild\SageMath-<version>-win64\sage.exe`. Follow [First calculation](#first-calculation) to try the build.

## Compatibility and test coverage

The [11.0 release build](https://github.com/DDEEII/sagemath-windows-native/actions/runs/52346408005) compiled and imported **all 575 Sage extensions**. All nine runtime stages passed, including 32 regression checks, 16 mathematical and integration checks, a DLL audit, and selected upstream doctests. These checks cover only part of SageMath's upstream test suite.

- NumPy on MinGW-w64 is experimental and may crash. Save work frequently.
- Parallel workers start as new processes. Interrupts and timeouts can behave differently from Unix.
- Dense integer matrix operations requested through LinBox use FLINT. Singular's task queue runs serially.
- Some optional packages, datasets, and development headers are absent. Wheels built for standard Windows CPython may be incompatible with the bundled interpreter.

See the [Windows usage guide](windows/README.zh-CN.md) and [build notes](windows/README.md) for details in Chinese.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The installer says the template is unconfigured | Get the script attached to the extension release. |
| The installer rejects the destination | Use an empty directory and check every parent folder for non-ASCII characters. Use a fresh directory for retries. |
| A build or runtime check fails | Look under `reports\` in the build directory. Start with `extensions.json`, `dependencies.json`, or `tests\summary.json` and the log for the failed stage. |

## Release process

[GitHub Actions](.github/workflows/windows.yml) checks for stable Sage tags daily at 03:17 UTC. It replays patches, compares extension and dependency changes, builds on Windows x64, and runs tests before publishing an extension release. A rewritten tag, a version outside the reviewed range, a patch conflict, an unresolved new requirement, or a failed test stops publication.

Each release includes `provenance.json` for the source revisions, `build-reports.zip` for the checks, and `SHA256SUMS.txt` for the assets. Maintainers review changes to the [baseline](ci/baseline.json) and dependency locks manually. See the [maintenance guide](docs/maintenance.md) (in Chinese) for workflow modes and recovery steps.

## Contributing

[Report a bug](https://github.com/DDEEII/sagemath-windows-native/issues) with the release tag, Windows version, smallest failing example, and relevant log excerpt. Remove personal paths and credentials. For a pull request, include a regression test and run `python -m unittest discover -s tests -v` from the repository root with the [build dependencies](ci/requirements.txt) installed.

## License and credits

This port is distributed under the [GNU GPL v3](LICENSE). It builds on [SageMath](COPYING.txt) and the [SageMath Windows build project](https://github.com/liyiliuxingyu/sagemath-windows-build) ([MIT license](windows/PORT-LICENSE.txt)). Third-party components retain their own licenses. The complete runtime is assembled locally while redistribution terms for some dependencies remain under review. See [third-party notices and source information](THIRD_PARTY.md).
