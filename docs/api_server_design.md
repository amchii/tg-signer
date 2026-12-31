# API Server 设计文档

## 1. 文档目标

本文用于说明移除 NiceGUI、引入 FastAPI/Uvicorn API Server 后的整体架构和迁移边界。

设计目标：

- 保留当前全部 CLI 功能及默认使用方式。
- API Server 与 Telegram 任务运行在同一个 Python 进程中。
- API Server 启动后，可以执行一次性操作，也可以启动、停止和查看持续任务。
- API Server 重启时自动恢复退出前仍在运行的持续任务。
- Web 前端只作为 API 客户端，不再依赖 NiceGUI。
- CLI 默认继续直接调用现有 Python 能力，仅新增一组用于控制 API Server 的命令。
- 复用现有配置模型、Telegram Client、限流、FloodWait 和 SQLite 签到记录能力。

非目标：

- 不把所有 CLI 命令强制改造成 HTTP 客户端。
- 不引入 JSON-RPC、统一 SDK、LocalBackend/HttpBackend 等额外抽象。
- 不支持多个 Uvicorn worker 共同管理 Telegram 任务。
- 第一阶段不实现任务队列或跨进程调度。
- 控制台保持轻量，不建立独立 Node.js 构建链或单独的前端部署服务。

### 1.1 第一阶段决策摘要

| 事项 | 决策 |
| --- | --- |
| 现有 CLI | 保持直接调用 Python 业务能力，不强制经过 HTTP |
| Web / Server CLI | 作为 FastAPI 客户端，通过 `/api/v1/*` 控制服务 |
| 任务状态 | 进程管理运行状态，持久任务启动参数保存到 `active_tasks.json`，终态和单次运行日志写入 SQLite |
| Telegram Client | 同进程共享，跨进程使用 Session Lease 排他 |
| Server 并发 | 一个 workdir 一个 Server，Uvicorn 固定单 worker |
| 安全 | 默认 loopback，业务 API 始终要求 Token |

## 2. 总体架构

```mermaid
flowchart LR
    CLI["现有 CLI"] --> Services["Application Services"]
    CLI --> Workers["UserSigner / UserMonitor / UserAutomation"]
    RemoteCLI["server 子命令"] --> API["FastAPI"]
    Web["Web 前端"] --> API
    API --> Services
    API --> Manager["TaskManager"]
    Manager --> Workers
    Services --> Storage["配置文件 / SQLite / 用户缓存 / 日志"]
    Workers --> Lease["SessionLease / Client Registry"]
    Lease --> Client["共享 Telegram Client"]
```

核心原则：

- CLI 和 API 复用同一套业务函数，但 CLI 不需要经过本机 HTTP 转发。
- FastAPI 路由只负责鉴权、参数解析、调用服务和转换响应。
- 长期任务统一由 API Server 进程内的 `TaskManager` 管理。
- 跨进程 Telegram session 冲突统一由 Session Lease 防护。
- API 不通过 subprocess 调用现有 CLI。
- Web 不直接读写配置文件或 SQLite。

## 3. 运行模式

### 3.1 独立 CLI 模式

现有命令和语义保持不变：

```sh
tg-signer run my_sign
tg-signer run-once my_sign
tg-signer send-text ...
tg-signer monitor run my_monitor
tg-signer automation run my_automation
```

CLI 继续直接实例化 `UserSigner`、`UserMonitor` 或 `UserAutomation`，不要求 API Server 已启动。

适用场景：

- 现有脚本和定时任务。
- 临时执行一次命令。
- 登录、交互式配置和故障恢复。
- 不需要远程管理的部署。

### 3.2 API Server 模式

新增启动命令：

```sh
tg-signer serve --host 127.0.0.1 --port 8080
```

该进程同时运行：

- Uvicorn。
- FastAPI 应用。
- `TaskManager`。
- Telegram Client 注册表。
- 由 API 启动的 signer、monitor 和 automation 任务。

`serve` 必须通过 `click.pass_obj` 继承全局的 `workdir`、`session_dir`、
`account`、`proxy`、`session_string` 和 `in_memory` 配置。FastAPI 应通过应用工厂
创建；`TaskManager` 在 lifespan 中初始化和关闭，Telegram worker 只能在 Uvicorn
已经运行的事件循环中实例化。

兼容期内可保留 `tg-signer webgui`，使其转调 `serve` 并输出弃用提示；后续主版本再删除。

### 3.3 Web Console 模式

移除 NiceGUI 后，内置 Web Console 只调用 `/api/v1/*`，访问路径为
`/console/`。页面由 FastAPI `StaticFiles` 同源托管，使用原生 HTML、CSS 和
JavaScript ES Module，不需要 Node.js、前端构建步骤或单独进程。前端不包含任务执行
逻辑，也不直接访问配置文件、SQLite 或日志目录。

控制台提供以下页面。

- 概览展示当天对话执行统计和即将执行的任务。任务列表可筛选、批量操作或按配置启动多个账户。
- 账户支持验证码登录、会话导入、授权检查、重新登录、登出及最近对话查询。
- 配置支持签到、监控、自动化的表单与 JSON 编辑，自动化另有 YAML 编辑。导入、导出、
  复制及备份恢复通过现有配置接口完成。恢复先校验，逐份写入，报告未成功的项目。
