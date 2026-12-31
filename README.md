# tg-signer

[English](./README_EN.md) · [Docker 部署](./docker/README.md) · [自动化规则](./docs/automation_usage.md) · [更新日志](./CHANGELOG.md)

tg-signer 支持 Telegram 多账户定时签到、自动点击按钮、消息监控与转发，以及关键词和 AI 自动回复。
可以通过 [Web 控制台](#api-server) 或[命令行](#命令行)管理任务。

## 安装

需要 Python 3.10 或更高版本，持续集成覆盖 Python 3.10 至 3.15。按使用方式选择一条安装命令。

| 使用方式 | 安装命令 |
| --- | --- |
| Web 控制台和命令行 | `pip install -U "tg-signer[api]"` |
| Web 控制台和命令行（含 YAML 支持） | `pip install -U "tg-signer[api,yaml]"` |
| 只用命令行 | `pip install -U tg-signer` |

可选扩展 `speedup` 用于加速 Telegram 通信，例如 `pip install -U "tg-signer[speedup]"`。

### Docker

预构建镜像 `ghcr.io/amchii/tg-signer:<tag>` 默认启动 API Server，包含控制台和 YAML 支持。
[部署与本地构建](./docker/README.md) 中提供了端口映射、数据挂载和时区配置示例。

## API Server

运行以下命令启动服务和内置 Web 控制台。界面默认跟随浏览器语言，点击右上角的「中文」或「English」即可切换。

```sh
tg-signer serve
```

1. 打开 <http://127.0.0.1:8080/console/>。默认情况下，首次启动会生成 `.signer/api.token`，复制文件中的 Token 连接控制台。
2. 在「概览」登录 Telegram，进入「配置 → 签到」，选择「每日签到」或「按钮签到」示例。
3. 选好对话，按机器人的要求修改指令和按钮文字。预览签到时间，检查并保存配置。
4. 选择「执行一次」或「启动任务」，核对账户和执行预览后确认。在「任务」中点击任务可查看日志。

保存新配置不会发消息。**「执行一次」会立即签到。持续签到任务没有成功记录时也会先执行一次。**
重启服务会恢复运行中的持久任务，已暂停的任务保持暂停，一次性任务不会恢复。

在同一目录另开终端，运行 `tg-signer server tasks` 可查看托管任务。
远程访问请使用 HTTPS 反向代理。详见 [控制台与服务管理](./docs/api_server_usage.md) 和 [API 设计文档](./docs/api_server_design.md)。

## 控制台截图

以下截图使用演示数据，点击可查看大图。

| 任务概览 | 签到配置 |
| :---: | :---: |
| [![查看今日签到结果、下次执行时间和最近任务](./docs/screenshots/overview.png)](./docs/screenshots/overview.png) | [![设置周一至周五发送指令，再点击签到按钮](./docs/screenshots/check-in.png)](./docs/screenshots/check-in.png) |
| **模拟回复** | **签到日历** |
| [![用营业时间提问测试关键词回复，不发送消息](./docs/screenshots/simulation.png)](./docs/screenshots/simulation.png) | [![按日期查看签到记录、连续签到天数和对话成功率](./docs/screenshots/calendar.png)](./docs/screenshots/calendar.png) |

## 命令行

命令行可独立运行。首次使用时，登录 Telegram 并创建一个名为 `my_sign` 的签到任务。

```sh
tg-signer login
tg-signer run my_sign
```

按提示填写对话 ID 或 `@用户名`、签到动作和时间。再次运行同名任务会读取已有配置。

| 操作 | 命令 |
| --- | --- |
| 列出签到配置 | `tg-signer list` |
| 修改签到配置 | `tg-signer reconfig my_sign` |
| 立即签到，即使今天已执行过 | `tg-signer run-once my_sign` |
| 多个账户共用一份配置 | `tg-signer multi-run -a alice -a bob my_sign` |
| 查看最近 5 条签到记录 | `tg-signer list-sign-records my_sign -n 5` |
| 查看群管理员 | `tg-signer list-members --chat_id -1001234567890 --admin` |
| 查看论坛群话题 ID | `tg-signer list-topics --chat_id -1001234567890` |
| 向指定话题发送消息 | `tg-signer send-text --message-thread-id 7 -- -1001234567890 hello` |
| 每天 9 点发消息，共 3 次 | `tg-signer schedule-messages --crontab '0 9 * * *' --next-times 3 -- -1001234567890 早上好` |
| 查看全部命令和参数 | `tg-signer --help` 或 `tg-signer run --help` |

发送消息时，请把示例 ID 换成实际值。负数 ID 作为位置参数时，前面要加 `--`。
若最近列表里找不到目标对话，可将它手动加入名为 `Sign` 的 Telegram 文件夹，再运行
`tg-signer run --from-folder Sign my_sign`。用 `tg-signer list-folders` 可查看文件夹名称和 ID。

### 自动化与监控

自动化规则可以由消息、定时或任务启动触发。用新任务名生成模板，避免覆盖同名配置。

```sh
tg-signer automation init my_auto
# 编辑 .signer/automations/my_auto/config.json
tg-signer automation validate my_auto
tg-signer automation run my_auto
```

[自动化使用说明](./docs/automation_usage.md) 包含关键词回复、定时提醒、转发和自定义动作示例。
[动态签到示例](./docs/examples/cooldown.json) 用 `trigger_type` 区分收到回复和定时到点时的动作。替换群 ID、机器人用户名和指令后，启动任务并手动签到一次。之后按机器人回复的冷却时间加 2 分钟再次签到。
更改定时动作的发送目标后，重启任务会清除原排期。换群后请在新群手动签到一次。只改消息内容或用户名大小写会保留排期。

用 `tg-signer monitor run my_monitor` 运行监控。监控项设置 `reply_to_message: true` 可在原对话中引用回复。监控和自动化都支持 `ignore_sender_chat: true`，可忽略以频道或群组身份发送的消息。指定发送者列表后，只匹配列表中的个人用户。控制台里的「模拟消息」可测试匹配，不会发送消息或调用 AI。

## 常用设置与数据

- **账户**　用 `tg-signer -a alice login` 区分账户。会话默认保存在当前目录的 `<账户名>.session`，可用 `--session_dir` 更改目录。
- **代理**　设置 `TG_PROXY` 或使用 `--proxy`，例如 `socks5://127.0.0.1:7890`。程序不读取系统代理。
- **时区**　优先使用 `TZ`，其次使用系统本地时区，无法识别时使用 `Asia/Shanghai`。
- **AI**　在「设置 → 大模型」或用 `tg-signer llm-config` 配置。也可设置 `OPENAI_API_KEY`、`OPENAI_BASE_URL` 和 `OPENAI_MODEL`。图片题需要支持图片的模型。
- **数据**　工作目录默认为 `.signer/`，可用 `--workdir` 修改。签到、监控、自动化配置分别位于 `signs/`、`monitors/`、`automations/`。签到记录和任务历史保存在 `data.sqlite3`，旧版 JSON 记录可用 `tg-signer migrate-sign-records` 迁移。
- **日志**　默认写入 `logs/`，可用 `--log-dir` 更改目录。主日志默认为该目录下的 `tg-signer.log`，也可以用 `--log-file` 单独指定路径。
