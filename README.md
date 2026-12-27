## Telegram每日自动签到/个人、群组、频道消息监控与自动回复

[English](./README_EN.md)

### 功能

- 每日定时和随机误差时间签到
- 根据配置的文本点击键盘
- 调用AI进行图片识别并点击键盘
- 个人、群组、频道消息监控、转发与自动回复
- 根据配置执行动作流
- 自动化规则引擎（message/timer/startup 触发 + handler 链）

  **...**

### 安装

需要Python3.10及以上

```sh
pip install -U tg-signer
```

或者为了提升程序速度：

```sh
pip install "tg-signer[speedup]"
```

启用 YAML 配置支持：

```sh
pip install "tg-signer[yaml]"
```

启用 API Server：

```sh
pip install "tg-signer[api]"
# 需要用控制台编辑 YAML 自动化配置时
pip install "tg-signer[api,yaml]"
```


### Docker

#### GitHub Container Registry
`ghcr.io/amchii/tg-signer:<tag>` 包含 CLI、API Server 和 Web 控制台。
容器默认在 `8080` 端口启动 API Server。要单独运行 CLI，在镜像名后追加命令，例如 `tg-signer list`。
运行长期 CLI 任务时，在镜像名前加 `--no-healthcheck` 关闭 HTTP 健康检查。

只有稳定版会更新 `latest`。从 `0.10.0b1` 升级到后续版本时，请去掉镜像标签的 `-api` 后缀。

#### 本地
如果需要自行构建镜像，本地 build 方式仍然保留，见 [docker](./docker) 目录下的 Dockerfile 和 [README](./docker/README.md) 。

### 使用方法

```
Usage: tg-signer [OPTIONS] COMMAND [ARGS]...

  使用<子命令> --help查看使用说明

子命令别名:
  run_once -> run-once
  send_text -> send-text

Options:
  -l, --log-level [debug|info|warn|error]
                                  日志等级, `debug`, `info`, `warn`, `error`
                                  [default: info]
  --log-file PATH                 日志文件路径, 可以是相对路径  [default: logs/tg-
                                  signer.log]
  --log-dir PATH                  日志文件目录, 可以是相对路径  [default: logs]
  -p, --proxy TEXT                代理地址, 例如: socks5://127.0.0.1:1080,
                                  会覆盖环境变量`TG_PROXY`的值  [env var: TG_PROXY]
  --session_dir PATH              存储TG Sessions的目录, 可以是相对路径  [default: .]
  -a, --account TEXT              自定义账号名称，对应session文件名为<account>.session  [env
                                  var: TG_ACCOUNT; default: my_account]
  -w, --workdir PATH              tg-signer工作目录，用于存储配置和签到记录等  [default:
                                  .signer]
  --session-string TEXT           Telegram Session String,
                                  会覆盖环境变量`TG_SESSION_STRING`的值  [env var:
                                  TG_SESSION_STRING]
  --in-memory                     会话仅在当前进程内有效，不写入会话文件
  --help                          Show this message and exit.

Commands:
  export                  导出配置，默认为输出到终端。
  import                  导入配置，默认为从终端读取。
  list                    列出已有配置
  list-members            查询聊天（群或频道）的成员, 频道需要管理员权限
  list-folders            列出 Telegram 普通对话 Folder
  list-sign-records       列出最近N条签到记录
  list-topics             列出群组话题ID（message_thread_id）
  list-schedule-messages  显示已配置的定时消息
  llm-config              配置大模型API
  login                   登录账号（用于获取session）
  migrate-sign-records    将签到记录从 JSON 迁移到 SQLite（默认保留原...
  logout                  登出账号并删除session文件
  automation              配置和运行自动化规则（推荐，覆盖monitor能力）
  monitor                 配置和运行监控
  multi-run               使用一套配置同时运行多个账号
  reconfig                重新配置
  run                     根据任务配置运行签到
  run-once                运行一次签到任务，即使该签到任务今日已执行过
  schedule-messages       批量配置Telegram自带的定时发送消息功能
  send-dice               发送一次DICE消息, 请确保当前会话已经"见过"该`chat_id`。...
  send-text               发送一次文本消息, 请确保当前会话已经"见过"该`chat_id`
  serve                   启动 FastAPI/Uvicorn API Server
  server                  调用正在运行的 API Server
  version                 Show version
  webgui                  已弃用：启动 API Server，请改用 `tg-signer serve`

```

例如:

