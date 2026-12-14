# 交接说明 HANDOVER —— 「量股化金」Python 版

> 生成时间：2026-10-25 ｜ **2026-12-09 全面核对更新**，2026-12-11 提交并部署到线上（逐条核过代码）
> 说明：本文档回答接手方关于「改动范围 / 依赖 / 部署包 / 数据库变更 / 配置项」的全部问题。
> 标注：⚠️ = 照着做容易踩的坑；⚖️ = 刻意保留的原 Java 行为（不是改坏了）。

---

## 0. 最重要的一件事：这不是 Java + Vue 工程

| 你以为的 | 实际情况 |
| --- | --- |
| Java / Spring Boot + Maven | ❌ 不存在。工程代码里**零** `pom.xml`、`*.java`、`*.jar`、`build.gradle` |
| Vue / Node 前端 | ❌ 不存在。工程代码里**零** `package.json`、`*.vue`、`vite.config.*` |
| `mvn clean package` → 发 `xxx.jar` | ❌ 无处可执行 |
| `npm run build` → 发 `dist/` | ❌ 无处可执行 |
| `application.yml` 里的 `${XXX}` | ❌ 不存在该文件。配置走 **环境变量 + Python 常量** |

**真实技术栈**：纯 Python。后端 3 个 FastAPI 服务（uvicorn 启动），前端 2 个 Python 站点
（Streamlit / NiceGUI）。**没有编译产物**，Python 源码即运行产物。

所以「打包发你」= **发源码目录 + 数据库数据 + 模型文件**，不是发 jar。

---

## 1. 改动范围说明

### 1.1 模块清单（相对 `lghj-python/`）

| 模块 | 端口 | 技术 | 说明 |
| --- | --- | --- | --- |
| `lghj-server/` | 8080 | FastAPI + SQLAlchemy | 主服务。分层 controller→service→mapper→pojo。**62 条业务路由**（另有 1 条根路径探活） |
| `ai-agent-server/` | 8091 | FastAPI + litellm | AI 智能体。DDD 分层。OpenAI 兼容端点（默认 DeepSeek），队长 + 9 位专家，16 条路由 |
| `prediction-server/` | 8001 | FastAPI + torch + akshare | LSTM 30 日预测 + 分时 + 资金流 + 基金/榜单，13 条路由。**裸 JSON 响应**（无 Result 包装） |
| `streamlit-web/` | 8501 | Streamlit | 交易终端前端（同花顺风格）：行情 / 个股 / 交易 / 自选 / AI投顾 / 社区 / 管理端 / 基金 / 模型设置 9 个页面 + 独立登录屏 |
| `agent-web/` | 8502 | NiceGUI | AI 投顾终端（「马维斯」式布局）。**只监听 127.0.0.1，仅本机可用** |
| `tests/` | — | pytest | 契约测试，84 条 |
| `sql/` | — | SQL | 建表脚本（16 + 3 张表） |

### 1.2 这不是「在原 Java 工程上改了几个模块」

本工程是把原 Java 多服务系统**整体用 Python 重新实现**的复现版。对外契约（URL、参数名、
JSON 字段、状态码、Redis 键名与 TTL）逐字照抄原 Java，连原实现的缺陷都刻意保留
（明文密码、重复错误码、`nickname` 恒为 null 等，清单见 §7.1）。

### 1.3 版本管理

**已是 git 仓库**：2026-10-03 首次提交，分支 `main`，远程在 GitHub。
`git log --oneline` 即改动历史。本文档与两个打包脚本放在项目根（与 `lghj-python/` 同级）。

### 1.4 2026-10-25 之后的变更（相对上一版本文档）