- 消息工具可发送文本和 Dice，查询成员与话题，创建和查询 Telegram 定时消息。
- 运行信息展示签到日历、用户缓存和日志，支持筛选、导出、迁移和清理。
- 设置展示运行目录和时区，可管理默认账户、日志级别、代理、AI 配置和文件 Token。

任务列表与概览有运行任务时每 2.5 秒刷新，空闲时约每 10 秒刷新。日志启用自动刷新后每 4 秒读取。
页面隐藏时暂停轮询，恢复可见后刷新任务列表。

## 4. 模块与职责

建议第一阶段保持目录简单：

```text
tg_signer/
├── api/
│   ├── __init__.py
│   ├── app.py
│   ├── routes.py
│   └── schemas.py
├── console/
│   ├── index.html
│   ├── app.css
│   └── app.js
├── services.py
├── task_manager.py
├── core.py
├── automation/
└── cli/
```

职责划分：

- `api/app.py`
  - 创建 FastAPI 应用。
  - 配置 lifespan、鉴权和异常处理。
  - 创建并注入 `TaskManager`。
- `api/routes.py`
  - 配置、用户、记录、日志、一次性操作和持续任务接口。
- `api/schemas.py`
  - API 请求、响应和错误模型。
- `console/`
  - FastAPI 同源托管的静态管理页面。
  - 页面使用 URL 片段导航，包含任务筛选、配置类型和运行信息标签。登录后按地址恢复页面，
    未指定或无效的地址回到 `#/overview`。浏览器前进、后退时保留未保存配置的确认提示。
  - 使用 Bearer Token 调用 API。默认保存在当前标签页的 `sessionStorage`，可选择在此浏览器记住。
  - 对 API 返回的日志、配置名和错误信息使用文本节点渲染，避免 HTML 注入。
- `services.py`
  - 从 `webui/data.py` 提取与 UI 无关的数据操作。
  - 复用 `SignConfigV3`、`MonitorConfig` 和现有兼容迁移逻辑。
- `task_manager.py`
  - 创建、停止和查询任务型一次性操作及持续任务。
  - 服务关闭时清理运行中的任务。

随着接口数量增加，再按 `routes/configs.py`、`routes/tasks.py` 等拆分；第一阶段不预先建立过多目录和抽象。

## 5. CLI 保留与新增命令

### 5.1 保留的命令

当前 CLI 功能全部保留，包括：

- 登录、登出。
- signer 配置、运行和单次运行。
- 文本、骰子、话题、成员和 Telegram 定时消息。
- monitor 配置和运行。
- automation 初始化、校验、导入、导出和运行。
- 签到记录查询和迁移。
- 多账户运行。
- LLM 配置。

这些命令默认继续走本地执行路径。

### 5.2 新增的 Server 控制命令

建议新增明确的命令组：

```sh
tg-signer server tasks
tg-signer server start signer my_sign
tg-signer server start monitor my_monitor
tg-signer server start automation my_automation --from-folder Sign
tg-signer server stop <task_id>
tg-signer server run-once my_sign --from-folder 7
```

全局或命令组参数：

```text
--api-url
--api-token-file
```

对应环境变量：

```text
TG_SIGNER_API_URL
TG_SIGNER_API_TOKEN
TG_SIGNER_API_TOKEN_FILE
```

本机客户端未显式配置 Token 时，默认读取 `<workdir>/api.token`。不把明文 Token
作为推荐的命令行参数，避免进入 shell 历史和进程列表；远程访问优先通过
`TG_SIGNER_API_TOKEN` 或受限权限的 Token 文件配置。

`server` 命令使用 `httpx2.AsyncClient` 调用 API。依赖包名和导入名均为 `httpx2`：

```python
import httpx2

async with httpx2.AsyncClient(base_url=api_url) as client:
    response = await client.get("/api/v1/tasks")
```

远程请求显式配置 `httpx2.Timeout` 的 connect、read、write 和 pool 超时，以获得
稳定的 CLI 等待边界。HTTPX2 默认会在网络连续 5 秒无活动后超时，但这不是请求
总耗时限制；需要限制一次完整调用的墙钟时间时，Python 3.10 兼容实现使用
`asyncio.wait_for()` 包裹请求或轮询流程。

## 6. TaskManager

### 6.1 数据模型

服务启动时从 SQLite 加载历史记录，再从 `active_tasks.json` 恢复持久任务。

```python
@dataclass
class ManagedTask:
    id: str
    kind: Literal["signer", "monitor", "automation"]
    mode: Literal["one_shot", "persistent"]
    task_name: str
    account: str
    status: Literal[
        "starting", "running", "paused", "stopping", "completed", "stopped", "failed"
    ]
    asyncio_task: asyncio.Task
    stop_event: asyncio.Event
    started_at: datetime
    finished_at: datetime | None = None
    next_run_at: datetime | None = None
    result: Any | None = None
    error: str | None = None
```

`TaskManager` 提供：

```python
class TaskManager:
    async def restore(): ...
    async def start(...): ...
    async def stop(task_id: str, *, pause: bool = False): ...
    async def resume(task_id: str): ...
    async def restart(task_id: str): ...
    async def retry_failed(task_id: str): ...
    async def clear_history(): ...
    def list(self): ...
    def get(task_id: str): ...
    async def shutdown(): ...
```