```sh
tg-signer run
tg-signer run my_sign  # 不询问，直接运行'my_sign'任务
tg-signer run-once my_sign  # 直接运行一次'my_sign'任务
tg-signer list-folders  # 列出 Telegram 普通 Folder 的 ID、名称和显式对话数量
tg-signer login --from-folder Sign  # 登录账号并从 Sign Folder 发现对话
tg-signer run --from-folder Sign my_sign  # 从 Sign Folder 发现对话后运行任务
tg-signer list-sign-records linuxdo -n 5  # 查看任务 linuxdo 最近 5 条签到记录
tg-signer migrate-sign-records  # 将.signer/signs 下的签到记录迁移到 SQLite
tg-signer send-text 8671234001 /test  # 向chat_id为'8671234001'的聊天发送'/test'文本
tg-signer send-text @neo /test  # 向username为'@neo'的聊天发送'/test'文本
tg-signer send-text --message-thread-id 1 -- -1003763902761 checkin  # 发送到群组话题(message_thread_id=1)
tg-signer send-text -- -10006758812 浇水  # 对于负数需要使用POSIX风格，在短横线'-'前方加上'--'
tg-signer send-text --delete-after 1 8671234001 /test  # 向chat_id为'8671234001'的聊天发送'/test'文本, 并在1秒后删除发送的消息
tg-signer list-members --chat_id -1001680975844 --admin  # 列出频道的管理员
tg-signer list-topics --chat_id -1003763902761 --limit 50  # 列出群组话题及message_thread_id
tg-signer schedule-messages --crontab '0 0 * * *' --next-times 10 -- -1001680975844 你好  # 在未来10天的每天0点向'-1001680975844'发送消息
tg-signer schedule-messages --crontab '0 0 * * *' --next-times 3 --message-thread-id 1 -- -1003763902761 你好  # 配置群组话题的定时消息
tg-signer automation init my_auto  # 初始化自动化模板
tg-signer automation run my_auto  # 运行自动化任务
tg-signer monitor run  # 配置个人、群组、频道消息监控与自动回复
tg-signer multi-run -a account_a -a account_b same_task  # 使用'same_task'的配置同时运行'account_a'和'account_b'两个账号
TG_SIGNER_API_TOKEN=change-me tg-signer serve  # 启动 API Server
TG_SIGNER_API_TOKEN=change-me tg-signer server tasks  # 查询 Server 托管任务
```

### API Server

API Server 与签到、监控和自动化任务运行在同一个进程，固定使用一个 Uvicorn
worker。现有 CLI 命令仍直接执行，不要求 Server 已启动；`server` 命令组才会通过
HTTP 控制 Server 中的一次性或持续任务。

```sh
export TG_SIGNER_API_TOKEN=change-me
tg-signer serve --host 127.0.0.1 --port 8080

tg-signer server tasks
tg-signer server start signer my_sign
tg-signer server start monitor my_monitor
tg-signer server start automation my_auto --from-folder Sign
tg-signer server run-once my_sign --from-folder 7
tg-signer server stop <task_id>
```

服务启动后，在控制台「账户」添加本地账户名称，用手机号、验证码和可选的两步验证密码登录，
或导入 Kurigram Session String。仅在可信本机或 HTTPS 服务上提交凭据。可以检查登录状态、
重新登录或退出登录（撤销该会话）。更换或退出会话前应停止使用它的任务。
普通模式也可使用同一会话目录运行 `tg-signer login`。
服务端不读取终端输入。使用 AI 的任务需先在「设置 → 大模型」保存配置，也可设置
`OPENAI_API_KEY` 或运行 `tg-signer llm-config`。缺少配置或登录失效时，任务会报告错误。
Telegram 授权失效会终止本轮执行，不会重放已执行的动作。

- 普通模式仅将 Telegram 会话保存到 `<账户名>.session`。
- `tg-signer --in-memory serve` 在当前服务进程中保留登录，重启后需重新登录。
  单独执行 `tg-signer --in-memory login` 的授权不会传给其他命令或服务。
  退出登录会移除共用该授权的所有账户别名。授权已失效时也可退出，网络错误时保留账户。
- 可用 `--session-string` 或 `TG_SESSION_STRING` 显式提供授权。旧 `.session_string`
  文件不再自动读取、写入或删除。已有会话字符串可在控制台导入。

这些选项仅控制 Telegram 会话，配置、用户缓存和签到记录仍保存在工作目录。

在「账户」点击账户名或「最近对话」，优先显示 `users/<user_id>/latest_chats.json`
中的对话和文件更新时间。可按名称、用户名或 ID 搜索。没有缓存或点击「刷新」时，
控制台才从 Telegram 获取最近 50 个对话。任务扫描最近对话也会按指定数量更新这个文件。
指定 Folder 时不会覆盖最近对话。如果升级后仍看到旧版缓存的 Folder 内容，点击一次「刷新」即可。

