param(
    [ValidatePattern('^v\d+\.\d+\.\d+$')]
    [string]$Version = 'v0.1.0'
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Invoke-PortableBuildCommand {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Executable failed with exit code $LASTEXITCODE" }
}

function Save-PortableDependency {
    param([string]$Url, [string]$Path, [string]$Sha256)
    if (!(Test-Path -LiteralPath $Path)) {
        Invoke-PortableBuildCommand 'curl.exe' @('--fail', '--location', '--silent', '--show-error', $Url, '--output', "$Path.part")
        Move-Item -LiteralPath "$Path.part" -Destination $Path
    }
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Sha256) {
        throw "SHA-256 mismatch for $Path. Replace the cached archive with the verified download."
    }
}

$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
Invoke-PortableBuildCommand $python @('-m', 'PyInstaller', '--version')
$cache = New-Item -ItemType Directory -Force -Path 'build/portable-tools'
$ffmpegName = 'tas-ffmpeg-9.0.2-win64'
$nodeName = 'node-v24.14.0-win-x64'
$ffmpegBase = 'https://github.com/NevermindNilas/TAS-FFMPEG/releases/download/v9.0.2'
$nodeBase = 'https://nodejs.org/dist/v24.14.0'

$ffmpegZip = Join-Path $cache.FullName "$ffmpegName.zip"
$nodeZip = Join-Path $cache.FullName "$nodeName.zip"
Save-PortableDependency "$ffmpegBase/$ffmpegName.zip" $ffmpegZip '148dfe8595ebf10a217d7e56fef732bcb2fabd3e33dfc4a37accf76f864ba19b'
Save-PortableDependency "$nodeBase/$nodeName.zip" $nodeZip '313fa40c0d7b18575821de8cb17483031fe07d95de5994f6f435f3b345f85c66'
Invoke-PortableBuildCommand 'tar.exe' @('-xf', $ffmpegZip, '-C', $cache.FullName)
Invoke-PortableBuildCommand 'tar.exe' @('-xf', $nodeZip, '-C', $cache.FullName, "$nodeName/node.exe", "$nodeName/LICENSE")

Invoke-PortableBuildCommand $python @(
    '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed', '--name', 'TopicDL',
    '--specpath', 'build/portable', '--workpath', 'build/portable/work', '--distpath', 'dist/portable',
    '--collect-data', 'customtkinter', '--collect-data', 'ytmusicapi', '--collect-all', 'yt_dlp_ejs',
    '--recursive-copy-metadata', 'customtkinter', '--recursive-copy-metadata', 'ytmusicapi',
    '--recursive-copy-metadata', 'yt-dlp', '--copy-metadata', 'yt-dlp-ejs',
    '--copy-metadata', 'Pillow', '--copy-metadata', 'mutagen', '--copy-metadata', 'pyinstaller',
    '--copy-metadata', 'brotli', '--copy-metadata', 'pycryptodomex', '--copy-metadata', 'setuptools',
    'app.py'
)

$app = Get-Item -LiteralPath 'dist/portable/TopicDL'
Copy-Item -LiteralPath 'LICENSE' -Destination $app.FullName
$tools = New-Item -ItemType Directory -Force -Path (Join-Path $app.FullName 'tools')
$ffmpeg = Join-Path $cache.FullName $ffmpegName
Get-ChildItem -LiteralPath (Join-Path $ffmpeg 'bin') -File |
    Where-Object { $_.Extension -in '.exe', '.dll' } |
    Copy-Item -Destination $tools.FullName
Copy-Item -LiteralPath (Join-Path $cache.FullName "$nodeName/node.exe") -Destination $tools.FullName

$licenses = New-Item -ItemType Directory -Force -Path (Join-Path $app.FullName 'licenses')
Copy-Item -LiteralPath (Join-Path $ffmpeg 'licenses') -Destination (Join-Path $licenses.FullName 'TAS-FFmpeg') -Recurse
Copy-Item -LiteralPath (Join-Path $cache.FullName "$nodeName/LICENSE") -Destination (Join-Path $licenses.FullName 'Node.js.txt')
$pythonHome = & $python -c 'import sys; print(sys.base_prefix)'
$pythonLicense = Join-Path $pythonHome 'LICENSE.txt'
if (Test-Path -LiteralPath $pythonLicense) {
    Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $licenses.FullName 'Python.txt')
}

@"
TopicDL uses FFmpeg 9.0.2 and Node.js 24.14.0 as separate command-line programs.
See the licenses folder and Python package metadata under _internal for notices.

FFmpeg binary package and build notices:
$ffmpegBase/$ffmpegName.zip
Exact FFmpeg corresponding source:
$ffmpegBase/tas-ffmpeg-9.0.2-corresponding-source.tar.xz
Node.js source:
$nodeBase/node-v24.14.0.tar.xz
"@ | Set-Content -LiteralPath (Join-Path $app.FullName 'THIRD-PARTY.txt') -Encoding utf8

$zip = "dist/TopicDL-$Version-windows-x64.zip"
Invoke-PortableBuildCommand $python @('-m', 'zipfile', '-c', $zip, $app.FullName)
Get-Item -LiteralPath $zip | Select-Object FullName, Length