约束：

- 活跃 Telegram 任务的唯一键为 `(kind, account, task_name)`。
- 重复启动返回 `409 Conflict`。
- `stop` 必须等待 worker 完成清理。
- 一次性任务正常结束进入 `completed`，持续任务被用户停止后进入 `stopped`。
- 任务异常写入 `failed/error`，不能因后台异常导致 Server 退出；API 只返回清理后的
  错误信息，完整 traceback 仅写本机诊断日志。创建签到 Worker 时失败也会写入脱敏的签到日志。
- Worker 退出时由 `TaskManager` 写入终态、结束时间和可序列化结果。暂停仅释放当前 Worker，保留占用键。
- 按结束时间保留最近 200 项终态记录，每项最多 500 条日志，无 24 小时过期限制。
- FastAPI lifespan 关闭时调用 `TaskManager.shutdown()`。
- 持续任务和异步一次性任务由 `TaskManager` 创建，不使用 FastAPI
  `BackgroundTasks`。
- Uvicorn 显式设置 `workers=1`，不暴露 worker 数量参数，也不依赖
  `WEB_CONCURRENCY` 的默认行为。
- 生产模式禁用 `reload`；代码重载由开发环境单独使用，不能与真实 Telegram 任务
  共用 session。
- worker、Telegram Client 和与事件循环绑定的锁不得在模块导入阶段创建。

### 6.2 一次性操作

一次性操作分成两类：

- `run-once` 可能包含多 Chat、多 Action、AI 调用和等待，固定提交到任务表，返回
  `202 Accepted + task_id`，远程 CLI 轮询到终态。
- `send-text`、`send-dice`、查询 topics/members/scheduled messages 等短操作直接
  等待并返回结果。
- 批量配置 Telegram 定时消息如果预计超过同步请求边界，同样提交到任务表。

客户端断开连接不能取消已经提交到 `TaskManager` 的任务。同步操作由 Server 设置
明确的执行超时，超时返回统一错误；任务型操作通过状态接口报告成功或失败。

签到结果按配置中的聊天项统计。只有执行了至少一个动作且全部动作完成才计为成功。
等待消息超时、按钮回调失败和空动作列表都计入失败。这里统计动作执行情况，无法代替机器人业务确认。

| `result.outcome` | 任务状态 | 当天签到记录 |
| --- | --- | --- |
| `success` | `completed` | 写入 |
| `partial` | `completed`，控制台显示部分成功 | 写入，避免重复发送 |
| `failed` | `failed` | 保留原值，不新增 |
| `empty` | `failed` | 保留原值，不新增 |

`result` 同时包含 `total`、`succeeded`、`failed` 和 `failed_chats`（聊天 ID 或用户名列表）。
启动失败时没有执行统计，`result` 为 `null`。服务端保留完整异常日志，任务接口只返回
明确可公开的提示或异常类型。持续签到遇到单轮失败后继续按原计划调度。

第一阶段不建立独立的通用 Job Queue。

### 6.3 持续任务

持续任务包括：

- signer 调度循环。
- monitor。
- automation。

持续任务运行到用户停止或 Server 退出。正常关闭时，`TaskManager.shutdown()` 停止活跃任务，
并在各任务结束时写入历史。进程被强制终止时，未结束的任务可能没有历史记录。

`TaskHistoryStore` 管理工作目录中 `data.sqlite3` 的 `task_runs` 表。记录包含任务 ID、
启动参数、起止时间、终态、签到汇总、警告、脱敏错误和单次运行日志。不会保存
`asyncio.Task`、会话凭据、定时消息正文或原始响应。全局日志仍只保存在内存中。

持久任务首次登录后，将类型、账户、Telegram 用户 ID、配置名称、扫描对话数和 Folder
原子写入工作目录的 `active_tasks.json`。用户请求停止、任务自行结束或失败时移除。
写入失败时记录警告，继续停止任务和保存运行历史。若列表仍未更新，正常退出前再保存一次。
服务关闭时保留待恢复列表。暂停项携带 `paused: true`，恢复列表时不连接 Telegram，
等待用户明确恢复或停止。一次性操作不会加入列表，历史记录也不会作为恢复依据。

取得服务实例锁后，`TaskManager.restore()` 为每个待恢复任务创建新 ID 和独立日志，
复用正常的 Worker 启动流程，读取当前配置。服务就绪不等待 Telegram 连接。
恢复时先核对 Telegram 用户 ID，再发现对话或执行动作。签到恢复时根据最近一次成功记录和
当前 Cron 判断是否到期，手动启动和一次性签到沿用原有逻辑。
单个任务恢复失败时记录失败原因，不影响其他任务。修正配置或登录后可在控制台点击「重新启动」。

## 7. Worker 生命周期改造

现有共享 Telegram Client、引用计数、统一限流和 FloodWait 重试继续保留。
服务端的托管任务和同步操作均使用非交互模式。缺少会话、任务配置或必需的 AI 配置时
直接返回失败提示。独立 CLI 保留交互式配置和登录流程。交互权限保存在当前协程的
`ContextVar` 中，复用同一 Client 的其他任务不会继承首次创建者的权限。
授权失效时清除登录缓存并提示重新登录，只有临时连接错误进入签到退避重试。
普通模式只持久化 `.session`。使用 `--in-memory` 时，控制台登录的授权仅保存在服务进程内，
由同步操作和托管任务共享。服务退出时清空授权，重启后需要重新登录。显式传入的
会话字符串仍可作为固定账户使用。各模式均不自动读写或删除旧 `.session_string` 文件。