首次使用时可从「概览」直接登录，也可以先试填配置。在配置中选择对话或成员时，
如果尚未添加账户，可就地登录并继续选择，草稿会保留。
对话选择器优先显示缓存，没有缓存时从 Telegram 获取最近 50 个对话。可按名称、用户名或 ID 搜索，
也可刷新列表或指定 Folder。「配置 → 签到」中选中论坛群后还可选择话题。
内存模式下，服务重启后若从旧缓存选择论坛群时无法加载话题，请刷新该群所在的对话列表。
添加后请填写实际签到动作。账户和 Folder 用于发现对话，启动时仍可单独选择。

在控制台的「启动任务」窗口选择已保存的配置和执行账户，核对执行预览。只有一份同类型配置时，
系统会自动选中。没有配置或账户时，可从窗口进入新建配置或登录流程。提交后可以从配置页
直接打开本次运行日志，多个账户的运行结果可在「任务」查看。普通模式列出会话目录中的 `.session` 文件，
`--in-memory` 模式列出当前服务进程中的账户。默认账户会优先选中，文件存在不代表
登录仍有效。启动服务时显式传入会话字符串会固定账户，此时 API 拒绝切换为其他账户。
服务启动不等待 Telegram 连接。打开任务弹窗和切换账户时，控制台从本地缓存显示
账户昵称、用户名、Folder 列表和上次更新时间。展开「查找对话的范围」可调整扫描数量或选择文件夹。
首次没有缓存时，点击“刷新”从 Telegram
获取，或直接不选 Folder。刷新失败时保留旧缓存。切换账户会清空选择，同一账户刷新时
保留原 Folder ID。如果它已经删除或变为动态规则 Folder，提交前请重新选择。

使用相同工作目录运行 `tg-signer list-folders` 或启动指定 Folder 的任务，也会更新
`users/<user_id>/folders.json`。缓存不定时过期，服务重启后仍可使用。

点击「任务」列表中的一行或「概览 → 最近任务」中的任务，即可查看本次运行的日志。
同一配置每次启动都有独立的日志，运行中默认每 4 秒刷新。任务结束时，服务将记录和
最近 500 条日志写入工作目录的 `data.sqlite3`，保留最近 200 次已结束的运行。

**服务重启时会自动恢复运行中的持久任务。** 使用同一工作目录启动服务后，签到、监控和自动化任务
沿用原账户、配置名称、扫描对话数和 Folder，读取当前配置并创建新的运行记录。恢复签到时，服务根据
最近一次成功记录和 Cron 判断是否到期。例如每天 06:00 签到的任务昨天已签到，今天 01:00 重启后
会等到 06:00，08:00 重启且今天尚未签到则会补签一次。自动化规则的 `startup` 触发器会再次执行。
若不希望某个任务自动恢复，请先在控制台点击「停止」或执行 `tg-signer server stop <task_id>`。
一次性任务和已结束的任务不会自动启动。

任务首次登录成功后，服务把启动参数和 Telegram 用户 ID 保存到工作目录的 `active_tasks.json`，
不保存会话凭据。若同名账户对应的 Telegram 用户已改变，任务会停止恢复并提示核对账户。按一次 Ctrl+C
并等待服务退出可保留本次运行日志。异常退出后仍可恢复任务，但中断时尚未写入的日志可能丢失。
若某个任务恢复失败，其他任务仍会启动。请查看失败记录，解决问题后点击「重新启动」。
例如，使用 `--in-memory` 且未提供会话字符串时，需要先重新登录。

要查看全部任务的日志，首页点“查看签到日志”，或打开“运行信息 → 运行日志”。`signer.log` 展示服务托管的签到进度，
包括账户、任务、聊天、动作类型、失败情况、本轮汇总和下次运行时间。`tasks.log` 展示任务
状态变化。两种日志各显示最近 2,000 条，默认每 4 秒刷新。
这两份全局日志重启后清空，不导入独立 CLI 或历史日志文件。任务历史不保存消息正文、会话凭据或异常堆栈。

`server start` 和 `server run-once` 均可省略 `--from-folder`。显式传入名称或 ID 时，
每次启动都会重新查询该 Folder，即使其他任务已登录同一个账号。Folder 用于发现对话，
签到目标仍由任务配置决定。若签到启动时找不到指定的 Folder，程序会记录 WARNING，
跳过对话发现，直接按配置的 `chat_id` 执行，不会改为扫描最近对话。控制台会提示下次
启动前重新选择 Folder。重名、动态规则及登录或网络错误不按 Folder 缺失处理。