| 日期 | 提交 | 内容 |
| --- | --- | --- |
| 11-08 | `300ce0f` `6be4966` | 多模型选择（cc-switch 风格，用户自配 OpenAI 兼容提供商并一键切换）；自选股修复 |
| 11-11 ~ 11-12 | `c355a55` `efa1a56` `5dd35e9` | 立项扩展专家：舆情 / 事件 / 资金流向三位 Agent（专家 6 → 9 位）；新工具 `queryFundFlow`（8001 `/fundflow` + 8080 `/api/internal/fundflow`） |
| 11-12 | `d309477` `1a9e8d2` | 模型设置页支持从厂商实时拉取模型列表 |
| 12-01 | `7fd0abe` | 自检修 bug 一批（成交量单位、持仓行选择器、下单代码规范化等）+ 依赖清单补齐 |
| 12-01 | `fbf8462` | 管理端用户启停 / 删除按钮（新增 `/api/admin/user/page_ext`） |
| 12-09 ~ 12-11 | `0e61362` `b9092b8` | 撮合引擎市场前缀修正、agent-web 上传修复、依赖与打包脚本修补、交接文档更新，详见 §7.3；**12-11 已部署到线上** |
| 12-11 ~ 12-12 | `fa29934` | AI 投顾改为逐字流式输出 + DeepSeek 式「对话 / 轨迹」可视化：8091 模型调用改流式并新增 SSE 过程事件流 `POST /api/v1/chat_events`（`chat_stream` 随之逐字，`chat` 与轨迹不变）；8501 AI 投顾页改双页签（回答逐字流出、实时思考面板、泳道时间线 + 统计 + 搜索 + 回放）。新增 `streamlit-web/agent_events.py`、`tests/test_agent_stream.py`（26 条离线单元测试）与 2 条契约用例。详见各目录的 文件清单；**12-12 已部署到线上**（12-15 提交并推送） |

核对时（2026-12-09）本机五个服务都未运行，按 §6.1 从磁盘代码启动即可。

---

## 2. 依赖清单（Python 包）

### 2.1 项目主清单 `依赖清单-requirements.txt`（2026-12-01 已对照 venv 核对）

可直接用于装机；只有 `litellm`、`torch` 故意不钉版本（torch 请装 CPU 版，见文件头注释）。
上一版本文档说的「缺 akshare / streamlit、PyMySQL 版本写错」已修复——其中 akshare 漏装曾让服务器上
`/minute`、`/predict` 全部 500 半月，装完请对照 §2.2 核对版本。

### 2.2 实测可用的精确版本（照这个装）

运行环境基准：**Python 3.13.14**、Windows 64 位

```
fastapi==0.142.2
uvicorn==0.54.0
pydantic==2.13.5
pydantic-settings==2.15.0
python-multipart==0.0.32
SQLAlchemy==2.1.2
PyMySQL==1.2.3
cryptography==50.0.2
redis==8.1.0
httpx==0.28.1
PyJWT==2.15.1
PyYAML==6.0.3
pandas==3.0.6
numpy==2.5.3
openpyxl==3.1.5
akshare==1.19.1
torch==2.14.1
streamlit==1.64.0
nicegui==3.17.1
litellm==1.103.2
mcp==2.3.0
pytest==9.1.1
```

安装命令（任选其一）：

```powershell
python -m pip install -r 依赖清单-verified.txt                   # 打包脚本生成的全钉版本快照
python -m pip install -r lghj-python/依赖清单-requirements.txt   # 项目主清单，效果相同
```

- `依赖清单-verified.txt` **不在仓库里**，由 §3.1 的两个打包脚本生成。
- 每个服务目录下另有一份更小的清单（`依赖清单-requirements-ai-agent.txt`、
  `依赖清单-requirements-prediction.txt`），只列直接依赖，可作交叉验证。
- ⚠️ **`mcp` 必须装**：litellm 带工具调用时隐式依赖它，缺了所有 AI 真调一律 `ModuleNotFoundError`。

### 2.3 中间件版本

| 中间件 | 版本 | 必需配置 |
| --- | --- | --- |
| MySQL | **8.0.42** | 库名 `lghj`，`utf8mb4`，账号 `root` / `123456`（可用环境变量改） |
| Redis | **5.0.14**（Windows 版 tporadowski） | 无密码；**db 用 `LGHJ_REDIS_DB` 指定** |

> ⚠️ Redis 的 db 号以 `LGHJ_REDIS_DB` 为准：本机开发环境用 **8**，线上服务器用 9（避让同机的 Java 版）。
> 只连上但 db 号不对，会出现「看起来连上了但缓存全不生效」。

### 2.4 没有新增的「服务」

5 个进程：8080 / 8091 / 8001 / 8501 / 8502。没有消息队列、没有 ES、没有向量库。

---

## 3. 部署包内容（代替 jar / dist）

Python 无编译产物，所以要发的是运行所需的**源码 + 数据 + 模型**：

| 内容 | 体积 | 必需 | 说明 |
| --- | --- | --- | --- |
| `lghj-python/` | 约 5 MB | ✅ | 全部源码（193 个 .py）+ SQL 脚本 + 行情缓存 |
| `lghj-dump.sql` | 几 MB | 演示数据需要 | 整库导出（**代替直接拷 mysql8-data**，命令见 §4.4）。仍含全部用户的明文密码，不要公开外传 |
| `prediction-server/model/checkpoints/lstm_30d.pt` | 225 KB | ✅ | LSTM 权重，不发就得重新训练 |
| `prediction-server/data/cache/*.csv` | 3.7 MB | ✅ | 32 个行情缓存，保证离线可用 |