为了支持 API 停止持续任务，需要做以下改造：

- `UserMonitor.run()` 和 `UserAutomation.run()` 不再依赖全局 `idle()` 作为唯一等待方式。
- 持续 worker 接收 `asyncio.Event`，通过 `await stop_event.wait()` 等待停止。
- worker 注册的所有 Telegram handler 都在 `finally` 中移除。
- 同一 Telegram Client 上的每个 worker 使用独立 dispatcher group；同一 worker 的
  `MessageHandler` 和 `EditedMessageHandler` 可以共用该 group。注册和删除必须同时携带
  `(handler, group)`，保证重叠监听同一 Chat 的任务都能收到更新，且停止一个任务不会
  影响其他任务。
- Kurigram 2.2.27 的 `add_handler` 和 `remove_handler` 同步更新分组，由 dispatcher
  内部管理锁。worker 退出时先标记回调失效，阻止正在分发的更新调用旧回调，再调用
  `remove_handler` 移除注册。共享 Client 持有清理任务，确保 worker 取消后仍能完成清理
  并读取异常。
- `UserSigner` 在 cron 休眠期间释放 Telegram Client；每轮活跃执行进入 Client 上下文后
  注册一次 handler，退出前精确移除。后续轮次可以重新注册相同 handler 对象，但不能在
  dispatcher 中累积或跨 Client 上下文残留。
- worker 创建的 timer/startup 子任务在退出时取消并等待。
- `TaskManager.stop()` 先设置停止事件，超时后才使用 `asyncio.Task.cancel()`。
- signer 的长时间 sleep 改为等待“停止事件或下次执行时间”，保证能立即响应正常
  停止；任务取消仍作为超时兜底。
- worker 和 Client 只在当前运行事件循环内创建，禁止在 FastAPI 模块全局变量中
  预先实例化。
- 清理顺序固定为：通知 worker 停止、等待 worker、取消残留子任务、移除 handler、
  释放 Client 引用、释放 Session Lease。

API 相关代码不得绕过以下现有封装：

- `BaseUserWorker._call_telegram_api()`。
- `get_client()`。
- `get_proxy()`。

## 8. API 草案

### 8.1 健康检查

```text
GET /api/v1/health/live
GET /api/v1/health/ready
```

### 8.2 配置管理

```text
GET    /api/v1/configs/{kind}
GET    /api/v1/configs/{kind}/{name}
PUT    /api/v1/configs/{kind}/{name}
DELETE /api/v1/configs/{kind}/{name}
POST   /api/v1/configs/{kind}/{name}/validate
```

`kind` 支持 `signer`、`monitor`、`automation`。普通请求体是 JSON 对象。自动化可提交一个
内容为 YAML 原文的 JSON 字符串，响应中的 `yaml_source` 保留原文。对象转 YAML 时调用
`POST /configs/automation/{name}/validate?yaml=true`。读取顺序是 JSON、YAML、YML，
保存时保留已有文件名。使用 YAML 需安装 `tg-signer[yaml]`。

```text
POST /api/v1/configs/{kind}/{name}/rename
POST /api/v1/rules/{kind}/preview
GET  /api/v1/configs/automation/{name}/triggers
```

重命名的请求体为 `{"name":"new_name"}`。目录和签到历史随之移动，已有目标不会被覆盖。
监控和自动化预览传入 `config`、`chat_id`、`text` 及可选的 `sender`、`is_self`、
`is_sender_chat`、`reply_to_me`、`reply_to_message_id`。设为 `is_sender_chat=true` 时模拟频道身份，忽略个人发送者和本人标记。
监控预览的 `reply_to_message` 表示在当前目标发送回复时是否引用原消息。已启用引用回复、来源和目标分别使用数字 ID 和用户名时，返回 `null`，表示离线无法确定是否为同一对话。自动化预览仅列出适用于消息触发器的动作。
预览只匹配和渲染监控模板，不创建客户端或执行处理器。
触发统计返回用户、规则、触发器、启用状态、计数、结果、上次和下次时间，不返回持久化变量。

正在运行的配置默认拒绝写入，返回 `409`。`PUT` 带 `restart=true` 时先校验，再暂停使用该配置
的运行中持久任务，原子写入后恢复。已有手动暂停项可修改配置，保留暂停状态。
一次性任务和停止中的任务需等待结束。删除和重命名要求使用该配置的任务都已停止。

控制台先展示当前类型的配置列表，再加载选中的配置。单份配置加载失败时清空编辑区，
保留列表，用户仍可打开其他配置或新建配置。

### 8.3 账户、Folder、用户、记录和日志