单次签到按配置中的聊天逐项统计。成功表示该项的全部动作执行完成，不保证对方机器人已确认签到。
部分成功时，控制台和 `server run-once` 会列出失败的聊天。只要有一项成功，就写入当天记录，
防止自动调度重复发送。全部失败或没有聊天时，任务失败，不新增或覆盖记录。
本地 `run-once` 和等待结果的 `server run-once` 在这种情况下返回非零退出码。

若未设置 `TG_SIGNER_API_TOKEN` 或 `TG_SIGNER_API_TOKEN_FILE`，首次启动会生成
`<workdir>/api.token`，本机 `server` 命令默认读取该文件。除健康检查外，业务接口、
`/docs` 和 `/openapi.json` 都要求 Bearer Token。默认只监听 `127.0.0.1`；暴露到远程
网络时应同时使用反向代理和 HTTPS。接口与安全边界详见
[API Server 设计文档](./docs/api_server_design.md)。

启动后可访问内置控制台：

```text
http://127.0.0.1:8080/console/
```

控制台各页都有独立地址，例如 `/console/#/tasks`、`/console/#/accounts`、
`/console/#/configs/monitor` 和 `/console/#/activity/logs`。可以收藏或直接打开，
刷新后仍停留在当前页，也可以用浏览器的后退、前进按钮切换页面。

#### 第一次签到

1. 连接 API Token，在「概览」登录 Telegram，打开「配置 → 签到」。
2. 新建配置，选择「每日签到」「按钮签到」或「掷骰子」示例，也可以手动添加对话。
   示例只填写草稿。选择目标对话，按机器人的要求修改指令和按钮文字。多个动作从上往下执行。
3. 选择每天、周一至周五、周末、每周某一天或自定义 Cron。点击「预览未来 5 次签到时间」
   核对服务端时区的计划时间，预览不计随机延迟。需要时展开话题、自动删除和间隔设置。
4. 「检查配置」只检查格式。确认名称后点击「保存配置」，新配置不会自动运行。
5. 选择「执行一次」或「启动任务」，核对账户和配置后确认。**执行一次会实际发送消息。
   启动持久签到任务时，如果没有成功记录，会先执行一次，再按计划运行。**

#### 控制台操作

| 页面 | 使用方法 |
| --- | --- |
| 概览 | 看今天各对话的成功和失败次数、下次执行时间。点击统计卡片展开对应列表。 |
| 任务 | 按状态、账户、类型或名称筛选，勾选任务批量暂停、恢复、停止或重新启动。启动时勾选「多账户批量运行」，可选同名 Folder。 |
| 配置 | 签到、监控、自动化均支持表单和 JSON。可校验、复制、重命名、导入和导出。重命名会移动对应的签到记录或自动化状态，已结束的任务历史保留原名。 |
| 消息工具 | 选账户和对话后发送文本或 Dice，查询成员、管理员、论坛话题，创建或查看 Telegram 原生定时消息。提交前会要求确认。排期成功后由 Telegram 投递，关闭服务也会发送。 |
| 运行信息 | 查看签到日历，按任务、用户和日期筛选，翻页或将符合条件的全部记录导出为 CSV。可查看和清理用户缓存，按关键词、级别筛选并下载全局或单次任务日志。 |
| 设置 | 配置 AI、默认账户、日志级别和 Telegram 代理，查看时区和实际目录。可更新由文件管理的服务端 Token。 |

**监控与自动化**　「配置 → 监控」可从关键词回复、AI 答疑或报名通知开始，按需展开回复模板、转发和推送。
「配置 → 自动化」可从工作日提醒、关键词转发或启动提醒开始，组合触发器、过滤条件和动作。
「执行预览」随表单更新。用「模拟消息」改写预填的对话、发送者和文本，测试是否匹配。
模拟不会发消息、访问 AI 或执行处理器。自动化还可查看「触发记录」。
[YAML 和规则示例](./docs/automation_usage.md) 中介绍了自定义处理器和多账户状态的用法。

**暂停、保存与重试**　暂停会释放连接，重启服务后保持暂停。恢复会重新读取配置，自动化的
`startup` 触发器会再次执行。保存正在使用的配置时，确认后会暂停并恢复相关运行中的持久任务。
已手动暂停的任务保持暂停。一次性任务需等待结束。删除、重命名前请先停止相关任务。
新版本记录了失败目标的任务可选择「重试失败对话」，仅对这些对话从第一个动作重新执行，
已发送的部分动作可能再次发送。等待下轮调度的任务保留原计划，已结束的任务会新建一次性运行。