**不要发**（服务器上自行准备或可再生成）：

- `env/venv-虚拟环境/`（1.3 GB，Windows 专用，目标机重建更可靠）
- `env/db-mysql8/`（924 MB，MySQL 程序本体，服务器自己装）
- `env/mysql8-data/`（208 MB，用 dump 代替）
- `env/下载缓存-download-cache/`（287 MB，纯缓存）

> 注：如果目标机也是同版本 Windows，且想省事，venv 也可整目录拷贝；
> 更稳妥的做法仍是在目标机用 Python 3.13 重建 venv。

> ⚠️ 如果改用 `git clone` 拿源码：`.gitignore` 忽略了 `prediction-server/data/cache/`，
> 行情缓存 CSV 不会跟下来，需要另外拷贝。

### 3.1 怎么生成部署包

项目根下有两个脚本，都不修改项目内文件，产物只写到 `-OutDir`：

| 脚本 | 产物 |
| --- | --- |
| `打包交接包-build-handover.ps1` | `lghj-python/` + `lghj-dump.sql`（mysqldump 整库）+ `依赖清单-verified.txt` + 本文档 + 清单与 SHA256 → zip |
| `生成交付包-build-deliver.ps1` | 按编号分项：`1-源码` / `2-数据库`（干净建表 SQL + 导入顺序说明）/ `3-模型` / `4-行情缓存` / `5-交接文档` → zip；加 `-WithDbDump` 才带整库数据 |

```powershell
# 在项目根执行；-OutDir 必须是纯英文路径（mysqldump 不认中文路径）
powershell -NoProfile -ExecutionPolicy Bypass -File .\打包交接包-build-handover.ps1
```

- 两个脚本都会**剔除 `user_model_config` 表的明文 API Key 数据**（表结构保留，接手方重新录入即可），
  并移除 `agent-web/.nicegui/`（内含明文 token）与全部 `*.log`。
- ⚠️ 脚本开头会**清空已存在的输出目录**，不要把 `-OutDir` 指到有东西的目录。
- ⚠️ 两个 `.ps1` 是 UTF-8 **带 BOM** 编码。Windows PowerShell 5.1 读无 BOM 的 UTF-8 会按 GBK 解析，
  直接报几十个语法错误（10-25 版就是这样，12-09 已补 BOM）。编辑后另存请保留 BOM。

---

## 4. 数据库变更

### 4.1 两张建表脚本

| 文件 | 内容 |
| --- | --- |
| `sql/数据库初始化-init.sql` | **16 张基础表**：15 张照抄原 Java 工程 + `user_model_config` |
| `sql/智能体扩展表-agent-extension.sql` | **3 张 `agent_*` 扩展表**（原 Java 无，本工程新增） |

> ⚠️ `数据库初始化-init.sql` **不含 `CREATE DATABASE`，也没有 `USE`**：先建库，导入命令要带库名，
> 否则报 `ERROR 1046: No database selected`。
>
> ⚠️ 该脚本每张表前都有 `DROP TABLE IF EXISTS`（16 条），在**已有数据的库**上整份执行会清空这些表。
> 给已有库补表时只执行需要的那一段。

> 注：`ai-agent-server` 启动时会用 `CREATE TABLE IF NOT EXISTS` 幂等自建 3 张 `agent_*` 表；
> 但 `user_model_config` 由 8080 使用，**不会自动建表**，只能靠建表脚本或整库 dump。

### 4.2 相比原 Java 工程的数据库增量

**新增 4 张表，没有修改任何原有表结构**：

```sql
-- 会话表（8091 启动时自建）
agent_chat_session(session_id UNIQUE uk_session, agent_id, user_id, title,
                   create_time, update_time, KEY idx_user_update(user_id,update_time))

-- 消息表（含执行轨迹，8091 启动时自建）
agent_chat_message(session_id, role, content MEDIUMTEXT, trace_json MEDIUMTEXT,
                   create_time, KEY idx_session(session_id,id))

-- 知识库表（8091 启动时自建）
agent_kb_doc(user_id, title, filename, content MEDIUMTEXT, char_count,
             is_deleted TINYINT DEFAULT 0, create_time, KEY idx_user(user_id,is_deleted))

-- 用户自配大模型配置表（多模型选择；8080 使用，不自动建表）
-- api_key 为明文存储，对外接口一律打码回显
user_model_config(id PK, user_id, name, base_url, api_key, model, completions_path,
                  is_active, create_time, update_time,
                  UNIQUE idx_user_name(user_id, name), KEY idx_user_id(user_id))
```

