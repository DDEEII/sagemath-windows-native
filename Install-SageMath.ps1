#Requires -Version 5.1
<#
.SYNOPSIS
Install one pinned SageMath release into a fresh Windows build directory.
.DESCRIPTION
Use the copy attached to the GitHub release. Verify this script before
running it. Requires 64-bit Windows, Python 3.12 or 3.13, Git, 7-Zip and curl.exe.
Choose a short ASCII destination, including all parent directories.
The source distribution builds external components locally and downloads
locked dependencies. Precompiled Sage extensions come from the same release.
.EXAMPLE
.\Install-SageMath.ps1 -Destination D:\SageBuild -Python C:\Python313\python.exe -Jobs 4
#>
[CmdletBinding()]
param(
    [Alias('Root', 'Path')]
    [string]$Destination,
    [Alias('PythonPath')]
    [string]$Python = 'python.exe',
    [ValidateRange(1, 32)]
    [int]$Jobs = 4
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Version = '@VERSION@'
$Repository = '@REPOSITORY@'
$SourceHash = '@SOURCE_SHA256@'
$ExtensionsHash = '@EXTENSIONS_SHA256@'
if ($Version -cnotmatch '^[0-9]+\.[0-9]+(?:\.[0-9]+)?$' -or
    $Repository -cnotmatch '^[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*$' -or
    $SourceHash -notmatch '^[a-fA-F0-9]{64}$' -or $ExtensionsHash -notmatch '^[a-fA-F0-9]{64}$') {
    throw 'Use the installer attached to a published release. This template is not configured.'
}
if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitOperatingSystem) {
    throw 'This installer requires 64-bit Windows.'
}
if (-not $Destination) {
    $Destination = Join-Path (Get-Location).Path "SageMath-$Version-build"
}
$Root = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
if ($Root -cmatch '[^\x00-\x7F]') {
    throw 'Use an ASCII build path such as -Destination D:\SageBuild. The native tools require it.'
}
if (Test-Path -LiteralPath $Root) {
    if (-not (Test-Path -LiteralPath $Root -PathType Container) -or
        (Get-ChildItem -LiteralPath $Root -Force | Select-Object -First 1)) {
        throw "Use a new or empty destination directory. Existing files at $Root will be preserved."
    }
}

function Find-SageArchiver {
    foreach ($name in '7z.exe', '7zz.exe', '7za.exe') {
        $command = Get-Command -Name $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command) { return $command.Source }
    }
    $folders = @((Join-Path $env:ProgramFiles '7-Zip'))
    foreach ($key in 'HKLM:\SOFTWARE\7-Zip', 'HKCU:\SOFTWARE\7-Zip') {
        $folder = Get-ItemPropertyValue -LiteralPath $key -Name Path -ErrorAction SilentlyContinue
        if ($folder) { $folders += $folder }
    }
    foreach ($folder in $folders) {
        $candidate = Join-Path $folder '7z.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    throw 'Install 7-Zip and retry.'
}

function Get-SageReleaseFile([string]$Name) {
    $file = Join-Path $Download $Name
    Write-Host "Downloading $Name"
    & $Curl --fail --show-error --location --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 30 --output $file "$BaseUrl/$Name"
    if ($LASTEXITCODE -ne 0) { throw "Download failed for $Name" }
}

function Get-SageFileDigest([string]$Path) {
    $algorithm = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($Path)
    try {
        return ([BitConverter]::ToString($algorithm.ComputeHash($stream))).Replace('-', '')
    }
    finally {
        $stream.Dispose()
        $algorithm.Dispose()
    }
}

$PythonExe = (Get-Command -Name $Python -CommandType Application | Select-Object -First 1).Source
$Curl = (Get-Command -Name 'curl.exe' -CommandType Application | Select-Object -First 1).Source
$null = Get-Command -Name 'git.exe' -CommandType Application
$SevenZip = Find-SageArchiver
& $PythonExe -I -B -c 'import sys; sys.exit(0 if (3, 12) <= sys.version_info < (3, 14) and sys.maxsize > 2**32 else 1)'
if ($LASTEXITCODE -ne 0) { throw 'Select a 64-bit Python 3.12 or 3.13 using -Python.' }

$BaseUrl = "https://github.com/$Repository/releases/download/v$Version-win64-extensions"
$Download = Join-Path $Root 'downloads'
[void][System.IO.Directory]::CreateDirectory($Download)
$SourceName = "SageMath-$Version-windows-source.7z"
$ExtensionsName = "SageMath-$Version-win64-extensions.7z"
$Pinned = [ordered]@{}
$Pinned[$SourceName] = $SourceHash
$Pinned[$ExtensionsName] = $ExtensionsHash
Get-SageReleaseFile 'SHA256SUMS.txt'
$Checksums = @{}
foreach ($line in (Get-Content -LiteralPath (Join-Path $Download 'SHA256SUMS.txt') -Encoding UTF8)) {
    if ($line -cnotmatch '^([A-Fa-f0-9]{64}) [ *](\S+)$' -or $Checksums.ContainsKey($Matches[2])) {
        throw 'Invalid or duplicate release checksum entry.'
    }
    $Checksums[$Matches[2]] = $Matches[1]
}
foreach ($name in $Pinned.Keys) {
    if ($Checksums[$name] -ne $Pinned[$name]) { throw "Unexpected release checksum for $name" }
    Get-SageReleaseFile $name
    $digest = Get-SageFileDigest (Join-Path $Download $name)
    if ($digest -ne $Pinned[$name]) { throw "SHA-256 verification failed for $name" }
}

$SourceArchive = Join-Path $Download $SourceName
$Overlay = Join-Path $Download $ExtensionsName
& $SevenZip x -t7z -bd -y "-o$Root" $SourceArchive
if ($LASTEXITCODE -ne 0) { throw 'Failed to extract the verified source package.' }
$Port = Join-Path $Root 'port'
$Builder = Join-Path $Port 'ci\build.py'
$Requirements = Join-Path $Port 'ci\requirements.txt'
$VersionFile = Join-Path $Root 'sage\VERSION.txt'
if ((Get-Content -LiteralPath $VersionFile -Raw -Encoding UTF8).Trim() -cne $Version -or
    -not (Test-Path -LiteralPath $Builder -PathType Leaf) -or
    -not (Test-Path -LiteralPath $Requirements -PathType Leaf)) {
    throw 'Incorrect release source layout or Sage version.'
}
# Isolate build dependencies from the user's Python installation.
$Venv = Join-Path $Root 'build-python'
& $PythonExe -I -B -X utf8 -m venv $Venv
if ($LASTEXITCODE -ne 0) { throw 'Could not create the build environment.' }
$HostPython = Join-Path $Venv 'Scripts\python.exe'
& $HostPython -I -B -X utf8 -m pip install --require-hashes --only-binary=:all: -r $Requirements
if ($LASTEXITCODE -ne 0) { throw 'Could not install the pinned build requirements.' }
& $HostPython -B -X utf8 $Builder --root $Root --overlay $Overlay --jobs $Jobs
if ($LASTEXITCODE -ne 0) { throw "Native installation failed. The build directory is $Root" }
$Sage = Join-Path $Root "SageMath-$Version-win64\sage.exe"
$InstalledVersion = & $Sage --version
if ($LASTEXITCODE -ne 0 -or ($InstalledVersion -join '').Trim() -cne $Version) {
    throw 'The installed Sage launcher did not report the expected version.'
}
Write-Host "SageMath $Version is ready. Launch $Sage"
