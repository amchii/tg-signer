# tg-signer

[简体中文](./README.md) · [Docker (Chinese)](./docker/README.md) · [Automation (Chinese)](./docs/automation_usage.md) · [Changelog](./CHANGELOG.md#changelog)

Schedule Telegram check-ins across multiple accounts, click bot buttons, monitor and forward messages, or send keyword-based and AI replies.
Manage tasks in the [web console](#api-server) or from the [command line](#command-line).

## Installation

Use Python 3.10 or later. CI tests Python 3.10 through 3.15. Choose one of the following commands.

| Install | Command |
| --- | --- |
| Web console and CLI | `pip install -U "tg-signer[api]"` |
| Web console and CLI with YAML support | `pip install -U "tg-signer[api,yaml]"` |
| CLI only | `pip install -U tg-signer` |

The optional `speedup` extra speeds up Telegram communication. Install it with `pip install -U "tg-signer[speedup]"`.

### Docker

The `ghcr.io/amchii/tg-signer:<tag>` image includes the console and YAML support. It starts the API Server by default.
See the [Docker guide](./docker/README.md) for port mapping, persistent storage, time zones and local builds.

## API Server

Start the server and its built-in web console. The console follows your browser language. Select **English** or **中文** in the upper right to switch.

```sh
tg-signer serve
```

1. Open <http://127.0.0.1:8080/console/> and paste the token from `.signer/api.token`. By default, the server creates this file on first start.
2. Sign in to Telegram from Overview. Open Configs → Check-in and choose the Daily check-in or Button check-in example.
3. Choose a chat and adapt the command and button text to your bot. Preview the schedule, then select Validate and Save config.
4. Choose Run once or Start task. Review the account and actions before confirming. Click a task in Tasks to see its log.

Saving a new configuration sends no messages. **Run once starts immediately. A persistent check-in also runs immediately if it has no successful run on record.**
On restart, the server resumes active persistent tasks. Paused tasks stay paused and one-shot tasks never restart automatically.

Run `tg-signer server tasks` in another terminal from the same directory to list managed tasks.
For remote access, use a reverse proxy with HTTPS. See the [console and server guide](./docs/api_server_usage_en.md) and [API design (Chinese)](./docs/api_server_design.md).

## Console screenshots

Click a screenshot to see it at full size. All examples use demo data.

| Overview | Check-in setup |
| :---: | :---: |
| [![Today's check-ins, next run and recent tasks](./docs/screenshots/en/overview.png)](./docs/screenshots/en/overview.png) | [![A weekday check-in that sends a command and clicks a button](./docs/screenshots/en/check-in.png)](./docs/screenshots/en/check-in.png) |
| **Test a reply** | **Calendar** |
| [![Testing a keyword reply to a question about opening hours without sending a message](./docs/screenshots/en/simulation.png)](./docs/screenshots/en/simulation.png) | [![Check-in dates, streak and success rate by chat](./docs/screenshots/en/calendar.png)](./docs/screenshots/en/calendar.png) |

## Command line

The CLI runs independently of the server. To create a check-in task named `my_sign`, sign in and run it by name.

```sh
tg-signer login
tg-signer run my_sign
```

Enter the chat ID or `@username`, actions and schedule when prompted. Subsequent runs reuse the saved configuration.

| Action | Command |
| --- | --- |
| List check-in configurations | `tg-signer list` |
| Edit a check-in | `tg-signer reconfig my_sign` |
| Run now, even if already checked in today | `tg-signer run-once my_sign` |
| Run on two accounts | `tg-signer multi-run -a alice -a bob my_sign` |
| Show the last five check-ins | `tg-signer list-sign-records my_sign -n 5` |
| List group admins | `tg-signer list-members --chat_id -1001234567890 --admin` |
| List forum topic IDs | `tg-signer list-topics --chat_id -1001234567890` |
| Send a message to a topic | `tg-signer send-text --message-thread-id 7 -- -1001234567890 hello` |
| Schedule the next three 9 AM messages | `tg-signer schedule-messages --crontab '0 9 * * *' --next-times 3 -- -1001234567890 "Good morning"` |
| Show commands or options | `tg-signer --help` or `tg-signer run --help` |

Replace the example IDs before sending messages. Put `--` before a negative chat ID when passing it as a positional argument.
If a chat is missing from recent chats, add it manually to a Telegram folder named `Sign` and run
`tg-signer run --from-folder Sign my_sign`. Use `tg-signer list-folders` to find folder names and IDs.

### Automation and monitoring

Rules can run on a message, a schedule or task startup. Use a new name for the template to avoid overwriting an existing configuration.

```sh
tg-signer automation init my_auto
# Edit .signer/automations/my_auto/config.json
tg-signer automation validate my_auto
tg-signer automation run my_auto
```

The [automation guide (Chinese)](./docs/automation_usage.md) covers keyword replies, reminders, forwarding and custom handlers.
The [dynamic check-in example](./docs/examples/cooldown.json) uses `trigger_type` to separate reply handling from scheduled sends. Replace both group IDs, the bot username, the Chinese cooldown patterns and the command. Start the task and check in manually once. The next check-in runs two minutes after the cooldown in the bot's reply expires.
Changing where a timer sends messages clears the pending run when the task restarts. Check in manually once in the new group. Editing only the text or the capitalization of a username keeps the pending run.

Run a monitor with `tg-signer monitor run my_monitor`. Set `reply_to_message` to `true` to reply directly to a matched message in its original chat. Both monitors and automation rules support `ignore_sender_chat` to skip messages sent as a channel or group. A nonempty sender list matches only the listed users. In the console, Simulate message tests matches without sending messages or calling AI.

## Settings and data

- Give each **account** a local name with `tg-signer -a alice login`. Session files default to `<account>.session` in the current directory. Change the directory with `--session_dir`.
- Set a **proxy** with `TG_PROXY` or `--proxy`, for example `socks5://127.0.0.1:7890`. The app ignores system proxy settings.
- Set the **time zone** with `TZ`. Otherwise the scheduler uses the local time zone and falls back to `Asia/Shanghai`.
- Configure **AI** under Settings → AI or with `tg-signer llm-config`. You can also set `OPENAI_API_KEY`, `OPENAI_BASE_URL` and `OPENAI_MODEL`. Image questions require a model that accepts images.
- The **working directory** defaults to `.signer/`. Change it with `--workdir`. Configurations live in `signs/`, `monitors/` and `automations/`. Check-in records and task history go into `data.sqlite3`. Run `tg-signer migrate-sign-records` to migrate legacy JSON records.
- **Logs** go to `logs/` by default. Use `--log-dir` to change the directory or `--log-file` to override the path of the main log, `tg-signer.log`.