**统计与维护**　成功率按实际执行的对话次数计算，重试单独计数，旧版去重记录不推算成功率。
连续天数按筛选范围内有签到记录的日期计算，今天尚未签到时从昨天往前数。部分成功也算签到日。
在「运行信息 → 签到记录 → 迁移和清理记录」可迁移旧 JSON，保留原文件和 SQLite 中已有的日期。
清理指定日期前的记录会保留每个任务、用户的最近一条签到记录，用于重启调度。清理已结束任务的历史
会同时移除相应的单次日志，签到记录仍保留。清理缓存不会退出 Telegram。

**配置备份**　「导入配置」先将单个文件读入当前类型的草稿，保存后生效。「全部备份」导出三类已保存的
任务配置，可能包含推送密钥和 HTTP 请求头，请妥善保管。备份不含登录会话、服务设置、AI 配置、
运行状态和签到历史。恢复时可跳过或覆盖重名项，运行中无法覆盖的配置会单独提示。恢复不会启动任务。

**设置生效范围**　环境变量和显式启动参数优先。默认账户和日志级别在服务端立即生效，Telegram 代理需重启服务。
工作目录和会话目录需要用启动参数修改。AI 配置和 `llm-config` 共用同一文件，更换 API 地址时请重新填写密钥。
设置了 `OPENAI_API_KEY` 时，页面只显示模型和地址。文件模式下「生成新 Token」会立即使旧 Token 失效，
请同步更新其他客户端。

默认仅在当前标签页的
`sessionStorage` 中保存 Token。勾选「在此浏览器记住 Token」后，连接成功时会将 Token
保存到 `localStorage`，下次用同一浏览器打开相同地址时自动连接。请仅在可信的个人设备上
勾选。点击「更换 Token」可清除已保存的 Token。

控制台为内置静态页面，不需要 Node.js 或独立前端服务。

### 自动化规则（automation）

推荐使用 `tg-signer automation` 统一管理自动化规则（覆盖 monitor 能力）。

```sh
tg-signer automation init my_auto
# 编辑 .signer/automations/my_auto/config.json
tg-signer automation run my_auto
```

更多详细使用说明与示例见：`docs/automation_usage.md`

### 配置代理（如有需要）

`tg-signer`不读取系统代理，可以使用环境变量 `TG_PROXY`或命令参数`--proxy`进行配置

省略端口时，SOCKS4/5 默认使用 `1080`，HTTP 默认使用 `8080`。

例如：

```sh
export TG_PROXY=socks5://127.0.0.1:7890
```

### 登录

```sh
tg-signer login
```

根据提示输入手机号码和验证码进行登录并获取最近的聊天列表，确保你想要签到的聊天在列表内。
签到任务里的`chat_id`同时支持整数ID和以`@`开头的username，例如`@neo`。
对于论坛群组，登录输出中会额外打印每个话题的 `message_thread_id`，可直接用于 `--message-thread-id`。

如果目标对话不在最近列表中，可以在 Telegram 新建一个普通 Folder，手动把目标对话加入其中，然后按名称或 ID 加载：

```sh
tg-signer list-folders
tg-signer login --from-folder Sign
# 名称重复时使用 ID
tg-signer login --from-folder 2
```

`--from-folder` 表示“从 Folder 发现对话”，也适用于 `run`、`run-once`、`multi-run`、`automation run` 和 `monitor run`。指定后会加载 Folder 中所有手动加入或置顶的对话，`--num-of-dialogs` 不再生效。当前不支持按联系人、非联系人、机器人、群组或频道等动态规则生成成员的 Folder；请使用只包含手动添加对话的普通 Folder。

### 时区

调度相关命令（如 `run` 和 `schedule-messages`）会按以下顺序解析时区：

1. 环境变量 `TZ`
2. Python 识别到的本地时区
3. 默认回退到 `Asia/Shanghai`

如果你需要按特定时区计算下次执行时间，直接在运行前设置 `TZ` 即可。

### 获取群组话题 ID

```sh
tg-signer list-topics --chat_id -1003763902761
```

会输出该论坛群组可见话题的 `message_thread_id`、标题及状态，便于配置签到到指定话题。

### 发送一次消息

```sh
tg-signer send-text 8671234001 hello  # 向chat_id为'8671234001'的聊天发送'hello'文本
tg-signer send-text @neo hello  # 向username为'@neo'的聊天发送'hello'文本
```

