# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    量股化金 · 交接包一键生成脚本（Windows）

.DESCRIPTION
    在【本项目所在机器】上执行一次，生成可发给服务器复现的交接包：
      - lghj-python/           源码（排除 __pycache__ / 日志）
      - lghj-dump.sql          数据库一致性导出（含全部表与数据；
                               user_model_config 的明文 API Key 数据会被剔除，表结构保留）
      - 依赖清单-verified.txt  实测精确版本（全钉版本快照，与项目主清单对应）
      - 交接-HANDOVER.md       改动范围 / 依赖 / 配置项 / 验收 / 已知缺陷
      - 打包清单-MANIFEST.txt  文件数与校验和
      - SHA256SUMS.txt         完整性校验
    最后压缩为 <目标目录>\lghj-handover-<日期>.zip

    不修改项目内任何文件，全部产物输出到 -OutDir（默认 E:\lghj-handover）。

.PARAMETER OutDir
    产物输出目录。请用【纯英文、无空格】路径（脚本会自动校验），
    因为其中会尝试调用 mysqldump，而 MySQL 工具链对非 ASCII 路径不稳定。

.PARAMETER SkipDbDump
    跳过 mysqldump（例如你想直接拷 mysql8-data 目录）。

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\打包交接包-build-handover.ps1
#>
[CmdletBinding()]
param(
    [string]$OutDir = 'E:\lghj-handover',
    [string]$MySqlExe,
    [string]$MySqlDumpExe,
    [string]$DbUser = 'root',
    [string]$DbPassword = '123456',
    [string]$DbName = 'lghj',
    [switch]$SkipDbDump,
    [switch]$SkipZip
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# ---------- 定位项目根（脚本所在目录） ----------
$ProjectRoot = $PSScriptRoot
$SrcPython   = Join-Path $ProjectRoot 'lghj-python'
$SrcEnv      = Join-Path $ProjectRoot 'env'

function Write-Step([string]$Text) { Write-Host "`n=== $Text ===" -ForegroundColor Cyan }
function Write-Ok([string]$Text)   { Write-Host "  [OK] $Text" -ForegroundColor Green }
function Write-Warn2([string]$Text){ Write-Host "  [警告] $Text" -ForegroundColor Yellow }
function Write-Fail([string]$Text) { Write-Host "  [失败] $Text" -ForegroundColor Red }

function Remove-ModelConfigData([string]$DumpPath) {
    # user_model_config.api_key 存的是用户自配模型的明文 Key，不能随整库导出外发。
    # mysqldump 会把字符串里的换行转义成 \n，所以「; + 行尾」只会出现在语句结束处，
    # 跨行的多值 INSERT 也能整段命中；表结构（CREATE TABLE）原样保留。
    $text = [System.IO.File]::ReadAllText($DumpPath, [System.Text.Encoding]::UTF8)
    $pattern = '(?ms)^INSERT INTO `user_model_config` VALUES .*?;\r?$'
    $hits = [regex]::Matches($text, $pattern)
    if ($hits.Count -gt 0) {
        $text = [regex]::Replace($text, $pattern, '')
        [System.IO.File]::WriteAllText($DumpPath, $text, (New-Object System.Text.UTF8Encoding($false)))
    }
    return $hits.Count
}

# ---------- 0. 前置校验 ----------
Write-Step '0. 前置校验'

if (-not (Test-Path $SrcPython)) {
    Write-Fail "找不到源码目录：$SrcPython"
    Write-Host '  请把本脚本放在项目根目录（与 lghj-python\ 同级）后再执行。'
    exit 1
}

if ($OutDir -match '[^\x20-\x7E]') {
    Write-Fail "输出目录含非 ASCII 字符：$OutDir"
    Write-Host '  MySQL 工具链不支持中文路径，请改用纯英文路径，例如 E:\lghj-handover'
    exit 1
}

# 源码文件数下限（打包完整性自检）。不写死精确值：写死会随开发过期（与 生成交付包-build-deliver.ps1 一致）
$minPy = 150

Write-Ok "项目根：$ProjectRoot"
Write-Ok "输出目录：$OutDir"

# ---------- 1. 准备输出目录 ----------
Write-Step '1. 准备输出目录'
if (Test-Path $OutDir) {
    Write-Warn2 "输出目录已存在，将清空：$OutDir"
    Remove-Item $OutDir -Recurse -Force
}
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
$Stage = Join-Path $OutDir 'lghj-python'
Write-Ok "已创建 $OutDir"

# ---------- 2. 复制源码 ----------
Write-Step '2. 复制源码（排除 __pycache__ / .pyc / 运行日志）'
$null = New-Item -ItemType Directory -Path $Stage -Force
robocopy $SrcPython $Stage /E /XD __pycache__ .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Fail "robocopy 失败（代码 $LASTEXITCODE）"; exit 1 }

