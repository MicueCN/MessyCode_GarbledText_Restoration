param(
    [string]$IsccPath,
    [switch]$SkipInstaller
)
$ErrorActionPreference = 'Stop'
$previousReleasePath = $env:PYTHONPATH
$previousReleaseCache = $env:PYTHONPYCACHEPREFIX
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
    $env:PYTHONPYCACHEPREFIX = Join-Path $PSScriptRoot '.build\pycache'
    $releaseVersion = (& python -c "from app_config import VERSION; print(VERSION)").Trim()
    if ($LASTEXITCODE -ne 0 -or $releaseVersion -notmatch '^\d+\.\d+\.\d+$') { throw '无法读取版本号。' }
    $releaseOutput = Join-Path $PSScriptRoot "release\$releaseVersion"
    New-Item -ItemType Directory -Path $releaseOutput -Force | Out-Null
    python -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw '测试未通过，停止发布。' }
    python packaging/prepare_release.py
    if ($LASTEXITCODE -ne 0) { throw '发布资源生成失败。' }
    python -m PyInstaller --noconfirm --workpath '.build/work' --distpath '.build/dist' 'packaging/app.spec'
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败。' }
    $releaseApp = Join-Path $PSScriptRoot '.build\dist\乱码修复工具'
    Copy-Item -LiteralPath '.build\licenses' -Destination $releaseApp -Recurse -Force
    Copy-Item -LiteralPath 'docs\使用说明.md' -Destination $releaseApp -Force
    $releaseCli = Join-Path $releaseApp '乱码修复工具-cli.exe'
    & $releaseCli --version
    if ($LASTEXITCODE -ne 0) { throw '打包版本检查失败。' }
    & $releaseCli --self-check-drop (Join-Path $PSScriptRoot 'src')
    if ($LASTEXITCODE -ne 0) { throw '打包后文件夹拖放自检失败。' }
    & $releaseCli --self-check-drop (Join-Path $PSScriptRoot 'src\乱码修复工具.py')
    if ($LASTEXITCODE -ne 0) { throw '打包后单文件拖放自检失败。' }
    python packaging/verify_release.py $releaseApp
    if ($LASTEXITCODE -ne 0) { throw '实际运行包修复与撤销验收失败。' }
    if (-not $SkipInstaller) {
        if (-not $IsccPath) {
            $releaseCompilerCandidates = @(
                (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
                (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
            )
            $releaseCompilerCandidates += @(Get-ChildItem -LiteralPath '.build/tools' -Filter 'ISCC.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName)
            $IsccPath = $releaseCompilerCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
        }
        if (-not $IsccPath -or -not (Test-Path -LiteralPath $IsccPath)) { throw '缺少 Inno Setup 编译器，请使用 -IsccPath 指定 ISCC.exe。' }
        & $IsccPath "/DAppVersion=$releaseVersion" "/DSourceDir=$releaseApp" "/DOutputDir=$releaseOutput" (Join-Path $PSScriptRoot 'packaging\installer.iss')
        if ($LASTEXITCODE -ne 0) { throw '安装包编译失败。' }
    }
    python packaging/finish_release.py
    if ($LASTEXITCODE -ne 0) { throw '发布包整理失败。' }
    Get-ChildItem -LiteralPath $releaseOutput -File | Select-Object Name,Length
}
finally {
    $env:PYTHONPATH = $previousReleasePath
    $env:PYTHONPYCACHEPREFIX = $previousReleaseCache
    Pop-Location
}