```text
GET /api/v1/accounts
POST /api/v1/accounts/login
POST /api/v1/accounts/login/{login_id}
DELETE /api/v1/accounts/login/{login_id}
POST /api/v1/accounts/check
POST /api/v1/accounts/logout
GET /api/v1/folders?account=my_account
POST /api/v1/folders/refresh
GET /api/v1/chats?account=my_account
POST /api/v1/chats/refresh
GET /api/v1/users
GET /api/v1/users/{user_id}/chats
GET /api/v1/sign-records
GET /api/v1/sign-records/stats
POST /api/v1/sign-records/migrate
DELETE /api/v1/sign-records?before=2026-01-01
DELETE /api/v1/users/{user_id}/cache
DELETE /api/v1/task-history
GET /api/v1/logs
GET /api/v1/logs/{log_name}?tail=200
```

`accounts/login` 接收 `account` 和 `phone` 或 `session_string`，替换已有账户需提供
`replace: true`。返回的 `step` 为 `code` 或 `password` 时向对应的 `login_id` 提交
`{"value":"…"}`，直到 `step` 为 `done`。验证码和密码不写入文件。等待验证的连接在
取消、空闲 5 分钟或服务退出时释放。成功后按当前模式保存会话。检查和登出接口接收
`account`。固定会话仅支持检查，使用中的会话不可替换或登出。

用户缓存写入失败只记录警告，账户检查直接返回 Telegram 查询结果。新增内存账户时
不占用同名文件会话的锁，替换时仍检查原授权的租约。退出内存账户时，如果 Telegram
确认授权已失效，服务会移除使用该授权的所有别名。网络错误时保留账户供重试。

`accounts` 返回 `default_account`、`fixed`、`in_memory`、`accounts` 和可用的 `profiles`，后者按账户名
提供缓存的 Telegram 用户 ID、显示名称和用户名。普通模式仅列出 `.session`，
不读取文件内容或跟随符号链接。内存模式仅列出当前进程已登录的账户。指定会话字符串时只返回绑定账户，
指定其他账户返回 422。

`GET /folders` 仅读取缓存，不创建 Telegram Client。返回 `updated_at` 和 `folders`。
时间为 `null` 表示尚无缓存；有效时间和空数组表示已获取但没有普通 Folder。
`GET /chats` 按账户读取 `users/<user_id>/latest_chats.json`，返回 `chats` 和文件修改时间
`updated_at`，不连接 Telegram。尚未绑定用户或没有可用缓存时，时间为 `null`。
有效的空列表也有更新时间。账户页仅在没有缓存或手动刷新时向 Telegram 请求最近对话，
关闭并重开弹窗会复用同一账户尚未完成的请求。签到配置选择器默认仅读取缓存。

`POST /chats/refresh` 接受 `account`、`num_of_dialogs`（默认 50）和可选的 `folder`。
返回对话列表。该接口和任务扫描最近对话时都会原子更新 `latest_chats.json`，指定 Folder
时保留原文件。`GET /users/{user_id}/chats` 继续返回纯列表。论坛群的话题使用
`GET /actions/topics` 单独获取，不触发最近对话扫描。内存客户端在对话发现时保留
论坛的 peer 信息，重连后复用。该信息不写入对话缓存，也不返回给浏览器。
此处选择已删除的 Folder 会报错，
签到执行仍沿用跳过失效 Folder 的策略。

`POST /folders/refresh` 接受 `{"account":"my_account"}`，传 `{}` 时使用默认账户。
刷新使用非交互客户端、会话租约、限流和请求超时。刷新成功后返回与 GET 相同的结构。
Folder 只包含 `id`、`name`、`dynamic_rules`、`chat_count`。计数合并手动添加和置顶的对话并去重，
动态规则的计数为 `null`。

工作目录中的 `users/.accounts/` 保存会话到用户的映射，文件名使用会话标识摘要。
`users/<user_id>/folders.json` 原子保存 Folder 快照。主动刷新、CLI 列表查询和显式
Folder 发现共用此缓存。无后台刷新或强制过期。Telegram 查询失败时保留上次成功的快照。
控制台切换账户后清空选择并忽略过期响应，同账户刷新后按 ID 恢复选择。若该 ID 不再可选，
用户需重新选择 Folder 或主动选择最近对话。

签到记录优先读取 SQLite，并继续兼容未迁移的 `sign_record.json`。支持 `task_name` 与 `user_id` 查询参数。
`sign_stats` 按任务、用户、服务端日期累计实际尝试和成功的对话数，全失败也计入，旧记录不回填。
`stats` 返回服务端日期和各组统计，传 `today_only=true` 只取当天。

迁移接口可传 `legacy_user_id` 指定无用户目录的旧记录归属。保留 JSON 和已有 SQLite 数据。
按日期清理只删除指定日期前的 SQLite 数据，保留每个任务和用户最近一条签到记录。
用户缓存清理仅删除对应资料、最近对话、Folder 和账户缓存映射。任务历史清理移除已结束的
运行记录和单次日志，不影响当前任务和签到记录。

### 8.4 任务控制与状态

```text
GET    /api/v1/tasks
POST   /api/v1/tasks
GET    /api/v1/tasks/{task_id}
GET    /api/v1/tasks/{task_id}/logs?tail=500
POST   /api/v1/tasks/{task_id}/stop
POST   /api/v1/tasks/{task_id}/pause
POST   /api/v1/tasks/{task_id}/resume
POST   /api/v1/tasks/{task_id}/restart
POST   /api/v1/tasks/{task_id}/retry-failed
```