# 单独补回 .streamlit 主题配置（运行必需）与 .nicegui 不要（运行时产物）
$stCfg = Join-Path $SrcPython 'streamlit-web\.streamlit'
if (Test-Path $stCfg) {
    $stDst = Join-Path $Stage 'streamlit-web\.streamlit'
    if (Test-Path $stDst) { Remove-Item $stDst -Recurse -Force }
    Copy-Item $stCfg $stDst -Recurse -Force
    Write-Ok '已补回 streamlit-web\.streamlit\config.toml'
}

# 移除运行时产物（.nicegui 里存着明文 token，绝不能进交接包）
$niceguiStore = Join-Path $Stage 'agent-web\.nicegui'
if (Test-Path $niceguiStore) {
    Remove-Item $niceguiStore -Recurse -Force
    Write-Ok '已移除 agent-web\.nicegui（内含明文 token，不应外发）'
}

$pyFiles = Get-ChildItem $Stage -Recurse -File -Filter *.py
if ($pyFiles.Count -lt $minPy) { Write-Warn2 ("源码 Python 文件仅 {0} 个（应不少于 {1}），请确认打包是否完整" -f $pyFiles.Count, $minPy) }
Write-Ok ("源码 Python 文件：{0} 个" -f $pyFiles.Count)
$dup = Get-ChildItem $Stage -Recurse -Directory -Filter '__pycache__'
if ($dup.Count -gt 0) { Write-Warn2 ("仍残留 {0} 个 __pycache__ 目录（robocopy 已排除，一般不会出现）" -f $dup.Count) } else { Write-Ok '__pycache__ 已清理干净' }

# 关键数据自检
$ckpt = Join-Path $Stage 'prediction-server\model\checkpoints\lstm_30d.pt'
if (Test-Path $ckpt) { Write-Ok ("模型权重：lstm_30d.pt（{0:N0} KB）" -f ((Get-Item $ckpt).Length/1KB)) } else { Write-Warn2 '模型权重缺失！lstm_30d.pt 不在源码目录中' }
$csvs = Get-ChildItem (Join-Path $Stage 'prediction-server\data\cache') -Filter *.csv -ErrorAction SilentlyContinue
Write-Ok ("行情缓存 CSV：{0} 个" -f $csvs.Count)

# 日志文件不应入包
$logs = Get-ChildItem $Stage -Recurse -File -Include *.log -ErrorAction SilentlyContinue
if ($logs.Count -gt 0) {
    $logs | Remove-Item -Force
    Write-Ok ("已移除 {0} 个 .log 文件" -f $logs.Count)
}

# ---------- 3. 生成精确依赖清单 ----------
Write-Step '3. 生成依赖清单-verified.txt（实测版本）'
$req = @'
# ============================================================================
# 依赖清单-verified.txt —— 实测可用版本（2026-12-09 核对，与 env/venv-虚拟环境 pip list 一致）
# 用途：服务器 / 新机器复现本工程时安装这些包
# 运行环境基准：Python 3.13.14 / Windows 64 位
#
# 说明：本清单是全钉版本的快照，与项目主清单 lghj-python/依赖清单-requirements.txt 对应
#    （主清单 litellm / torch 未钉版本，其余一致）；改动依赖时两处一起改。
#    mcp 是 litellm 带工具调用的必需依赖，缺它所有 AI 真调一律 ModuleNotFoundError。
#
# 安装：
#   python -m pip install -r 依赖清单-verified.txt
# ============================================================================

# ---- Web / 后端框架 ----
fastapi==0.142.2
uvicorn==0.54.0
pydantic==2.13.5
pydantic-settings==2.15.0
python-multipart==0.0.32

# ---- 数据库 / 缓存 ----
SQLAlchemy==2.1.2
PyMySQL==1.2.3
cryptography==50.0.2
redis==8.1.0

