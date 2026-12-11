# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    量股化金 · 交付包生成（按接手方要求的编号分项）

.DESCRIPTION
    在【本项目所在机器】执行一次，产出：

      <OutDir>\
        1-源码\            lghj-python 全部源码（排除 __pycache__/日志/.nicegui）
        2-数据库\
            数据库初始化-init.sql               16 张基础表（15 张原 Java 表 + user_model_config）
            智能体扩展表-agent-extension.sql     3 张 agent_* 表
            导入顺序说明.txt
        3-模型\           lstm_30d.pt
        4-行情缓存\       data\cache\*.csv
        5-交接文档\       交接-HANDOVER.md + 依赖清单-verified.txt
        打包清单-MANIFEST.txt
        SHA256SUMS.txt

    最后压缩为 <OutDir 的父目录>\lghj-deliver-<日期时间>.zip

    本脚本不修改项目内任何文件；所有产物只写到 -OutDir。

.PARAMETER OutDir
    输出目录。默认 C:\lghj-deliver（纯英文，避免任何中文路径隐患）。
    只有在使用 -WithDbDump 时才强制要求纯 ASCII —— mysqldump 对非 ASCII 路径不稳定。

.PARAMETER WithDbDump
    附加：额外用 mysqldump 导出【带数据】的整库（干净建表 SQL 本来就有，
    这个是给想一步到位拿到 5458 只股票等演示数据的场景）。
    导出后会剔除 user_model_config 表的明文 API Key 数据（表结构保留）。

.PARAMETER InitGit
    附加：在项目根执行 git init + 首次 commit（会创建 .git 目录；项目已是 git 仓库时自动跳过）。

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\生成交付包-build-deliver.ps1

.EXAMPLE
    # 要完整演示数据 + 建 git 仓库
    powershell -NoProfile -ExecutionPolicy Bypass -File .\生成交付包-build-deliver.ps1 -WithDbDump -InitGit
#>
[CmdletBinding()]
param(
    [string]$OutDir = 'C:\lghj-deliver',
    [switch]$WithDbDump,
    [switch]$InitGit
)

$ErrorActionPreference = 'Stop'

$Root     = $PSScriptRoot
$SrcPy    = Join-Path $Root 'lghj-python'
$SqlDir   = Join-Path $SrcPy 'sql'
$ModelDir = Join-Path $SrcPy 'prediction-server\model\checkpoints'
$CacheDir = Join-Path $SrcPy 'prediction-server\data\cache'
$EnvRoot  = Join-Path $Root 'env'
$Utf8Bom  = New-Object System.Text.UTF8Encoding($true)

function Step($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "  [OK] $t" -ForegroundColor Green }
function Warn($t) { Write-Host "  [注意] $t" -ForegroundColor Yellow }
function Bad($t)  { Write-Host "  [失败] $t" -ForegroundColor Red }
function HasCjk($s) { return ($s -match '[^\x20-\x7E]') }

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

# ---------- 0. 校验 ----------
Step '0. 前置校验'
if (-not (Test-Path $SrcPy)) {
    Bad "找不到 $SrcPy"
    Write-Host '  请把本脚本放在项目根目录（与 lghj-python\ 同级）后再执行。'
    exit 1
}
Ok "项目根：$Root"
Ok "输出目录：$OutDir"
if (HasCjk $OutDir) {
    Warn '输出目录含非 ASCII 字符（打包本身没问题，但若加 -WithDbDump 会改用临时目录中转）'
}

# ---------- 1. 准备目录 ----------
Step '1. 准备目录'
if (Test-Path $OutDir) {
    Remove-Item $OutDir -Recurse -Force
    Warn '已清空原有输出目录'
}
$dirs = @('1-源码', '2-数据库', '3-模型', '4-行情缓存', '5-交接文档')
foreach ($d in $dirs) { New-Item -ItemType Directory -Path (Join-Path $OutDir $d) -Force | Out-Null }
Ok ('目录结构已创建：' + ($dirs -join ' / '))

# ---------- 2. 源码 ----------
Step '2. 复制源码'
$dstSrc = Join-Path $OutDir '1-源码\lghj-python'
New-Item -ItemType Directory -Path $dstSrc -Force | Out-Null
robocopy $SrcPy $dstSrc /E /XD __pycache__ .pytest_cache .nicegui /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
# robocopy: 0=无变化 1=有复制 2=多余文件 3=1+2 均为成功；>=8 才是失败
if ($LASTEXITCODE -ge 8) { Bad "robocopy 失败，退出码 $LASTEXITCODE"; exit 1 }
Ok 'robocopy 完成'

