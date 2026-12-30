# 仓库协作指南

## 交流与工作方式

- 默认根据沟通对象使用的语言进行交流和解释改动；对方明确指定语言时，遵循其要求。新增文档沿用目标文档或项目的语言约定，代码标识符沿用项目现有命名风格。
- 修改前先阅读相关实现、测试和文档，优先沿用现有结构，保持改动聚焦。
- 保留用户已有的修改，不擅自重置工作区、回滚无关文件或执行提交、推送、发布。
- 完成后简要说明改动内容、验证结果，以及尚未验证的部分。
- 涉及外部依赖时，说明实际接入情况、运行前提，以及哪些环节仅做了本地验证或使用了模拟对象。

## 项目概况

`tg-signer` 是 Telegram 自动化工具，提供定时签到、消息监控、转发、自动回复、规则引擎和可选的 API Server 与 Web 控制台。

- Python 最低版本为 3.10，持续集成覆盖 3.10 至 3.15，新增代码需保持兼容。
- 命令行使用 Click，配置使用 Pydantic，Telegram 客户端依赖 Kurigram，但导入名仍为 `pyrogram`。
- API Server 使用 FastAPI 和 Uvicorn，每个工作目录只允许一个单 worker 服务进程。常规 CLI 命令应能在未安装 API 依赖时独立运行。
- `tg-signer serve` 启动服务，内置控制台和 `tg-signer server` 子命令通过 HTTP 管理任务。服务重启时从工作目录的 `active_tasks.json` 自动恢复运行中的持久任务，一次性任务不恢复。
- 依赖和工具配置以 `pyproject.toml` 为准，测试矩阵见 `tox.ini` 和 `.github/workflows/test.yml`。

## 主要目录与文件

| 路径 | 职责 |
| --- | --- |
| `tg_signer/__main__.py` | `tg-signer` 命令入口 |
| `tg_signer/cli/` | 签到、监控、自动化等命令行接口 |
| `tg_signer/core.py` | 客户端管理、签到和监控核心逻辑 |
| `tg_signer/config.py` | 配置模型、校验及版本转换 |
| `tg_signer/automation/` | 自动化模型、规则引擎和处理器 |
| `tg_signer/sign_record_store.py` | 签到记录存储 |
| `tg_signer/_kurigram/` | Kurigram 扩展及兼容补丁 |
| `tg_signer/ai_tools.py` | 大模型调用相关逻辑 |
| `tg_signer/api/`、`tg_signer/api_client.py` | FastAPI 应用、鉴权、路由和命令行 HTTP 客户端 |
| `tg_signer/console/` | 内置 Web 控制台静态资源 |
| `tg_signer/services.py` | 配置、用户缓存、签到记录和日志访问 |
| `tg_signer/task_manager.py` | 进程内一次性和持续任务的生命周期管理 |
| `tg_signer/locks.py` | 服务实例锁和 Telegram 会话租约 |
| `tg_signer/notification/` | 通知渠道 |
| `tests/` | 自动化测试及离线 Telegram 测试设施 |
| `docs/` | 自动化规则设计与使用说明、API Server 设计文档 |
| `docker/` | 镜像构建、部署配置及说明 |
| `README.md`、`README_EN.md` | 中文和英文使用说明 |

## 环境与常用命令

执行 Python 命令前，优先检查并使用仓库中的 `.venv` 或 `venv`，不要直接使用系统 Python。以下示例采用 `.venv`，若实际使用 `venv`，相应替换路径。

使用 uv 初始化或同步开发环境：

```sh
uv sync --group dev
# 需要开发 API Server 或 YAML 配置功能时，按需安装可选依赖
uv sync --group dev --extra api --extra yaml
# 运行控制台浏览器测试时
uv sync --group dev --group browser --extra api --extra yaml
.venv/bin/python -m playwright install --only-shell chromium
```

常用检查命令：

```sh
# 静态检查
.venv/bin/python -m ruff check
# 格式检查；修改格式时仅对涉及的文件运行 ruff format
.venv/bin/python -m ruff format --check tg_signer/ tests/
# 完整测试，包含已安装的可选浏览器测试
.venv/bin/python -m pytest -W=ignore::DeprecationWarning:pyrogram.sync -vv tests/
# tox 在六个 Python 版本上跑常规测试。CI 另外在 Python 3.14 上跑一次浏览器测试
.venv/bin/python -m tox
# 针对性测试示例
.venv/bin/python -m pytest tests/test_automation_engine.py
```

按改动范围选择检查：纯文档修改核对内容和命令即可；代码修改先运行相关测试，涉及公共接口、配置迁移或客户端生命周期时运行完整测试。不要顺带格式化无关文件。

## 实现约定

- 保持实现简单直接，不要过度防御；依据明确需求和实际代码行为做设计，不凭假设增加业务限制、额外校验或复杂兜底。
- 使用四空格缩进，遵循现有类型注解和异步代码风格；Ruff 行宽配置为 88，具体检查规则以项目配置为准。
- 调整命令行参数时，检查 Click 定义、对应测试、帮助文本及文档示例，保留已有别名和兼容行为。
- 调整配置模型时，保留 `BaseJSONConfig.load()` 对历史版本的转换，特别是 `SignConfigV1/V2/V3`，并检查默认值、序列化和控制台的相关处理。
- FastAPI 路由只负责鉴权、解析参数、调用服务和转换响应。共享数据访问放在 `services.py`，任务生命周期交给 `TaskManager`。
- 修改客户端或异步逻辑时，关注事件循环、客户端复用、锁、引用计数和资源释放，复用现有管理方式。
- Telegram 调用复用 `BaseUserWorker._call_telegram_api()`、`get_client()` 和 `get_proxy()`，保留统一限流和 FloodWait 处理。
- 签到记录通过 `SignRecordStore` 写入工作目录下的 `data.sqlite3`，旧版 `sign_record.json` 仅用于兼容读取和迁移。修改迁移逻辑时验证边界和重复执行行为。
- 新增规则优先放在 `automation`，保留 `monitor` 的 CLI 和 API 兼容性。同时检查模型定义、处理器注册、引擎执行及对应使用说明。
- 修改公开用法时同步维护中英文 README；自动化功能的详细说明位于 `docs/automation_usage.md`。
- 仅在任务需要时修改依赖、版本号、发布配置或兼容补丁。

## 测试与本地数据

- 测试放在 `tests/` 下，沿用 `test_*.py` 命名；异步测试使用 pytest-asyncio。
- 优先复用 `tests/conftest.py` 中的 `signer_factory`、`telegram_server` 和 `tests/telegram.py` 中的测试对象，在临时目录中读写数据。
- Telegram 相关测试应使用离线设施或模拟网络边界；常规验证不应登录真实账号、发送真实消息或启动长期任务。
- 根目录的 `_test*.py` 属于本地脚本，不作为标准测试入口，不在未检查内容时批量执行。
- `.env`、`*.session`、`*.session_string`、`.signer/`、`.monitor/`、日志及本地数据库可能包含凭据或真实运行数据。不要为了了解项目而读取、输出、覆盖或提交这些内容；任务确需处理时限制范围，并对展示内容脱敏。
- 不修改虚拟环境、缓存、`*.egg-info/` 等生成内容来实现功能；应修改对应源码或配置。