### 运行签到任务

```sh
tg-signer run
```

或预先执行任务名：

```sh
tg-signer run linuxdo
```

根据提示进行配置即可。

#### 自定义图片题和计算题提示词

在控制台「配置 → 签到」或命令行配置动作时，可以分别为图片题（动作 4）和计算题（动作 5）
填写系统提示词。留空或省略 `prompt` 会使用默认提示词。也可以在对话的 `actions` 中直接配置。

```json
[
  {"action": 1, "text": "checkin"},
  {"action": 4, "prompt": "只识别图片中央的物品，忽略背景和水印。"},
  {"action": 5, "prompt": "忽略题号，只计算最后一行的算式。"}
]
```

每条提示词只替换当前动作的默认解题说明。程序会传入题目和选项，图片题还会附带图片和 JSON
输出格式要求。计算题有按钮时，程序会要求模型原样返回选项文字。

#### 示例：

```
开始配置任务<linuxdo>
第1个签到
一. Chat ID（登录时最近对话输出中的ID或@username）: 7661096533
二. Chat名称（可选）: jerry bot
三. 是否发送到话题（message_thread_id）？(y/N)：y
四. message_thread_id: 1
五. 开始配置<动作>，请按照实际签到顺序配置。
  1: 发送普通文本
  2: 发送Dice类型的emoji
  3: 根据文本点击键盘
  4: 根据图片选择选项
  5: 回复计算题

第1个动作:
1. 输入对应的数字选择动作: 1
2. 输入要发送的文本: checkin
3. 是否继续添加动作？(y/N)：y
第2个动作:
1. 输入对应的数字选择动作: 3
2. 键盘中需要点击的按钮文本: 签到
3. 是否继续添加动作？(y/N)：y
第3个动作:
1. 输入对应的数字选择动作: 4
图片识别将使用大模型回答，请确保大模型支持图片识别。
2. 图片题提示词（留空使用默认提示词）: 只识别图片中央的物品，忽略背景和水印。
3. 是否继续添加动作？(y/N)：y
第4个动作:
1. 输入对应的数字选择动作: 5
计算题将使用大模型回答。
2. 计算题提示词（留空使用默认提示词）: 忽略题号，只计算最后一行的算式。
3. 是否继续添加动作？(y/N)：y
第5个动作:
1. 输入对应的数字选择动作: 2
2. 输入要发送的骰子（如 🎲, 🎯）: 🎲
3. 是否继续添加动作？(y/N)：n
请设置 `OPENAI_API_KEY`，或通过 `tg-signer llm-config` 保存配置。
默认模型为 `gpt-6-luna`。可通过 `OPENAI_MODEL` 和 `OPENAI_BASE_URL` 自定义模型和接口地址。
六. 等待N秒后删除签到消息（发送消息后等待进行删除, '0'表示立即删除, 不需要删除直接回车）, N: 10
╔════════════════════════════════════════════════╗
║ Chat ID: 7661096533                            ║
║ Name: jerry bot                                ║
║ Message Thread ID: 1                           ║
║ Delete After: 10                               ║
╟────────────────────────────────────────────────╢
║ Actions Flow:                                  ║
║ 1. [发送普通文本] Text: checkin                ║
║ 2. [根据文本点击键盘] Click: 签到              ║
║ 3. [根据图片选择选项]                          ║
║ 4. [回复计算题]                                ║
║ 5. [发送Dice类型的emoji] Dice: 🎲              ║
╚════════════════════════════════════════════════╝
第1个签到配置成功

继续配置签到？(y/N)：n
每日签到时间（time或crontab表达式，如'06:00:00'或'0 6 * * *'）:
签到时间误差随机秒数（默认为0）: 300
```

### 配置与运行监控
说明：monitor 为 legacy 功能，推荐使用 `tg-signer automation` 统一管理自动化规则。

```sh
tg-signer monitor run my_monitor
```

根据提示进行配置。

#### 示例：