# .streamlit 主题配置运行必需，保留
$stSrc = Join-Path $SrcPy 'streamlit-web\.streamlit'
if (Test-Path $stSrc) {
    Copy-Item $stSrc (Join-Path $dstSrc 'streamlit-web\.streamlit') -Recurse -Force
    Ok '.streamlit\config.toml 已保留（运行必需）'
}

# 剔除明文 token 与运行日志
$ng = Join-Path $dstSrc 'agent-web\.nicegui'
if (Test-Path $ng) { Remove-Item $ng -Recurse -Force; Ok '已剔除 agent-web\.nicegui（内含明文 JWT）' }
$logs = @(Get-ChildItem $dstSrc -Recurse -File -Include *.log -ErrorAction SilentlyContinue)
if ($logs.Count -gt 0) { $logs | Remove-Item -Force; Ok ("已剔除 {0} 个 .log" -f $logs.Count) }

$pyCount = @(Get-ChildItem $dstSrc -Recurse -File -Filter *.py).Count
Ok "Python 源码：$pyCount 个文件"
if ($pyCount -lt 150) { Warn "文件数偏少（预期 190 左右），请确认源码是否完整" }

# ---------- 3. 数据库 SQL ----------
Step '3. 汇总建表脚本'
$sqlOut  = Join-Path $OutDir '2-数据库'
$sqlList = @(Get-ChildItem $SqlDir -File -Filter *.sql -ErrorAction SilentlyContinue)
if ($sqlList.Count -eq 0) { Bad "在 $SqlDir 找不到 .sql 文件"; exit 1 }
foreach ($f in $sqlList) {
    Copy-Item $f.FullName (Join-Path $sqlOut $f.Name) -Force
    Ok ("{0}  ({1:N1} KB)" -f $f.Name, ($f.Length / 1KB))
}

$sqlReadme = @'
# 数据库导入顺序说明

本目录是【干净的建表脚本】：只建表 + 初始数据（admin 账号、6 个角色），不含任何测试业务数据。
适合在独立数据库 / 新服务器上从零导入。

## 先看这两条

1. **建表脚本不含 `CREATE DATABASE`，也没有 `USE`**：必须先建库，并且导入命令要带上库名
   （下面的命令已带），否则报 `ERROR 1046: No database selected`。
2. **`数据库初始化-init.sql` 每张表前都有 `DROP TABLE IF EXISTS`**（共 16 条）：
   在**已有数据的库**上整份执行会清空这 16 张表。给已有库补表时只执行需要的那一段。

## 执行顺序（不可颠倒）

```bat
:: 0) 先建库（库名要与 8080 的 LGHJ_MYSQL_DATABASE、8091 的 MYSQL_DATABASE 一致）
mysql --host=127.0.0.1 --user=root --password=123456 -e "CREATE DATABASE IF NOT EXISTS lghj CHARACTER SET utf8mb4"

:: 1) 再建 16 张基础表（15 张原 Java 表 + user_model_config）
mysql --host=127.0.0.1 --user=root --password=123456 --default-character-set=utf8mb4 lghj < 数据库初始化-init.sql

:: 2) 最后建 3 张智能体扩展表（会话 / 消息 / 知识库）
mysql --host=127.0.0.1 --user=root --password=123456 --default-character-set=utf8mb4 lghj < 智能体扩展表-agent-extension.sql
```

以上是 **cmd** 语法。PowerShell 5.1 不支持 `<`（报「< 运算符是为将来使用而保留的」），
请在 cmd 窗口执行，或在 PowerShell 里写成 `cmd /c "mysql ... < 文件"`。

若要换库名：建库时改名，并同步改环境变量 `LGHJ_MYSQL_DATABASE`（8080）与
`MYSQL_DATABASE`（8091 的历史/知识库扩展存储读的是无前缀的 `MYSQL_*`）。

## 前置要求

| 项 | 值 |
| --- | --- |
| MySQL | 8.0.x（实测 8.0.42） |
| 字符集 | utf8mb4 |
| 引擎 | InnoDB（脚本内已指定） |

## 导入后自检

```sql
USE lghj;
SHOW TABLES;                          -- 应为 19 张（16 + 3）
SELECT COUNT(*) FROM role;            -- 应为 6
SELECT username, user_type FROM user; -- admin 的 user_type 应为 3（管理员）
SELECT COUNT(*) FROM stock_basic;     -- 注意：建表脚本不含股票数据，会是 0
```