# ---- HTTP / 认证 / 配置 ----
httpx==0.28.1
PyJWT==2.15.1
PyYAML==6.0.3

# ---- 数据处理 ----
pandas==3.0.6
numpy==2.5.3
openpyxl==3.1.5

# ---- 行情采集（prediction-server） ----
akshare==1.19.1

# ---- 深度学习（prediction-server，CPU 版即可） ----
torch==2.14.1

# ---- 前端 ----
streamlit==1.64.0
nicegui==3.17.1

# ---- AI（ai-agent-server） ----
litellm==1.103.2
mcp==2.3.0

# ---- 测试 ----
pytest==9.1.1
'@
$reqPath = Join-Path $OutDir '依赖清单-verified.txt'
[System.IO.File]::WriteAllText($reqPath, $req, (New-Object System.Text.UTF8Encoding($true)))
Write-Ok "已生成 $reqPath"

# ---------- 4. 数据库导出 ----------
Write-Step '4. 导出数据库（mysqldump）'
if ($SkipDbDump) {
    Write-Warn2 '已按 -SkipDbDump 跳过数据库导出'
} else {
    if (-not $MySqlDumpExe) {
        $cand = Join-Path $SrcEnv 'db-mysql8\bin\mysqldump.exe'
        if (Test-Path $cand) { $MySqlDumpExe = $cand }
    }
    if (-not $MySqlDumpExe -or -not (Test-Path $MySqlDumpExe)) {
        Write-Warn2 '找不到 mysqldump.exe，跳过数据库导出'
        Write-Host '  可手动执行（输出到交接包目录）：'
        Write-Host ("  mysqldump --host=127.0.0.1 --user={0} --password=*** --default-character-set=utf8mb4 --routines --single-transaction --databases {1} > `"{2}`"" -f $DbUser, $DbName, (Join-Path $OutDir 'lghj-dump.sql'))
    } else {
        $dumpPath = Join-Path $OutDir 'lghj-dump.sql'
        $args = @(
            "--host=127.0.0.1", "--port=3306", "--user=$DbUser", "--password=$DbPassword",
            '--default-character-set=utf8mb4', '--routines', '--single-transaction',
            '--databases', $DbName, '--result-file=' + $dumpPath
        )
        & $MySqlDumpExe @args 2>&1 | Where-Object { $_ -notmatch 'Warning.*password' } | ForEach-Object { Write-Host "    $_" }
        if ((Test-Path $dumpPath) -and ((Get-Item $dumpPath).Length -gt 1KB)) {
            # 明文 API Key 不进交接包（表结构保留，接手方重新导入 key 即可）
            $hits = Remove-ModelConfigData $dumpPath
            if ($hits -gt 0) {
                Write-Ok ("已剔除 user_model_config 的 {0} 段明文 API Key 数据（表结构保留）" -f $hits)
            } else {
                Write-Ok 'lghj-dump.sql 中无 user_model_config 数据，无需剔除'
            }
            Write-Ok ("数据库已导出：lghj-dump.sql（{0:N1} MB）" -f ((Get-Item $dumpPath).Length/1MB))
        } else {
            Write-Fail 'mysqldump 未产生有效文件（检查 MySQL 是否在运行、密码是否正确）'
        }
    }
}

# ---------- 5. 复制交接文档 ----------
Write-Step '5. 复制交接文档'
$handover = Join-Path $ProjectRoot '交接-HANDOVER.md'
if (Test-Path $handover) {
    Copy-Item $handover (Join-Path $OutDir '交接-HANDOVER.md') -Force
    Write-Ok '已放入 交接-HANDOVER.md'
} else {
    Write-Warn2 '项目根没有 交接-HANDOVER.md，跳过（建议补上）'
}

# 附带原始 SQL 建表脚本说明（源码里已有，这里仅确认）
$sqlDir = Join-Path $Stage 'sql'
if (Test-Path $sqlDir) {
    Write-Ok ("建表脚本已在包内：sql\（{0} 个 .sql）" -f (Get-ChildItem $sqlDir -Filter *.sql).Count)
}

# ---------- 6. 生成清单与校验和 ----------
Write-Step '6. 生成打包清单与 SHA256 校验和'
$allFiles = Get-ChildItem $OutDir -Recurse -File | Where-Object { $_.Name -notin @('打包清单-MANIFEST.txt','SHA256SUMS.txt') }
$totalBytes = ($allFiles | Measure-Object Length -Sum).Sum
$manifest = @()
$manifest += "# 交接包清单 MANIFEST"
$manifest += "# 生成时间: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$manifest += "# 源项目: $ProjectRoot"
$manifest += "# 文件总数: $($allFiles.Count)"
$manifest += "# 总大小: $([math]::Round($totalBytes/1MB,2)) MB"
$manifest += '#'
$manifest += '# 顶层结构:'
foreach ($d in Get-ChildItem $OutDir -Force | Sort-Object Name) {
    $tag = if ($d.PSIsContainer) { 'DIR ' } else { 'FILE' }
    $sz = if ($d.PSIsContainer) { (Get-ChildItem $d.FullName -Recurse -File | Measure-Object Length -Sum).Sum } else { $d.Length }
    $manifest += ('#   {0} {1,-28} {2,10:N1} KB' -f $tag, $d.Name, ($sz/1KB))
}
$manifest += '#'
$manifest += '# 详细文件列表（相对路径<TAB>字节数）:'
$manifest += ($allFiles | ForEach-Object { '{0}`t{1}' -f $_.FullName.Replace($OutDir+'\',''), $_.Length } | Sort-Object)
$manPath = Join-Path $OutDir '打包清单-MANIFEST.txt'
[System.IO.File]::WriteAllLines($manPath, $manifest, (New-Object System.Text.UTF8Encoding($true)))
Write-Ok "已生成 打包清单-MANIFEST.txt（$($allFiles.Count) 个文件，$([math]::Round($totalBytes/1MB,2)) MB）"

$sha = $allFiles | Get-FileHash -Algorithm SHA256 | ForEach-Object { '{0}  {1}' -f $_.Hash.ToLower(), $_.Path.Replace($OutDir+'\','') }
$shaPath = Join-Path $OutDir 'SHA256SUMS.txt'
[System.IO.File]::WriteAllLines($shaPath, $sha, (New-Object System.Text.UTF8Encoding($false)))
Write-Ok '已生成 SHA256SUMS.txt（服务器上可用 Get-FileHash 核对）'

# ---------- 7. 压缩 ----------
if (-not $SkipZip) {
    Write-Step '7. 压缩为 zip'
    $zip = Join-Path (Split-Path $OutDir -Parent) ("lghj-handover-{0}.zip" -f (Get-Date -Format 'yyyyMMdd-HHmm'))
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path (Join-Path $OutDir '*') -DestinationPath $zip -CompressionLevel Optimal
    Write-Ok ("已生成：" + $zip)
    Write-Ok ("大小：{0:N1} MB" -f ((Get-Item $zip).Length/1MB))
}

# ---------- 8. 汇总 ----------
Write-Step '完成 · 交接包内容'
Get-ChildItem $OutDir -Force | Sort-Object Name | ForEach-Object {
    if ($_.PSIsContainer) {
        $s = Get-ChildItem $_.FullName -Recurse -File | Measure-Object Length -Sum
        Write-Host ("  [DIR ] {0,-28} {1,10:N1} MB  ({2} files)" -f $_.Name, ($s.Sum/1MB), $s.Count)
    } else {
        Write-Host ("  [FILE] {0,-28} {1,10:N1} KB" -f $_.Name, ($_.Length/1KB))
    }
}

Write-Host @'

────────────────────────────────────────────────────────────
发给服务器的东西 = 上面这个 zip（或整个输出目录）

服务器上的操作顺序：
  1. 解压到纯英文路径，例如 D:\lghj-project\
  2. 装 Python 3.13 → 建 venv → pip install -r 依赖清单-verified.txt
  3. 装 MySQL 8.0.42 + Redis 5.0.14（Redis 必须用 db 8）
  4. 导入 lghj-dump.sql
  5. 设系统环境变量 DEEPSEEK_API_KEY、LGHJ_INTERNAL_API_TOKEN
  6. 按 交接-HANDOVER.md 第 6 节顺序启动（8080 必须 --workers 1）
  7. 跑第 6.3 节验收命令

详细说明见包内 交接-HANDOVER.md
────────────────────────────────────────────────────────────
'@ -ForegroundColor Gray