```
开始配置任务<my_monitor>
聊天chat id和用户user id均同时支持整数id和字符串username, username必须以@开头，如@neo

配置第1个监控项
1. Chat ID（登录时最近对话输出中的ID）: -4573702599
2. 匹配规则('exact', 'contains', 'regex', 'all'): contains
3. 规则值（不可为空）: kfc
4. 只匹配来自特定用户ID的消息（多个用逗号隔开, 匹配所有用户直接回车）: @neo
5. 默认发送文本: V Me 50
6. 从消息中提取发送文本的正则表达式:
7. 等待N秒后删除签到消息（发送消息后等待进行删除, '0'表示立即删除, 不需要删除直接回车）, N:
继续配置？(y/N)：y

配置第2个监控项
1. Chat ID（登录时最近对话输出中的ID）: -4573702599
2. 匹配规则('exact', 'contains', 'regex'): regex
3. 规则值（不可为空）: 参与关键词：「.*?」
4. 只匹配来自特定用户ID的消息（多个用逗号隔开, 匹配所有用户直接回车）: 61244351
5. 默认发送文本:
6. 从消息中提取发送文本的正则表达式: 参与关键词：「(?P<keyword>(.*?))」\n
7. 发送文本模板（可用{extracted}/{group1}/命名分组；不需要则直接回车）: 我要参与 {keyword}
8. 等待N秒后删除签到消息（发送消息后等待进行删除, '0'表示立即删除, 不需要删除直接回车）, N: 5
继续配置？(y/N)：y

配置第3个监控项
1. Chat ID（登录时最近对话输出中的ID）: -4573702599
2. 匹配规则(exact, contains, regex, all): all
3. 只匹配来自特定用户ID的消息（多个用逗号隔开, 匹配所有用户直接回车）:
4. 总是忽略自己发送的消息（y/N）: y
5. 默认发送文本（不需要则回车）:
6. 是否使用AI进行回复(y/N): n
7. 从消息中提取发送文本的正则表达式（不需要则直接回车）:
8. 是否通过Server酱推送消息(y/N): n
9. 是否需要转发到外部（UDP, Http）(y/N): y
10. 是否需要转发到UDP(y/N): y
11. 请输入UDP服务器地址和端口（形如`127.0.0.1:1234`）: 127.0.0.1:9999
12. 是否需要转发到Http(y/N): y
13. 请输入Http地址（形如`http://127.0.0.1:1234`）: http://127.0.0.1:8000/tg/user1/messages
继续配置？(y/N)：n