### 4.3 库内数据量（2026-12-09 本机实测）

行数会随测试运行持续增加，仅作量级参考（对照 10-25 版：user 72、trade_order 36，其余同步增长）。

| 表 | 行数 | 表 | 行数 |
| --- | --- | --- | --- |
| user | 212 | sim_account | 38 |
| stock_basic | 5458 | user_position | 37 |
| trade_order | 76 | trade_deal | 53 |
| blog | 162 | blog_comments | 32 |
| follow | 16 | account_flow | 0 |
| agent_chat_session | 5 | agent_chat_message | 30 |
| agent_kb_doc | 8 | user_model_config | 0 |

### 4.4 导出与导入命令

⚠️ 下面这些都不能照常规写法放在 PowerShell 5.1 里跑：`>` 会把导出文件写成 UTF-16（`mysql` 导不回去），
`<` 运算符直接报错。

```bat
:: 导出：用 --result-file，不要用 >
mysqldump --host=127.0.0.1 --user=root --password=123456 --default-character-set=utf8mb4 --routines --single-transaction --databases lghj --result-file=lghj-dump.sql

:: 导入整库
mysql --host=127.0.0.1 --user=root --password=123456 --default-character-set=utf8mb4 lghj < lghj-dump.sql

:: 从零建库（只建表 + admin 账号 + 6 个角色，不含股票数据）
mysql --host=127.0.0.1 --user=root --password=123456 -e "CREATE DATABASE IF NOT EXISTS lghj CHARACTER SET utf8mb4"
mysql --host=127.0.0.1 --user=root --password=123456 --default-character-set=utf8mb4 lghj < lghj-python\sql\数据库初始化-init.sql
mysql --host=127.0.0.1 --user=root --password=123456 --default-character-set=utf8mb4 lghj < lghj-python\sql\智能体扩展表-agent-extension.sql
```

以上是 **cmd** 语法。只能在 PowerShell 里操作时，用 `cmd /c "命令"` 包一层，
或改用 `mysql ... -e "source 文件名"`。

> ⚠️ 手工 `mysqldump` 的整库文件**含 `user_model_config.api_key` 明文**，外发前请用 §3.1 的脚本重新导出
> （脚本会自动剔除），或自行清掉这张表的数据。

---

## 5. 配置项（代替 application.yml 的 ${XXX}）

本工程**没有** `application.yml`。配置来源有两个：**环境变量** 和 **Python 常量**。

### 5.1 环境变量

| 变量名 | 用于 | 默认值 | 作用 |
| --- | --- | --- | --- |
| `DEEPSEEK_API_KEY` | 8091 | 空 | 全局 LLM Key。**只对没在「模型设置」页配置过模型的用户生效**；这类用户在没有可用全局 key 时 AI 回答类功能报错 |
| `AI_AGENT_BASE_URL` | 8091 | `https://api.deepseek.com` | 全局 OpenAI 兼容端点（含本地模型） |
| `AI_AGENT_MODEL` | 8091 | `deepseek-chat` | 全局模型名 |
| `AI_AGENT_API_KEY` | 8091 | 空 | 原工程变量名，`DEEPSEEK_API_KEY` 的回落 |
| `LGHJ_INTERNAL_API_TOKEN` | 8080、8091 | 空（空 = 不校验） | 内部接口令牌（请求头 `X-Internal-Token`），**两端必须一致** |
| `LGHJ_MYSQL_HOST` `_PORT` `_DATABASE` `_USERNAME` `_PASSWORD` | 8080 | `127.0.0.1` / `3306` / `lghj` / `root` / `123456` | 8080 主库 |
| `MYSQL_HOST` `_PORT` `_DATABASE` `_USERNAME` `_PASSWORD` | 8091 | 同上 | ⚠️ **没有 `LGHJ_` 前缀**。8091 的历史会话 / 知识库扩展存储专用，只改 `LGHJ_MYSQL_*` 不会影响它 |
| `LGHJ_REDIS_HOST` `_PORT` `_DB` `_PASSWORD` | 8080 | `127.0.0.1` / `6379` / **8** / 空 | Redis；db 号见 §2.3 |
| `LGHJ_JWT_ADMIN_SECRET_KEY` `_TTL`、`LGHJ_JWT_USER_SECRET_KEY` `_TTL` | 8080 | `itfeng` / `7200000000000` 毫秒 | ⚠️ 默认有效期约 228 年，公网部署建议 TTL 改成 7 天（`604800000`）并换掉 secret |
| `LGHJ_BASE_URL` | 8091 | `http://127.0.0.1:8080` | 8091 调 8080 内部 API |
| `LGHJ_CLIENT_TIMEOUT_SECONDS` | 8091 | `5` | 8091 调 8080 的超时 |
| `LGHJ_PREDICTION_API_MINUTE_URL` | 8080 | `http://localhost:8001/minute/{symbol}` | 8080 调 8001 取分时 |
| `LGHJ_PREDICTION_API_FUNDFLOW_URL` | 8080 | `http://localhost:8001/fundflow/{symbol}` | 8080 调 8001 取资金流 |
| `LGHJ_MAIN_URL` | 8501、8502 | `http://127.0.0.1:8080` | 前端调主服务（跨机访问必改） |
| `LGHJ_AGENT_URL` | 8501、8502 | `http://127.0.0.1:8091` | 前端调 AI 服务 |
| `LGHJ_PRED_URL` | 8501 | `http://127.0.0.1:8001` | 前端调预测服务 |
| `LGHJ_STOCK_EXCEL_PATH` | 8080 | 空 | 股票 Excel 导入路径 |