## 重要提示

1. **`stock_basic` 是空表**。5458 只 A 股数据不在建表脚本里，需要：
   - 跑 `lghj-server/scripts/股票导入-import-stocks.py`（Excel 导入）；或
   - 调 `POST /api/admin/stock/import`；或
   - 从原机器单独导这张表：`mysqldump --host=127.0.0.1 --user=root --password=123456 --result-file=stock_basic.sql lghj stock_basic`
   没有它，股票搜索 / 自选股 / 行情页都会是空的。
2. **`user_model_config`（多模型选择）8080 不会自动建表**，只能靠第 1 步的建表脚本。
   缺表时 8501「模型设置」页与 `/api/user/model-config/*` 接口会 500。
3. **`ai-agent-server` 启动时也会幂等建这 3 张 agent_* 表**
   （`CREATE TABLE IF NOT EXISTS`），所以第 2 步即使跳过、服务起来后也会自动创建。
   手工先建更可控。
4. 登录账号：`admin` / `123456`（**明文密码**，照抄原 Java 系统的行为）。
   对公网开放前务必先在库或管理端改掉这个默认密码。
'@
[System.IO.File]::WriteAllText((Join-Path $sqlOut '导入顺序说明.txt'), $sqlReadme, $Utf8Bom)
Ok '已生成 导入顺序说明.txt'

# ---------- 4. 模型 ----------
Step '4. 复制模型权重'
$ckpt = Join-Path $ModelDir 'lstm_30d.pt'
if (Test-Path $ckpt) {
    Copy-Item $ckpt (Join-Path $OutDir '3-模型\lstm_30d.pt') -Force
    Ok ("lstm_30d.pt  ({0:N0} KB)" -f ((Get-Item $ckpt).Length / 1KB))
} else {
    Bad "找不到 $ckpt"
    Warn '缺它的话 /predict 会返回 503 model_not_ready'
}

# ---------- 5. 行情缓存 ----------
Step '5. 复制行情 CSV 缓存'
if (Test-Path $CacheDir) {
    $csvs = @(Get-ChildItem $CacheDir -File -Filter *.csv)
    if ($csvs.Count -gt 0) {
        $csvs | Copy-Item -Destination (Join-Path $OutDir '4-行情缓存') -Force
        $csvBytes = ($csvs | Measure-Object Length -Sum).Sum
        Ok ("{0} 个 CSV，共 {1:N0} KB" -f $csvs.Count, ($csvBytes / 1KB))
        Ok '部署位置：prediction-server\data\cache\（直接覆盖）'
    } else {
        Warn 'cache 目录里没有 CSV（服务会联网采集，只是首次访问慢）'
    }
} else {
    Warn "找不到 $CacheDir"
}

# ---------- 6. 文档 ----------
Step '6. 复制交接文档'
$docOut = Join-Path $OutDir '5-交接文档'
$ho = Join-Path $Root '交接-HANDOVER.md'
if (Test-Path $ho) { Copy-Item $ho (Join-Path $docOut '交接-HANDOVER.md') -Force; Ok '交接-HANDOVER.md' }
else { Warn '项目根没有 交接-HANDOVER.md，跳过' }

$req = @'
# 依赖清单-verified.txt —— 实测可用版本（2026-12-09 核对，与 env/venv-虚拟环境 pip list 一致）
# 用途：服务器 / 新机器复现本工程时安装这些包
# 运行基准：Python 3.13.14 / Windows 64 位
#
# 说明：本清单是全钉版本的快照，与项目主清单 lghj-python/依赖清单-requirements.txt 对应
#    （主清单 litellm / torch 未钉版本，其余一致）；改动依赖时两处一起改。
#    mcp 是 litellm 带工具调用的必需依赖，缺它所有 AI 真调一律 ModuleNotFoundError。
#
# 安装：python -m pip install -r 依赖清单-verified.txt

# ---- Web / 后端 ----
fastapi==0.142.2
uvicorn==0.54.0
pydantic==2.13.5
pydantic-settings==2.15.0
python-multipart==0.0.32
PyYAML==6.0.3

# ---- 数据库 / 缓存 ----
SQLAlchemy==2.1.2
PyMySQL==1.2.3
cryptography==50.0.2
redis==8.1.0

# ---- HTTP / 认证 ----
httpx==0.28.1
PyJWT==2.15.1