使用显式的 `stop` 动作而不是 `DELETE`，因为停止后的任务记录仍会在保留期内用于
查询终态和错误信息。停止接口是幂等的：任务已处于终态时返回当前记录，任务不存在
时返回 `404`。

`pause` 和 `resume` 在当前服务内保留持久任务 ID。恢复重新读取配置并执行启动触发器。
`restart` 使用原参数创建新运行。`next_run_at` 展示签到的实际下次计划时间或自动化最早的定时触发时间。
`can_retry` 为真时可调用 `retry-failed`，返回 `202`。等待调度的签到任务由原 Worker 处理重试，
已结束任务会创建一次性任务。重试按配置序号、聊天 ID 和话题核对目标，再完整执行这些目标的动作。

启动请求示例：

```json
{
  "kind": "automation",
  "task_name": "my_automation",
  "account": "my_account",
  "num_of_dialogs": 20,
  "folder": "Sign"
}
```

`folder` 为可选字段，语义等价于 CLI 的 `--from-folder`，可填 Folder 名称或 ID。
每次显式指定时都重新查询 Folder，不受登录缓存影响。此时只加载手动添加或置顶的对话，
`num_of_dialogs` 不再生效。仅签到任务在指定 Folder 不存在时记录 WARNING，并在任务
`warning` 中提示重新选择。跳过发现后直接使用配置的 `chat_id`，不调用 `GetDialogs`，
不覆盖上次的对话列表。单次签到仍按实际动作结果判定，持续任务继续调度。
登录、监控、自动化保留原有缺失报错。重名或包含动态规则会在任务运行时报 `ChatFolderError`，
任务状态变为 `failed`。
`run-once` 请求同样支持 `folder`，任务的创建响应与查询接口会回显该字段。

### 8.5 一次性操作

```text
POST /api/v1/actions/run-once
GET  /api/v1/actions/preview-schedule
POST /api/v1/actions/send-text
POST /api/v1/actions/send-dice
GET  /api/v1/actions/topics
GET  /api/v1/actions/members
POST /api/v1/actions/schedule-messages
GET  /api/v1/actions/scheduled-messages
```

不提供“执行任意 CLI 命令”或“执行任意 Python 函数”的通用接口。

`run-once` 和被转为任务执行的批量操作返回 `202`，响应中的 `id` 作为 `task_id` 通过
`GET /api/v1/tasks/{task_id}` 查询；其余接口同步返回业务结果。

`preview-schedule` 接收 `expression`，返回服务端时区及未来五次 Cron 时间，不含随机延迟。
`daily=true` 时同时接受签到时间，例如 `06:30`。

### 8.6 设置

```text
GET    /api/v1/settings
PUT    /api/v1/settings
PUT    /api/v1/settings/ai
DELETE /api/v1/settings/ai
POST   /api/v1/settings/token
```

`server_settings.json` 保存 `default_account`、`log_level` 和代理。显式启动参数与环境变量优先。
省略 `proxy` 保留原值，空串清除，重启服务后生效。默认账户和日志级别立即生效。
工作和会话目录只读。AI 复用 `.openai_config.json`，地址相同时空密钥保留原值，地址变化需提交新密钥。
设置查询不回传 AI 密钥、代理凭据和 Token。仅允许轮换文件管理的 Token，
原子写入成功后立即失效旧值，新值只在轮换响应中展示，响应禁用缓存。

## 9. 配置与数据访问

API Server 的 `workdir` 只能通过启动参数或环境变量指定：

```sh
tg-signer --workdir .signer serve
```

客户端不能通过请求切换任意 workdir。

配置写入要求：

- 继续使用 `SignConfigV3.load()`、`MonitorConfig.load()` 等兼容加载链。
- 保存前完成 Pydantic 校验。
- 使用临时文件和 `os.replace()` 原子替换。
- 配置名不得为空、`.`、`..`，不得包含路径分隔符。
- 解析后的目标路径必须仍位于对应配置根目录。

日志接口要求：

- `GET /api/v1/tasks/{task_id}/logs` 返回 `task_id`、`status` 和按发生顺序排列的 `lines`。
  每次运行单独保留最近 500 条状态变化、业务进度和脱敏错误，`tail` 范围为 1 到 500，
  默认 500。历史记录被清理后返回 404。任务列表不携带日志内容。
- 控制台从任务列表或概览打开单次运行日志，默认每 4 秒刷新。任务结束或关闭弹窗后停止轮询。
- 每个服务实例在内存中分别保存最近 2,000 条签到进度和任务状态，重启时清空。
- `signer.log` 仅接收托管签到 Worker 主动上报的业务进度，包含时间、级别、账户、任务、
  聊天、动作类型、汇总与下次执行时间。动作正文、收到的消息和原始异常不进入此日志。
- `tasks.log` 记录 UTC 时间、任务 ID、类型、模式和状态。
- 全局日志接口的 `tail` 取值范围为 1 到 2,000，默认 200。其他日志名返回 404。
- 原始诊断日志只供本机排查，API 不枚举或读取磁盘文件，即使存在同名文件。

## 10. 进程冲突处理

进程冲突分为“同一工作目录被多个 Server 管理”和“同一 Telegram session 被多个
进程连接”两类，不能只用一个 `<workdir>/server.lock` 同时表达。

