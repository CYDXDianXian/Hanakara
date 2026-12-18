# 打包成 Windows 可执行程序（运行时全部内嵌）
#
#   .\build.ps1              目录版：dist\Hanakara\Hanakara.exe（启动快）
#   .\build.ps1 -OneFile    单文件：dist\Hanakara.exe（启动慢 3–8 秒）

param(
    [switch]$OneFile,
    [string]$Name = "Hanakara"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# PyInstaller 会重建 dist\<Name>，旧版本的 data 先挪出来，构建完再放回去
$distDir = "dist\$Name"
$keep = Join-Path $PSScriptRoot "dist\.data-keep"
$dataDir = Join-Path $PSScriptRoot "$distDir\data"
if (Test-Path $keep) {
    # 上次构建中途失败会留下这个目录，里面可能有工程数据；绝不自动删除
    throw "发现上次构建留下的 $keep，请先手动确认里面的 /projects 是否完整，再把它移回 $dataDir"
}
if (Test-Path $dataDir) {
    if (Get-Process -Name $Name -ErrorAction SilentlyContinue) {
        throw "先关闭 $Name 再打包：数据目录被占用时移动会损坏工程"
    }
    # 同一卷上重命名是原子操作；失败时不会留下搬了一半的数据
    try {
        [System.IO.Directory]::Move($dataDir, $keep)
    } catch {
        throw "暂存数据目录失败（文件被占用？）：$($_.Exception.Message)"
    }
    Write-Host "已暂存旧数据目录：$keep" -ForegroundColor Yellow
}

# PyInstaller 会自己重建 dist\<Name>；tools 从 Program Files 复制过来会带只读属性，
# 清掉只读，避免 COLLECT 阶段删不掉旧文件（PermissionError）
if (Test-Path $distDir) {
    Get-ChildItem $distDir -Recurse -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Attributes -band [System.IO.FileAttributes]::ReadOnly } |
        ForEach-Object { $_.Attributes = $_.Attributes -bxor [System.IO.FileAttributes]::ReadOnly }
}

$argsList = @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean",
    "--windowed",
    "--name", $Name,
    "--icon", "resources\icon.ico",
    "--add-data", "resources;resources",
    "--paths", ".",
    "--hidden-import", "opencc",
    "--collect-data", "opencc",
    "--exclude-module", "tkinter",
    "--exclude-module", "unittest",
    "--exclude-module", "pydoc",
    "--exclude-module", "yt_dlp"
)
if ($OneFile) { $argsList += "--onefile" }
$argsList += "main.py"

Write-Host "PyInstaller $($argsList -join ' ')" -ForegroundColor Cyan
$prev = $ErrorActionPreference
$ErrorActionPreference = "Continue"   # PyInstaller 往 stderr 写 INFO，避免 PS 当成终止错误
try {
    python @argsList
} finally {
    $ErrorActionPreference = $prev
}
if ($LASTEXITCODE -ne 0) { throw "打包失败" }

if (Test-Path $keep) {
    New-Item -ItemType Directory -Force -Path $distDir | Out-Null
    if (Test-Path $dataDir) {
        throw "构建后 $dataDir 已存在，未覆盖；请手动把 $keep 合并回去"
    }
    [System.IO.Directory]::Move($keep, $dataDir)
    Write-Host "旧数据已放回：$dataDir（首次启动会复制到用户数据目录）" -ForegroundColor Yellow
}

# ⑤ 应用模板需要的外部工具：aegisub-cli + automation 脚本，直接放进绿色目录
$toolsSrc = Join-Path $PSScriptRoot "tools"
$toolsDst = if ($OneFile) { Join-Path $PSScriptRoot "dist\tools" } else { Join-Path $PSScriptRoot "$distDir\tools" }
if (-not (Test-Path $toolsSrc)) { throw "缺少 tools 目录：$toolsSrc" }
if (Test-Path $toolsDst) { Remove-Item -Recurse -Force $toolsDst }
Copy-Item -Recurse -Force $toolsSrc $toolsDst
# 复制自 Program Files 的脚本可能带只读位，下次构建会删不掉
Get-ChildItem $toolsDst -Recurse -File -Force | ForEach-Object {
    if ($_.Attributes -band [System.IO.FileAttributes]::ReadOnly) {
        $_.Attributes = $_.Attributes -bxor [System.IO.FileAttributes]::ReadOnly
    }
}
Write-Host "工具已随包：$toolsDst" -ForegroundColor Yellow

if ($OneFile) {
    $exe = "dist\$Name.exe"
} else {
    $exe = "dist\$Name\$Name.exe"
}
Write-Host "完成：$exe" -ForegroundColor Green
Write-Host "自检：& '$exe' --self-test" -ForegroundColor DarkGray
