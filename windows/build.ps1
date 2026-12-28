# Build all launchers in this source directory. The runtime is read-only.
# Use a system Python with pefile and the UCRT64 GCC + binutils toolchain.
param(
    [string]$Compiler = "gcc.exe",
    [Parameter(Mandatory=$true)][string]$Runtime,
    [string]$Python = "python.exe"
)
$ErrorActionPreference = "Stop"
$Runtime = (Resolve-Path -LiteralPath $Runtime).Path
$Python = (Get-Command $Python -CommandType Application | Select-Object -First 1).Source
$Compiler = (Get-Command $Compiler -CommandType Application | Select-Object -First 1).Source
$ToolDirectory = Split-Path -Parent $Compiler
$Windres = Join-Path $ToolDirectory "windres.exe"
$OriginalPath = $env:Path
$Options = @("-std=c17", "-Os", "-municode", "-mconsole", "-static", "-Wall", "-Wextra", "-Werror", "-Wl,--no-insert-timestamp", "-s")
Push-Location -LiteralPath $PSScriptRoot
try {
    & $Python -B gap_manifest.py (Join-Path $Runtime "bin\gap-real.exe") gap-real.exe
    if ($LASTEXITCODE -ne 0) { throw "Could not prepare GAP kernel ($LASTEXITCODE)" }
    $env:Path = "$ToolDirectory;$OriginalPath"
    foreach ($Name in @("sage", "gap")) {
        & $Compiler @Options -o "$Name.exe" "$Name.c"
        if ($LASTEXITCODE -ne 0) { throw "$Name compilation failed ($LASTEXITCODE)" }
    }
    & $Windres -i utf8.rc -o utf8.o
    if ($LASTEXITCODE -ne 0) { throw "Manifest compilation failed ($LASTEXITCODE)" }
    & $Compiler @Options "-Wl,--stack,4194304" -o python-utf8.exe python-utf8.c utf8.o (Join-Path $Runtime "bin\libpython3.14.dll")
    if ($LASTEXITCODE -ne 0) { throw "Python entry point compilation failed ($LASTEXITCODE)" }
    Get-FileHash -LiteralPath @("sage.exe","gap.exe","gap-real.exe","python-utf8.exe","kernel-info.g") -Algorithm SHA256
}
finally {
    $env:Path = $OriginalPath
    Pop-Location
}