# ---- 数据 ----
pandas==3.0.6
numpy==2.5.3
openpyxl==3.1.5

# ---- 行情采集 ----
akshare==1.19.1

# ---- 深度学习（CPU 版够用） ----
torch==2.14.1

# ---- 前端 ----
streamlit==1.64.0
nicegui==3.17.1

# ---- AI ----
litellm==1.103.2
mcp==2.3.0

# ---- 测试 ----
pytest==9.1.1
'@
[System.IO.File]::WriteAllText((Join-Path $docOut '依赖清单-verified.txt'), $req, $Utf8Bom)
Ok '依赖清单-verified.txt'

# ---------- 7. 可选：整库 dump ----------
if ($WithDbDump) {
    Step '7. 可选：导出整库（含数据）'
    $dumpExe = Join-Path $EnvRoot 'db-mysql8\bin\mysqldump.exe'
    if (-not (Test-Path $dumpExe)) {
        Bad "找不到 $dumpExe"
        Warn '可手动执行：mysqldump --host=127.0.0.1 --user=root --password=123456 --default-character-set=utf8mb4 --single-transaction --databases lghj > lghj-dump.sql'
    } else {
        # mysqldump 对非 ASCII 路径不稳定：先写临时 ASCII 目录再拷回来
        $tmpDump = Join-Path $env:TEMP ('lghj-dump-{0}.sql' -f (Get-Date -Format 'HHmmss'))
        & $dumpExe --host=127.0.0.1 --port=3306 --user=root --password=123456 `
            --default-character-set=utf8mb4 --routines --single-transaction `
            --databases lghj ('--result-file=' + $tmpDump) 2>&1 |
            Where-Object { $_ -notmatch 'Warning.*password' } | Out-Null

        if ((Test-Path $tmpDump) -and ((Get-Item $tmpDump).Length -gt 1KB)) {
            $finalDump = Join-Path $sqlOut 'lghj-整库带数据-dump.sql'
            Move-Item $tmpDump $finalDump -Force
            # 明文 API Key 不进交付包（表结构保留，接手方重新录入 key 即可）
            $hits = Remove-ModelConfigData $finalDump
            if ($hits -gt 0) { Ok ("已剔除 user_model_config 的 {0} 段明文 API Key 数据（表结构保留）" -f $hits) }
            Ok ("整库 dump：{0:N1} MB（含 5458 只股票等演示数据）" -f ((Get-Item $finalDump).Length / 1MB))
        } else {
            Bad 'mysqldump 未产生有效文件（检查 MySQL 是否运行、密码是否正确）'
        }
    }
}

# ---------- 8. 可选：git ----------
if ($InitGit) {
    Step '8. 可选：git init + 首次 commit'
    $git = Get-Command git -ErrorAction SilentlyContinue
    if (-not $git) {
        Bad '本机未安装 git，跳过'
        Write-Host '  安装：winget install --id Git.Git -e'
    } elseif (Test-Path (Join-Path $Root '.git')) {
        Warn '项目根已存在 .git，跳过 init'
    } else {
        Push-Location $Root
        try {
            git init 2>&1 | Out-Null
            git add -A 2>&1 | Out-Null
            $tracked = @(git ls-files).Count
            $msg = "chore: 首次提交 · 量股化金 Python 复现版`n`n3 个 FastAPI 后端(8080/8091/8001) + 2 个前端(8501 Streamlit / 8502 NiceGUI)`nenv/ 下数 GB 二进制与虚拟环境已由 .gitignore 排除"
            git -c user.name='lghj' -c user.email='lghj@local' commit -m $msg 2>&1 | Out-Null
            $hash = (git rev-parse --short HEAD) 2>&1
            Ok "git init 完成，首次 commit = $hash"
            Ok "纳入版本控制 $tracked 个文件"
            if ($tracked -gt 5000) { Warn '文件数异常偏多，请检查 env/ 是否被误纳入' }
        } finally { Pop-Location }
    }
}

# ---------- 9. 清单与校验 ----------
Step '9. 生成清单与校验和'
$allFiles = @(Get-ChildItem $OutDir -Recurse -File |
              Where-Object { $_.Name -notin @('打包清单-MANIFEST.txt', 'SHA256SUMS.txt') })
$totalBytes = ($allFiles | Measure-Object Length -Sum).Sum