说明：

- 监听地址与端口**以启动命令行为准**（`uvicorn --host/--port`、`streamlit --server.port`）。
  8080 配置里的 `host` / `port` 没有被任何启动路径使用；8091 的 `SERVER_PORT` 只在
  `python app/main.py` 方式启动时生效。
- 其余可覆盖项（外部行情 URL、装配文件名等）见 `lghj-server/app/config.py` 与 `ai-agent-server/app/config.py` 的字段名，
  8080 加 `LGHJ_` 前缀，8091 不加前缀。
- **多模型选择（2026-11 起）**：每个用户可在 8501「模型设置」页自配多个 OpenAI 兼容提供商并一键切换，
  存 MySQL `user_model_config`（**api_key 明文落库**，接口回显打码），用户级配置优先于上面的全局 key。

设置（Windows，机器级）：

```powershell
setx DEEPSEEK_API_KEY "sk-你的key" /M
setx LGHJ_INTERNAL_API_TOKEN "换成强随机串" /M
# 设完必须重开终端，子进程才读得到
```

也可只对当前终端生效：`$env:DEEPSEEK_API_KEY="sk-..."`
（环境变量是进程启动时读取的，改完必须重启对应服务）。

> ⚠️ `setx` 不带 `/M` 写的是**用户级**变量，用户级同名变量会**覆盖**机器级。
> 本机踩过的坑（2026-12-10 已清理）：机器级设了真 key，用户级却留着一个带中文的占位值
> （`sk-你申请到的真实Key`，示例文字被原样设了进去），结果所有没自配模型的用户
> AI 一律报「未知失败」（日志里是 `UnicodeEncodeError`：中文进了 `Authorization` 头）。
> 排查时两级分别看一眼，不要把占位文字原样设进去：

```powershell
foreach ($s in 'User','Machine') { $v = [Environment]::GetEnvironmentVariable('DEEPSEEK_API_KEY', $s); "$s 级：长度 " + $v.Length }
```

### 5.2 代码里硬编码的配置

| 位置 | 内容 | 能否用环境变量覆盖 |
| --- | --- | --- |
| `lghj-server/app/config.py` | JWT `secret=itfeng`、TTL `7200000000000ms`（≈228 年）、头名 `token` | ✅ `LGHJ_JWT_*` |
| 同上 | MySQL `root/123456`、Redis `db8` | ✅ `LGHJ_*` |
| `ai-agent-server/app/config.py` | MySQL `root/123456`、端口 8091、LLM 端点 | ✅ MySQL 用无前缀的 `MYSQL_*`，端口用 `SERVER_PORT`，LLM 用 `AI_AGENT_*` |
| `streamlit-web/api.py`、`agent-web/api_client.py` | 三个后端地址 | ✅ `LGHJ_MAIN_URL` 等 |
| `agent-web/main.py` | `host="127.0.0.1"`、`storage_secret="lghj-agent-web-secret"` | ❌ 硬编码。要对外访问或换密钥只能改代码 |

### 5.3 登录账号