### 10.1 Server 实例锁

Server 在整个 lifespan 内持有 `<workdir>/server.lock`，用于保证同一个 workdir 只有
一个 API Server 管理配置、记录和任务表。配置写命令发现锁存在时，提示通过 API
修改；只读取本地配置或签到记录的命令可以继续执行。

### 10.2 Telegram Session Lease

Telegram Client 的跨进程排他键与现有 Client 注册表一致：文件 session 使用
`(resolved_session_dir, account)`；如果直接使用 session string，则对 session string
计算不可逆摘要作为键，原文不得写入锁文件或日志。

- 锁文件放在 session 根目录的专用锁目录中，例如
  `<session_dir>/.tg-signer-locks/<session-key-hash>.lock`，不能放在 workdir 中。
- Server 中同一 session 的多个任务通过进程内引用计数共享 Lease：第一个任务启动
  前获取，最后一个任务清理后释放。
- 独立 CLI 中任何需要创建 Telegram Client 的命令都必须获取同一 Lease，包括
  login/logout、run/run-once、monitor、automation、消息发送和 Telegram 查询。
- 客户端启动被取消或失败时，按初始化状态停止客户端或断开连接，清理后再释放租约。
- 获取失败时不得尝试连接，提示用户改用 `tg-signer server ...` 或先停止 Server
  中使用该 session 的任务。
- 纯本地的配置、记录和版本查询不需要 Session Lease。

两类锁都使用操作系统文件锁，不使用只记录 PID 的标记文件。进程内再配合引用计数，
避免同一 Server 中共享 Client 的多个任务互相误释放锁。

## 11. 安全边界

- 默认监听 `127.0.0.1`。
- 除 `/api/v1/health/live` 和 `/api/v1/health/ready` 外，所有接口在 loopback 和
  非 loopback 下都必须鉴权。
- Token 配置优先级为 `TG_SIGNER_API_TOKEN`、`TG_SIGNER_API_TOKEN_FILE`、
  `<workdir>/api.token`。
- 前两项都未配置时，Server 首次启动自动生成 `<workdir>/api.token`；文件权限仅允许
  当前用户读取和写入。如果平台无法保证权限，Server 拒绝启动并提示显式配置。
- 使用 `Authorization: Bearer <token>`，服务端用 `secrets.compare_digest()` 比较。
- CORS 默认关闭；启用 Web 时只允许明确配置的来源。
- `/console/` 静态外壳可以匿名加载，但所有业务数据仍通过要求 Bearer Token 的 API
  获取。页面不把 Token 放入 URL。仅在用户勾选「在此浏览器记住 Token」并验证成功后，
  才将 Token 保存到同源的 `localStorage`。自动连接不回填输入框或改变保存方式。
  「更换 Token」会清除当前标签页和浏览器的保存值，401 仅清除本次认证失败的 Token。
- Console 静态响应设置 CSP、`Referrer-Policy: no-referrer` 和
  `X-Content-Type-Options: nosniff`。
- `/docs` 和 `/openapi.json` 同样需要鉴权，或允许通过启动配置关闭。
- 非 loopback 部署必须位于可信私网，或通过反向代理提供 TLS；Bearer Token 不能在
  不可信网络上通过明文 HTTP 传输。
- API 响应不返回 session string、OpenAI Key、代理密码或完整服务器文件路径。
- 不允许 API 修改 `session_dir`、`workdir` 和任意日志路径。
- 健康检查只返回运行状态和版本，不返回账户、任务、路径或配置详情。

## 12. 依赖调整

建议依赖结构：

```toml
[project.optional-dependencies]
api = [
    "fastapi",
    "uvicorn",
]
```

项目直接发出的 HTTP 请求统一使用基础依赖 `httpx2`。OpenAI SDK 自行选择内部传输层，
离线测试通过本机 HTTP 响应验证 SDK，项目代码及测试均无需直接导入 `httpx`。

HTTPX2 迁移必须作为一个原子步骤同步完成：

- 将现有 `import httpx` 和 `from httpx import ...` 全部改为 `httpx2`。
- 将现有 `httpx.AsyncClient` 等类型和异常改为对应的 `httpx2` 类型。
- 新增 Server CLI 客户端时直接使用 `httpx2`。
- 同一代码路径不混用 `httpx` 与 `httpx2` 的 Client、Response 和异常类型。
- 检查超时、代理、系统 trust store、logger 名称和测试 mock 是否与当前 HTTPX2
  行为一致。
- 依赖声明、所有直接导入和对应测试在同一次变更中提交，不能依赖其他包间接安装
  `httpx` 维持运行。

`serve` 对 FastAPI/Uvicorn 使用延迟导入。未安装 `[api]` 时输出明确提示：

```sh
python -m pip install -e ".[api]"
```

NiceGUI 移除后删除：

- `gui = ["nicegui"]`。
- `tg_signer/webui/app.py`。
- `tg_signer/webui/interactive.py`。
- 仅用于 NiceGUI JSON editor 的 schema 清理逻辑。

`webui/data.py` 中仍有价值的数据操作先迁移到 `services.py`，再删除 `webui` 包。

## 13. Docker 与发布