$man = New-Object System.Collections.Generic.List[string]
$man.Add('# 交付包清单 MANIFEST')
$man.Add("# 生成时间: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')")
$man.Add("# 源项目: $Root")
$man.Add("# 文件总数: $($allFiles.Count)")
$man.Add("# 总大小: $([math]::Round($totalBytes / 1MB, 2)) MB")
$man.Add('')
$man.Add('## 分项体积')
foreach ($d in @(Get-ChildItem $OutDir -Directory | Sort-Object Name)) {
    $s = Get-ChildItem $d.FullName -Recurse -File | Measure-Object Length -Sum
    $man.Add(('{0,-14} {1,4} files  {2,10:N2} MB' -f $d.Name, $s.Count, ($s.Sum / 1MB)))
}
$man.Add('')
$man.Add('## 部署位置对照')
$man.Add('1-源码\lghj-python\      ->  服务器项目目录（如 D:\lghj-project\lghj-python）')
$man.Add('2-数据库\*.sql           ->  仅用于导入 MySQL，不放进项目目录')
$man.Add('3-模型\lstm_30d.pt       ->  lghj-python\prediction-server\model\checkpoints\')
$man.Add('4-行情缓存\*.csv         ->  lghj-python\prediction-server\data\cache\')
$man.Add('5-交接文档\              ->  放项目根方便查阅')
$man.Add('')
$man.Add('## 文件明细（相对路径 <TAB> 字节）')
foreach ($f in ($allFiles | Sort-Object FullName)) {
    $rel = $f.FullName.Replace($OutDir + '\', '')
    $man.Add($rel + "`t" + $f.Length)
}
[System.IO.File]::WriteAllLines((Join-Path $OutDir '打包清单-MANIFEST.txt'), $man, $Utf8Bom)
Ok ("打包清单-MANIFEST.txt（{0} 文件 / {1:N2} MB）" -f $allFiles.Count, ($totalBytes / 1MB))

$sha = New-Object System.Collections.Generic.List[string]
foreach ($h in ($allFiles | Get-FileHash -Algorithm SHA256 | Sort-Object Path)) {
    $sha.Add($h.Hash.ToLower() + '  ' + $h.Path.Replace($OutDir + '\', ''))
}
[System.IO.File]::WriteAllLines((Join-Path $OutDir 'SHA256SUMS.txt'), $sha, (New-Object System.Text.UTF8Encoding($false)))
Ok 'SHA256SUMS.txt'

# ---------- 10. 压缩 ----------
Step '10. 压缩为 zip'
$zip = Join-Path (Split-Path $OutDir -Parent) ('lghj-deliver-{0}.zip' -f (Get-Date -Format 'yyyyMMdd-HHmm'))
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $OutDir '*') -DestinationPath $zip -CompressionLevel Optimal
Ok ("zip: $zip")
Ok ("大小: {0:N1} MB" -f ((Get-Item $zip).Length / 1MB))

# ---------- 11. 汇总 ----------
Step '完成 · 分项汇总'
foreach ($d in @(Get-ChildItem $OutDir -Directory | Sort-Object Name)) {
    $s = Get-ChildItem $d.FullName -Recurse -File | Measure-Object Length -Sum
    Write-Host ("  {0,-14} {1,4} files  {2,9:N2} MB" -f $d.Name, $s.Count, ($s.Sum / 1MB))
}
Write-Host ''
Write-Host '────────────────────────────────────────────────────────' -ForegroundColor DarkGray
Write-Host '服务器上的 7 步：' -ForegroundColor Gray
Write-Host '  1. 解压到英文路径，例如 D:\lghj-project\' -ForegroundColor Gray
Write-Host '  2. 装 Python 3.13 -> 建 venv -> pip install -r 依赖清单-verified.txt' -ForegroundColor Gray
Write-Host '  3. 装 MySQL 8.0.42 + Redis 5.0.14（Redis 必须用 db 8）' -ForegroundColor Gray
Write-Host '  4. 按 2-数据库\导入顺序说明.txt 导入两个 SQL' -ForegroundColor Gray
Write-Host '  5. 模型放 checkpoints\、CSV 放 data\cache\' -ForegroundColor Gray
Write-Host '  6. 设 DEEPSEEK_API_KEY、LGHJ_INTERNAL_API_TOKEN' -ForegroundColor Gray
Write-Host '  7. 按 交接-HANDOVER.md 第 6 节启动（8080 必须 --workers 1）' -ForegroundColor Gray
Write-Host '────────────────────────────────────────────────────────' -ForegroundColor DarkGray