- 管理员：`admin` / `123456`（建表脚本自带，`user_type=3`）
- 其余用户是测试注册产生的，可忽略
- ⚠️ **对公网开放前必须改掉 admin 的默认密码**（密码是明文存储，直接改库或走管理端均可）。

---

## 6. 启动与验收

### 6.1 启动顺序（顺序不能乱）

```powershell
# 0) 中间件先起：MySQL 3306、Redis 6379（本机：bash env/初始化环境-setup-env.sh mysql 和 redis）
# 1) 三个后端（在 lghj-python/ 下逐个执行）
cd lghj-server
..\..\env\venv-虚拟环境\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1
cd ..\ai-agent-server
..\..\env\venv-虚拟环境\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8091
cd ..\prediction-server
..\..\env\venv-虚拟环境\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8001
# 2) 两个前端
cd ..\streamlit-web
..\..\env\venv-虚拟环境\Scripts\python.exe -m streamlit run streamlit_app.py --server.port 8501 --server.address 0.0.0.0
cd ..\agent-web
..\..\env\venv-虚拟环境\Scripts\python.exe main.py
```

只在本机自测时，也可以双击 `lghj-python/启动三服务-run-all-services.bat` 一键起三个后端
（绑定 `127.0.0.1`，并设好了 pytest 需要的内部令牌，见 §6.4）。

### 6.2 三个硬约束（踩了就出诡异问题）

1. **8080 必须 `--workers 1`**。撮合引擎的订单簿、每 symbol 撮合队列都是**进程内内存状态**；
   多 worker 会让每份订单簿各管各的，挂单「凭空消失」，且不报错。
2. **后端用 `--host 0.0.0.0`**，否则只有服务器本机能访问。`agent-web` 例外：它写死了 `127.0.0.1`（见 §5.2）。
3. **Redis 的 db 号要与 `LGHJ_REDIS_DB` 一致**（本机默认 8）。

### 6.3 验收命令（逐条应全部通过）

```powershell
# 健康检查
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod http://127.0.0.1:8080/
Invoke-RestMethod http://127.0.0.1:8091/act/health

# 登录拿 token
$r = Invoke-RestMethod -Uri http://127.0.0.1:8080/api/login -Method Post `
     -ContentType 'application/json' -Body '{"username":"admin","password":"123456"}'
$r.code            # 期望 200
$h = @{ token = $r.data.token }

# 带 token 的业务接口
Invoke-RestMethod -Uri 'http://127.0.0.1:8080/api/user/account/query_info' -Headers $h
Invoke-RestMethod -Uri 'http://127.0.0.1:8080/api/user/trade/query_orders' -Headers $h
Invoke-RestMethod -Uri 'http://127.0.0.1:8080/api/user/model-config/list' -Headers $h
# 免 token 的行情/搜索
Invoke-RestMethod -Uri 'http://127.0.0.1:8080/api/user/realtime/quote?market=sh&code=600519'
Invoke-RestMethod -Uri 'http://127.0.0.1:8080/api/user/stock/search?keyword=600'

# 预测
Invoke-RestMethod -Uri 'http://127.0.0.1:8001/predict/sh600519'   # 期望 30 条