- GHCR 每个版本发布一个多架构镜像 `ghcr.io/amchii/tg-signer:<tag>`，包含 CLI、API Server 和 Web 控制台。只有稳定版更新 `latest`。
- 默认启动 `tg-signer serve --host 0.0.0.0 --port 8080`，健康检查使用 `/api/v1/health/ready`。
- 可通过 `TG_SIGNER_API_TOKEN` 或 `TG_SIGNER_API_TOKEN_FILE` 指定 Token，默认在工作目录生成 `api.token`。
- 覆盖默认命令运行长期 CLI 任务时，使用 `docker run --no-healthcheck` 关闭 HTTP 健康检查。

## 14. 测试范围

### 14.1 Service 测试

- signer/monitor 配置 CRUD 和旧版本迁移。
- 非法配置名和路径穿越。
- SQLite 记录优先及旧 JSON 兼容读取。
- 日志白名单和 tail 上限。

### 14.2 API 测试

- 健康检查匿名可访问；其他接口覆盖 Token 缺失、错误和正确场景。
- 请求校验和统一错误结构。
- 配置、用户、记录和日志接口。
- 运行中配置的更新和删除返回 `409`。
- 一次性操作成功、Telegram 异常和超时。
- Console 根路径重定向、静态资源、Content-Type 和安全响应头。
- 可选的 `tests/test_console_browser.py` 使用 Playwright 和 Chromium，浏览器请求由本地
  `TestClient` 处理，Telegram 会话使用离线设施。测试环境安装 `playwright` 并运行
  `playwright install chromium`，或设置 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向现有 Chromium。
  未安装 Playwright 时跳过，YAML 用例另需 PyYAML。

大部分 API 测试直接调用 ASGI 应用，不连接真实 Telegram。另增加一个 Uvicorn
子进程冒烟测试，覆盖启动、ready、固定单 worker、SIGTERM 和 lifespan 清理。

### 14.3 TaskManager 测试

- 启动、重复启动、停止和异常状态。
- 一次性任务的 `completed/result/finished_at`。
- 终态任务按数量和时间清理。
- worker 停止时 handler 和子任务清理。
- FastAPI lifespan 关闭时批量清理。
- 重启后恢复活跃持久任务，保留旧日志，排除一次性任务、已请求停止或已结束的任务。
- 同账户多个任务共享 Client。

### 14.4 CLI 测试

- 现有 CLI 命令行为不变。
- `serve` 参数正确传给 Uvicorn。
- `server` 命令使用 `httpx2` 发出正确请求。
- API 错误正确转换为 CLI 非零退出码和可读提示。
- `run-once` 等任务型命令正确轮询到终态。
- Server 实例锁存在时拒绝本地配置写入。
- Session Lease 存在时，所有需要 Telegram Client 的本地命令都拒绝冲突。
- 纯本地只读命令不受 Session Lease 影响。

### 14.5 Worker 与进程锁测试

- signer 每轮 cron 活跃执行只注册一次 handler，退出 Client 上下文后完整移除，多轮执行
  不会累积 handler。
- 模拟清理延迟，在 worker 被取消时验证旧回调已失效，随后由 Client 完成移除。
- monitor/automation 停止后移除 handler 并等待所有子任务结束。
- worker 和 Client 在当前运行事件循环中创建和关闭。
- 两个不同 workdir 使用相同 `(session_dir, account)` 时仍会发生锁冲突。
- 同一 Server 内共享 session 的多个任务只持有一个进程级 Lease，最后一个任务退出
  后才释放。

## 15. 实施顺序

1. 原子完成 HTTPX2 依赖、直接导入和测试迁移。
2. 从 `webui/data.py` 提取 `services.py`，补齐原子写入和路径安全测试。
3. 实现 Server 实例锁、Session Lease 及现有 CLI 的冲突检查。
4. 实现 FastAPI 应用工厂、lifespan、鉴权、健康检查和只读接口。
5. 实现配置写接口，并定义运行中配置返回 `409`。
6. 改造 worker 停止和清理机制，实现内存 `TaskManager`。
7. 增加一次性操作和持续任务 API。
8. 增加 `serve` 与 `server` CLI 命令及 Uvicorn 进程冒烟测试。
9. 更新 Docker、README、README_EN 和发布工作流。
10. 删除 NiceGUI 依赖及 `webui` 页面代码。
11. 如仍需要图形界面，再增加独立静态 Web 前端。

## 16. 验收标准

- 未启动 API Server 时，当前 CLI 命令仍可独立运行。
- API Server 运行时可以查询、启动和停止 signer/monitor/automation。
- API 可以执行单次签到和消息类操作。
- 一次性任务能区分 `completed`、`stopped` 和 `failed`，并能查询结束时间与结果。
- Server 关闭后无遗留 Telegram handler、timer task 或未关闭 Client。
- Server 重启后只恢复退出前仍在运行的持久任务，单个任务失败不影响其余任务。
- 相同 Telegram session 不能被 Server 与独立 CLI 或两个 Server 进程同时使用。
- 除健康检查外的 API 在 loopback 下也必须通过 Token 鉴权。
- API 不允许任意 workdir、配置路径或日志路径访问。
- 项目不再安装或导入 NiceGUI。
- 项目 HTTP 客户端统一使用 `httpx2`。
- Ruff、格式化和完整 pytest 测试通过。