```

#### 示例解释：

1. 聊天`chat id`和用户`user id`均同时支持整数**id**和字符串**username**, username**必须以@开头** 如"neo"输入"@neo"，注意*
   *username** 可能不存在，示例中`chat id`为-4573702599表示规则只对-4573702599对应的聊天有效。

2. 匹配规则，目前皆**忽略大小写**：

    1. `exact` 为精确匹配，消息必须精确等于该值。

    2. `contains` 为包含匹配，如contains="kfc"，那么只要收到的消息中包含"kfc"如"I like MacDonalds rather than KfC"
       即匹配到（注意忽略了大小写）

    3. `regex` 为正则，参考  [Python正则表达式](https://docs.python.org/zh-cn/3/library/re.html) ，在消息中有**搜索到该正则即匹配
       **，示例中的 "参与关键词：「.*?」" 可以匹配消息： "新的抽奖已经创建...
       参与关键词：「我要抽奖」

       建议先私聊机器人"

    4. 可以只匹配来自特定用户的消息，如群管理员而不是随便什么人发布的抽奖消息

    5. 可以设置默认发布文本， 即只要匹配到消息即默认发送该文本

    6. 提取发布文本的正则，例如 "参与关键词：「(?P<keyword>.*?)」\n" ，注意用括号`(...)` 捕获要提取的文本，
       可以捕获第3点示例消息的关键词"我要抽奖"并自动发送。若配置了发送文本模板，可用 `{extracted}` 或
       `{group1}` 引用第一个捕获组，也可用 `{keyword}` 引用命名分组，例如模板 `我要参与 {keyword}` 会发送
       `我要参与 我要抽奖`。

3. 消息Message结构参考:

```json
{
    "_": "Message",
    "id": 2950,
    "from_user": {
        "_": "User",
        "id": 123456789,
        "is_self": false,
        "is_contact": false,
        "is_mutual_contact": false,
        "is_deleted": false,
        "is_bot": false,
        "is_verified": false,
        "is_restricted": false,
        "is_scam": false,
        "is_fake": false,
        "is_support": false,
        "is_premium": false,
        "is_contact_require_premium": false,
        "is_close_friend": false,
        "is_stories_hidden": false,
        "is_stories_unavailable": true,
        "is_business_bot": false,
        "first_name": "linux",
        "status": "UserStatus.ONLINE",
        "next_offline_date": "2025-05-30 11:52:40",
        "username": "linuxdo",
        "dc_id": 5,
        "phone_number": "*********",
        "photo": {
            "_": "ChatPhoto",
            "small_file_id": "AQADBQADqqcxG6hqrTMAEAIAA6hqrTMABLkwVDcqzBjAAAQeBA",
            "small_photo_unique_id": "AgADqqcxG6hqrTM",
            "big_file_id": "AQADBQADqqcxG6hqrTMAEAMAA6hqrTMABLkwVDcqzBjAAAQeBA",
            "big_photo_unique_id": "AgADqqcxG6hqrTM",
            "has_animation": false,
            "is_personal": false
        },
        "added_to_attachment_menu": false,
        "inline_need_location": false,
        "can_be_edited": false,
        "can_be_added_to_attachment_menu": false,
        "can_join_groups": false,
        "can_read_all_group_messages": false,
        "has_main_web_app": false
    },
    "date": "2025-05-30 11:47:46",
    "chat": {
        "_": "Chat",
        "id": -52737131599,
        "type": "ChatType.GROUP",
        "is_creator": true,
        "is_deactivated": false,
        "is_call_active": false,
        "is_call_not_empty": false,
        "title": "测试组",
        "has_protected_content": false,
        "members_count": 4,
        "permissions": {
            "_": "ChatPermissions",
            "can_send_messages": true,
            "can_send_media_messages": true,
            "can_send_other_messages": true,
            "can_send_polls": true,
            "can_add_web_page_previews": true,
            "can_change_info": true,
            "can_invite_users": true,
            "can_pin_messages": true,
            "can_manage_topics": true
        }
    },
    "from_offline": false,
    "show_caption_above_media": false,
    "mentioned": false,
    "scheduled": false,
    "from_scheduled": false,
    "edit_hidden": false,
    "has_protected_content": false,
    "text": "test, 测试",
    "video_processing_pending": false,
    "outgoing": false
}
```

#### 示例运行输出：

```
[INFO] [tg-signer] 2024-10-25 12:29:06,516 core.py 458 开始监控...
[INFO] [tg-signer] 2024-10-25 12:29:37,034 core.py 439 匹配到监控项：MatchConfig(chat_id=-4573702599, rule=contains, rule_value=kfc), default_send_text=V me 50, send_text_search_regex=None
[INFO] [tg-signer] 2024-10-25 12:29:37,035 core.py 442 发送文本：V me 50
[INFO] [tg-signer] 2024-10-25 12:30:02,726 core.py 439 匹配到监控项：MatchConfig(chat_id=-4573702599, rule=regex, rule_value=参与关键词：「.*?」), default_send_text=None, send_text_search_regex=参与关键词：「(?P<keyword>(.*?))」\n
[INFO] [tg-signer] 2024-10-25 12:30:02,727 core.py 442 发送文本：我要抽奖
[INFO] [tg-signer] 2024-10-25 12:30:03,001 core.py 226 Message「我要抽奖」 to -4573702599 will be deleted after 5 seconds.
[INFO] [tg-signer] 2024-10-25 12:30:03,001 core.py 229 Waiting...
[INFO] [tg-signer] 2024-10-25 12:30:08,260 core.py 232 Message「我要抽奖」 to -4573702599 deleted!
```

### 版本变动日志

版本变动日志已移至 [CHANGELOG.md](CHANGELOG.md#版本变动日志)。

### 配置与数据存储位置

数据和配置默认保存在 `.signer` 目录中。然后运行 `tree .signer`，你将看到：

```
.signer
├── .openai_config.json  # 可选，大模型配置
├── server_settings.json  # 控制台保存的账户、日志和代理设置
├── data.sqlite3  # SQLite 签到记录、每日对话统计和服务端任务历史
├── active_tasks.json  # 服务重启时自动恢复的持久任务参数
├── monitors  # 监控
│   ├── my_monitor  # 监控任务名
│       └── config.json  # 监控配置
├── users
│   └── 123456789
│       ├── latest_chats.json  # 获取的最近对话
│       └── me.json  # 个人信息
├── automations  # 自动化规则
│   ├── my_auto  # 自动化任务名
│       ├── config.json  # 自动化配置
│       └── state.json  # 首个用户的运行状态，其他用户使用 state.<user_id>.json
└── signs  # 签到任务
    └── linuxdo  # 签到任务名
        ├── config.json  # 签到配置
        ├── 123456789
        │   └── sign_record.json  # 旧版 JSON 签到记录（兼容迁移）
        └── sign_record.json  # 更旧版 JSON 路径（兼容迁移）

```

迁移到 SQLite 后，新的签到记录只写入 `data.sqlite3`，但仍兼容读取旧
`sign_record.json`。当运行任务时如果检测到旧 JSON，程序会输出提示并尝试将该任务
的历史记录自动导入 SQLite。