# AI 扩展接口
Invoke-RestMethod -Uri 'http://127.0.0.1:8091/api/v1/agent_team?agentId=investment-advisor'   # experts 应为 9 位
Invoke-RestMethod -Uri 'http://127.0.0.1:8091/api/v1/trace?agentId=investment-advisor&userId=1&sessionId=x'
Invoke-RestMethod -Uri 'http://127.0.0.1:8091/api/v1/expert_team/config?userId=1'
```

### 6.4 自动化测试

```powershell
cd lghj-python
..\env\venv-虚拟环境\Scripts\python.exe -m pytest tests -v
```

前提与注意：

- 需要 **三个后端 + MySQL + Redis + 外网**就绪（两个前端不需要）。
- 共 **112 条**用例（2026-12-12 `pytest --collect-only` 实测：86 条 HTTP 契约 + 26 条离线单元；
  上一版写的 84 条已过期）。其中 `tests/test_agent_stream.py` 的 26 条是**离线单元测试**
  （假模型驱动，不需要起服务、不调真实 LLM），可单独跑。
- 其中 **7 条依赖真实 LLM 调用**（都在 `test_agent.py`，含 12-11 新增的 `test_chat_events_stream`）。
  这 7 条用的是**临时测试用户**，
  没在「模型设置」页配置过模型，所以走的是全局 `DEEPSEEK_API_KEY`，**多模型选择对它们不生效**。
  全局 key 不可用时这 7 条失败（返回 `0001 未知失败`），其余不受影响。
- 基线：2026-12-12（逐字流式 + 轨迹可视化改动之后）在本机用有效的全局 key 实测 **112 条全过**。
  `test_8080_minute_index_symbol` 偶发：预测服务冷启动首跑取数为空会失败，重跑即过，与改动无关。
- `test_trade.py` 有**强顺序依赖**（`test_01…test_12`），不能并行 / 乱序。
- ⚠️ **内部令牌**：`tests/conftest.py` 写死了 `phase7-internal-token`。用 bat 启动会自动设好；
  用手工命令启动时要先在同一终端执行 `$env:LGHJ_INTERNAL_API_TOKEN='phase7-internal-token'`，
  否则涉及 `/api/internal/*` 的用例会 401。
- ⚠️ **`tests/run-8080.log`**：`test_chat_toolchain_via_internal_api` 靠读 8080 访问日志的增量来证明
  工具链真的调了 8080。这个文件要靠带输出重定向启动 8080 才有，而且必须在 **cmd** 里启动
  （PowerShell 5.1 的 `>` 会写成 UTF-16，测试读不出路径）：

  ```bat
  cd lghj-python\lghj-server
  ..\..\env\venv-虚拟环境\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1 > ..\tests\run-8080.log 2>&1
  ```

---

## 7. 已知缺陷与风险清单（接手必读，避免误判为自己改坏）

### 7.1 ⚖️ 刻意保留的原 Java 缺陷（忠实复现，未修改）

| # | 缺陷 | 影响 | 位置 |
| --- | --- | --- | --- |
| 1 | **实时行情缓存 TTL 24 小时且 key 不含日期** | 首次取价后 24 小时内现价不变，**行情驱动撮合实际不推进** | `lghj-server/app/service/real_time_stock_service.py` |
| 3 | **结算从不更新 `total_asset`** | 后端「总资产」恒为 200000.00，8501 交易页的「总资产」因此不随持仓变化（「持仓市值」「浮动盈亏」是前端现算的，不受影响） | `service/trade/*_strategy.py` |
| 7 | **密码明文存储**；管理端用户列表明文返回密码 | 安全 | `login_service.py`、`pojo/vo/user_vo.py` |
| 8 | `account_flow` 表无任何写入方 | 无资金流水留痕 | — |
| 9 | `stock_basic` 查询不过滤 `is_deleted` | 已删股票仍可被搜到 | `mapper/stock_basic_mapper.py` |
| 10 | 社区模块裸调 Redis 无降级 | Redis 挂则社区接口报错 | `service/blog_service.py` 等 |

### 7.2 本工程自身的风险与待办

| # | 问题 | 影响 | 建议 |
| --- | --- | --- | --- |
| 6 | JWT 默认有效期约 228 年（原值原样照抄） | token 泄露即永久有效 | 公网部署用环境变量缩短 TTL 并换 secret（§5.1） |
| 5 | `agent-web` 把登录 token 明文存在 `agent-web/.nicegui/` | 凭据落盘，与 #6 叠加更糟 | 仅本机使用；不要把该目录外发（打包脚本已剔除） |
| 11 | `user_model_config.api_key` 明文落库；整库 dump 会带出 | 用户 API key 泄露风险 | 对外回显已打码；导出一律走打包脚本 |
| 12 | 8501 本身是纯 HTTP | 浏览器到服务器之间明文传输 | 线上已由 nginx 反代 HTTPS 兜底，见 §9 |
| 13 | 管理员默认密码 `admin / 123456` | 任何知道项目的人都能登录管理端 | 公网开放前必须改（§5.3） |
| 14 | **专家转交时专家能看到队长留下的占位应答**「（专家处理中…）」：2026-12-11 轨迹可视化上线后实测到 1 次，行情管家据此误判「转交已发起但未返回有效结果」，改为自己去调数据工具，结论变成一段状态说明，队长随后汇报「专家未返回有效分析内容」。这是运行时一直有的问题（共享会话消息），不是流式改动引入的，此前看不见 | 个别轮次专家形同虚设、回答质量下降 | `runtime._build_messages` 对子智能体隐藏或改写该占位；会改变模型上下文，改后需回归 `test_agent.py` / `test_expert_agents.py`。未处理 |

### 7.3 已修复（2026-12-09；已提交 `0e61362` `b9092b8`，12-11 已部署到线上）

| 原问题 | 修复 |
| --- | --- |
| **科创板 / 北交所股票按 10 元成交**：撮合引擎只认 `60` 开头为上海，688、920 等代码被拼成 `sz` 前缀取不到行情，落到 10 元兜底价成交 | 市场判定统一走 `resolve_quote_market`（`real_time_stock_service.py`），与前端规则一致 |
| **行情取不到时兜底 `DEFAULT_PRICE=10.00` 成交** | 行情不可用或现价非正数时视为取价失败，订单挂入订单簿等待行情调度；不再有兜底价。**这偏离了原 Java 行为，属有意修正** |
| `agent-web` 知识库上传必报 `AttributeError`（用了 NiceGUI 2.x 的 `e.name` / `e.content`，装的是 3.17.1） | 改用 `e.file.name` / `await e.file.read()` |
| `agent-web` 专家卡片缺 3 位新专家，文案写死「调度 6 位专家」 | 补齐卡片，专家数由卡片表推得 |
| 两个打包 `.ps1` 无 BOM，PowerShell 5.1 下无法运行 | 补 UTF-8 BOM；两个脚本均已实跑通过（跑的是跳过数据库导出的路径） |
| 打包脚本内置依赖清单缺 `mcp`；「导入顺序说明」声称建表脚本含 `CREATE DATABASE`（实际没有） | 补 `mcp`；改为先建库、导入命令带库名 |
| 项目主依赖清单缺 `nicegui`、`PyYAML` | 已补 |
| 本机用户级环境变量 `DEEPSEEK_API_KEY` 是中文占位值，覆盖了机器级的真 key：6 条 LLM 真调用例失败，没自配模型的用户 AI 报「未知失败」 | 已删除用户级占位值；用机器级真 key 实测 84 条全过。删除前已开着的终端仍带着旧值，需重开 |

---

## 8. 交接清单（照这张表确认）

- [ ] Python 3.13 环境就绪（venv 重建或整目录拷贝）
- [ ] 依赖按 §2.2 装齐（**含 `mcp`**）
- [ ] MySQL 8.0.42 起好；`lghj` 库就绪（导整库 dump，或先 `CREATE DATABASE` 再导两个建表脚本）
- [ ] Redis 起好，db 号与 `LGHJ_REDIS_DB` 一致（本机 8）
- [ ] `DEEPSEEK_API_KEY` 已设为系统环境变量
- [ ] `LGHJ_INTERNAL_API_TOKEN` 已设，8080 / 8091 两端一致（要跑 pytest 则必须是 `phase7-internal-token`）
- [ ] 模型权重 `lstm_30d.pt` 与 `data/cache/*.csv` 就位
- [ ] 5 个服务按顺序启动，8080 带 `--workers 1`
- [ ] §6.3 验收命令全部通过
- [ ] **公网开放前**：改 admin 默认密码、缩短 JWT TTL、只放行前端端口（后端与 3306 / 6379 仅内网）
- [ ] 开机自启：Windows 用 NSSM 或任务计划程序（现在是 `.bat` 双击）；线上服务器已是 systemd，见 §9

---

## 9. 与线上实际部署的差异

本文档的 8080 / 8091 / 8001 + Redis db 8 是**本机开发环境**的默认值。线上实际部署是另一套：

| 项 | 本机（本文档） | 线上服务器 |
| --- | --- | --- |
| 系统 | Windows | Ubuntu，systemd 托管 4 个服务 |
| 端口 | 8080 / 8091 / 8001 / 8501 | 18080 / 18091 / 18001 / 8501（避让同机的 Java 版） |
| 库名 | `lghj` | `lghj_py` |
| Redis db | 8 | 9 |
| 对外访问 | 明文 HTTP | nginx 反代 HTTPS（自签证书，首访需手动信任） |
| `agent-web`（8502） | 本机可用 | 未部署 |
| 配置来源 | 环境变量 | 服务器上的单个 `.env`，由 systemd `EnvironmentFile` 注入 |

部署用到的环境变量模板、systemd 单元与 nginx 配置在项目根 `deploy-服务器部署/` 留档
（该目录含数据库备份，**不入 git**）。服务器地址与凭据不写进本文档，单独交接。

**线上当前代码**：`lghj-python/` 与 `main` 的 `fa29934` 逐文件一致（2026-12-12 部署，
2026-12-15 提交推送后复核：服务器上 216 个源码文件逐个比对无差异）。回滚用服务器上的
`deploy-artifacts/pre-deploy-20261212-012058.tar.gz`（解压后重启 `py-agent`、`py-web`）。
