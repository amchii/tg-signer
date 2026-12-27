## Telegram Daily Auto Check-in / Personal, Group, and Channel Message Monitoring with Auto Reply

[简体中文](./README.md)

### Features

- Daily scheduled check-ins with random time deviation
- Click keyboard buttons based on configured text
- Use AI for image recognition and click the matching keyboard button
- Monitor personal, group, and channel messages, then forward or auto-reply
- Execute action flows based on configuration

  **...**

### Installation

Requires Python 3.10 or above.

```sh
pip install -U tg-signer
```

Or install the performance extras:

```sh
pip install "tg-signer[speedup]"
```

Enable YAML configuration support:

```sh
pip install "tg-signer[yaml]"
```

Enable the API Server:

```sh
pip install "tg-signer[api]"
# To edit YAML automation configs in the console
pip install "tg-signer[api,yaml]"
```

### Docker

#### GitHub Container Registry

`ghcr.io/amchii/tg-signer:<tag>` includes the CLI, API Server, and web console.
The container starts the API Server on port `8080` by default. To run the CLI,
append a command such as `tg-signer list` after the image name. For long-running
CLI tasks, pass `--no-healthcheck` before the image name to disable the HTTP health check.

Only stable releases update `latest`. When upgrading from `0.10.0b1` to a later
version, drop the `-api` suffix from the image tag.

#### Local

If you want to build the image yourself, the local build flow is still available.
See the Dockerfiles in the [docker](./docker) directory and its
[README](./docker/README.md).

### Usage

```text
Usage: tg-signer [OPTIONS] COMMAND [ARGS]...

  Use <subcommand> --help for usage instructions

Subcommand aliases:
  run_once -> run-once
  send_text -> send-text

Options:
  -l, --log-level [debug|info|warn|error]
                                  Log level: `debug`, `info`, `warn`, `error`
                                  [default: info]
  --log-file PATH                 Log file path, can be relative  [default: logs/tg-
                                  signer.log]
  --log-dir PATH                  Log directory, can be relative  [default: logs]
  -p, --proxy TEXT                Proxy address, for example:
                                  socks5://127.0.0.1:1080. Overrides the
                                  `TG_PROXY` environment variable  [env var:
                                  TG_PROXY]
  --session_dir PATH              Directory used to store TG sessions, can be
                                  relative  [default: .]
  -a, --account TEXT              Custom account name. The session file will be
                                  named <account>.session  [env var: TG_ACCOUNT;
                                  default: my_account]
  -w, --workdir PATH              tg-signer working directory, used to store
                                  configs and check-in records  [default: .signer]
  --session-string TEXT           Telegram Session String. Overrides the
                                  `TG_SESSION_STRING` environment variable
                                  [env var: TG_SESSION_STRING]
  --in-memory                     Keep the session in this process only
  --help                          Show this message and exit.

Commands:
  export                  Export configuration, defaults to stdout
  import                  Import configuration, defaults to stdin
  list                    List existing configurations
  list-members            List chat members (groups or channels; channels require
                          admin permissions)
  list-folders            List regular Telegram chat folders
  list-sign-records       List the latest N check-in records
  list-topics             List group topic IDs (`message_thread_id`)
  list-schedule-messages  Show configured scheduled messages
  llm-config              Configure the LLM API
  login                   Log in to an account (used to obtain a session)
  migrate-sign-records    Migrate check-in records from JSON to SQLite (keeps the
                          original files by default)
  logout                  Log out and delete the session file
  monitor                 Configure and run monitoring
  multi-run               Run multiple accounts with a shared configuration
  reconfig                Reconfigure
  run                     Run check-in tasks based on task configuration
  run-once                Run a check-in task once, even if it has already run
                          today
  schedule-messages       Batch configure Telegram's built-in scheduled messages
  send-dice               Send one DICE message. Make sure the current session has
                          already "seen" this `chat_id`
  send-text               Send one text message. Make sure the current session has
                          already "seen" this `chat_id`
  serve                   Start the FastAPI/Uvicorn API Server
  server                  Call a running API Server
  version                 Show version
  webgui                  Deprecated API Server compatibility command
```

Examples:

```sh
tg-signer run
tg-signer run my_sign  # Run the 'my_sign' task directly, without prompting
tg-signer run-once my_sign  # Run the 'my_sign' task once directly
tg-signer list-folders  # List regular Telegram folders and their explicit chat counts
tg-signer login --from-folder Sign  # Log in and discover chats from the Sign folder
tg-signer run --from-folder Sign my_sign  # Discover chats from Sign before running the task
tg-signer list-sign-records linuxdo -n 5  # View the latest 5 check-in records for task linuxdo
tg-signer migrate-sign-records  # Migrate check-in records under .signer/signs to SQLite
tg-signer send-text 8671234001 /test  # Send '/test' to chat_id '8671234001'
tg-signer send-text @neo /test  # Send '/test' to username '@neo'
tg-signer send-text --message-thread-id 1 -- -1003763902761 checkin  # Send to a group topic (message_thread_id=1)
tg-signer send-text -- -10006758812 water  # For negative numbers, use POSIX style and add '--' before '-'
tg-signer send-text --delete-after 1 8671234001 /test  # Send '/test' to chat_id '8671234001' and delete it after 1 second
tg-signer list-members --chat_id -1001680975844 --admin  # List channel admins
tg-signer list-topics --chat_id -1003763902761 --limit 50  # List group topics and message_thread_id
tg-signer schedule-messages --crontab '0 0 * * *' --next-times 10 -- -1001680975844 hello  # Send a message to '-1001680975844' at 00:00 for the next 10 days
tg-signer schedule-messages --crontab '0 0 * * *' --next-times 3 --message-thread-id 1 -- -1003763902761 hello  # Configure scheduled messages for a group topic
tg-signer monitor run  # Configure and run personal/group/channel message monitoring and auto reply
tg-signer multi-run -a account_a -a account_b same_task  # Run 'account_a' and 'account_b' using the same 'same_task' config
TG_SIGNER_API_TOKEN=change-me tg-signer serve  # Start the API Server
TG_SIGNER_API_TOKEN=change-me tg-signer server tasks  # List managed tasks
```

### API Server

The API Server runs check-in, monitoring, and automation tasks in the same process
with exactly one Uvicorn worker. Existing CLI commands still execute locally and do
not require the Server; only the `server` command group uses HTTP to manage one-shot
or persistent Server tasks.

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

Open Accounts in the console, choose a local account name and sign in with your
phone, verification code and optional two-step password, or import a Kurigram
session string. Submit credentials only to a trusted local server or over HTTPS.
You can check authorization, sign in again or log out (revoking that session).
Stop tasks using the session before replacing it or logging out. In file mode you can also run
`tg-signer login` using the same session directory.
The server never prompts for input. Before starting an AI task, use Settings → AI,
set `OPENAI_API_KEY` or run `tg-signer llm-config`.
Revoked authorization stops the run without replaying completed actions.

- File mode stores each Telegram session in `<account>.session` only.
- With `tg-signer --in-memory serve`, console sign-ins last until the server exits.
  Sign in again after a restart. A separate `tg-signer --in-memory login` command
  cannot authorize another process.
  Logging out removes all aliases sharing that session, even if Telegram has
  already revoked it. Network errors leave the accounts in place for a retry.
- Supply credentials explicitly with `--session-string` or `TG_SESSION_STRING`.
  Legacy `.session_string` files are no longer read, written or deleted automatically.
  You can import their contents in the console.

These options only affect Telegram sessions. Configurations, user caches and
check-in records remain in the working directory.

In Accounts, click an account name or Recent Chats to view the chats in
`users/<user_id>/latest_chats.json` and the file's last modification time.
Search by name, username or ID. The console fetches up to 50 recent chats from
Telegram only when the cache is missing or you click Refresh. Tasks scanning
recent chats update the same file using their own limit. Folder scans leave it
unchanged. If the cache from an older version shows a folder, click Refresh once.

First-time users can sign in from Overview or start a draft first. If there are no
accounts, choosing a chat or member in Configs prompts you to sign in and then
returns to the draft. The chat picker uses the cache when available, otherwise
it fetches up to 50 recent chats from Telegram. Search by name, username or ID,
refresh the list or choose a folder. In Configs → Signer you can also select
a forum topic. In memory mode, if topics for a
cached group fail to load after a restart, refresh the chat list containing that group.
Fill in the check-in action after
adding the chat. The account and folder used for discovery can be changed at launch.

Choose a saved configuration and account in the task dialog, then review the
preview before confirming. A single configuration of the selected type is
preselected. If you need to create a configuration or sign in, follow the prompts
in the dialog. After submitting from Configs, open that run's log directly or view
multiple accounts' results in Tasks.

The task dialog lists accounts from `.session` files or, with `--in-memory`,
accounts signed in to the current server process. The default account is preselected when available.
Discovery does not verify authorization. An explicit session string binds the
server to one account and the API rejects attempts to select another.
Server startup does not wait for Telegram connections. Opening the dialog and
switching accounts use cached profile names, folders and the last update time.
Expand the optional chat discovery settings to change the scan limit or select
a folder. Click Refresh to query Telegram. Refresh keeps the current folder ID when
available and preserves the cache on failure. Switching accounts clears the
selection. If a refresh shows the chosen folder is gone or now uses dynamic
rules, select another folder or explicitly choose recent chats.

Running `tg-signer list-folders` or starting a task with an explicit folder also
updates `users/<user_id>/folders.json` in the same work directory. This cache
survives restarts and has no automatic expiration.

Click a row in Tasks or a recent task on the overview to see the latest 500 log
entries for that run. Each run has its own log, even when it uses the same
configuration. Active logs refresh every four seconds by default. When a run
ends, the server saves its record and log in `data.sqlite3` in the working
directory. It retains the most recent 200 finished runs.

**The server automatically restarts active persistent tasks.** With the same working
directory, each check-in, monitor, or automation task starts a new run using the
original account, configuration name, dialog count, and folder. It reads the current
configuration. Check-ins use the last successful run and the Cron schedule to
determine when to run. For example, if yesterday's 06:00 check-in succeeded,
restarting at 01:00 today waits until 06:00. Restarting at 08:00 catches up once
if today's check-in is still due. Automation `startup` triggers run again.
To prevent a task from restarting, click Stop
in the console or run `tg-signer server stop <task_id>` before shutdown. One-shot
tasks and finished runs never restart automatically.

After a task signs in, the server saves its launch parameters and Telegram user ID
in `active_tasks.json` in the working directory without session credentials. If the
same local account name now refers to a different Telegram user, recovery stops
for that task. Press Ctrl+C once and wait for shutdown to preserve
the run logs. After a crash, tasks can still restart, but unsaved logs may be lost.
If one task fails to restart, the others can still run. Review its log, fix the
problem, and click Restart. For example, with `--in-memory` and no session string,
sign in again first. History excludes message bodies, session credentials and tracebacks.

Open the check-in log from the overview or the runtime logs tab. `signer.log`
shows managed check-in progress, including the account, task, chat, action type,
failures, totals and next run time. `tasks.log` shows lifecycle events. Each
stream keeps 2,000 entries in memory until restart. The console shows these entries
and refreshes every four seconds by default. Standalone CLI logs,
message bodies, action parameters and tracebacks stay local.

`server start` and `server run-once` accept an optional `--from-folder` name or ID. Each explicit
selection triggers a fresh lookup even when another task has logged in to the
same account. If a selected folder is missing at check-in time, the signer
logs a warning, skips discovery and uses the configured chat IDs without scanning
recent chats. The console prompts you to reselect a folder for the next run.
Ambiguous names, dynamic rules, login failures and network errors keep their
usual error handling.

A chat counts as successful when all configured actions finish. This does not
guarantee that a bot confirmed the check-in. The console and `server run-once`
list failed chats. At least one successful chat writes the daily record to avoid
duplicate sends. If all chats fail or the list is empty, the task fails and
leaves existing records unchanged. Local `run-once` and `server run-once` in
wait mode then exit with a nonzero code.

When neither `TG_SIGNER_API_TOKEN` nor `TG_SIGNER_API_TOKEN_FILE` is set, the first
start creates `<workdir>/api.token`; the local `server` commands read this file by
default. Business endpoints, `/docs`, and `/openapi.json` require a Bearer token;
health endpoints remain anonymous. The default bind address is `127.0.0.1`. Use a
reverse proxy and HTTPS before exposing it remotely. See the
[API Server design](./docs/api_server_design.md) for endpoint and security details.

After startup, open the built-in console at:

```text
http://127.0.0.1:8080/console/
```

Each console page has a bookmarkable address, such as `/console/#/tasks`,
`/console/#/accounts`, `/console/#/configs/monitor` or `/console/#/activity/logs`.
Reloading keeps the current page. Use the browser's Back and Forward buttons
to revisit previous views.

#### Your first check-in

1. Connect with the API token, sign in to Telegram from Overview and open Configs → Signer.
2. Start with a text, button or dice example, or add a chat manually. Examples fill
   an editable draft. Choose a chat and adapt the commands and button text to the
   bot. Actions run from top to bottom.
3. Choose a daily time, Monday to Friday, weekends, a day of the week or custom
   cron. Preview the next five times in the server time zone, excluding random
   delays. Expand the optional settings to specify a topic, deletion delay or intervals.
4. Check the format and save the named configuration. Saving a new configuration
   does not start the task.
5. Choose a one-shot or persistent run, review the account and configuration and
   confirm. **One-shot runs send real messages. A persistent check-in with no
   successful run on record also runs immediately before following its schedule.**

#### Using the console

| Page | What you can do |
| --- | --- |
| Overview | Check today's successful and failed chat attempts and the next scheduled task. Select a metric to open its list. |
| Tasks | Filter by status, account, type or name. Select tasks to pause, resume, stop or restart together. Start a configuration on multiple accounts with an optional common folder name. |
| Configs | Edit Signer, Monitor and Automation in a form or as JSON. Validate, copy, rename, import and export configurations. Renaming moves check-in records or automation state and keeps the original name in finished run history. |
| Message tools | Send text or Dice, look up members, administrators and topics, and create or list native Telegram scheduled messages. Confirm before sending or scheduling. Telegram delivers scheduled messages even when the service is offline. |
| Runtime | Browse the check-in calendar, filter by task, user and date, page through records and export all matches as CSV. View or clear cached users. Search and download global or per-run logs by text and severity. |
| Settings | Configure AI, the default account, log level and Telegram proxy. Check the server time zone and directories or rotate a file-backed API token. |

##### Rules

Monitor includes examples for keyword replies, AI answers and notifications.
Automation includes weekday reminders, keyword forwarding and startup messages.
Adjust chat and sender filters and arrange actions in the form. The preview updates
as you edit. Change the prefilled sample message to test the draft without invoking
handlers, sending messages or calling AI.
The trigger view shows the latest outcome, count and schedule. Automation reads
`config.json`, `config.yaml`, then `config.yml` in that order. Saving preserves the
existing file type. Use YAML source mode to preserve comments. The first Telegram
user to run an older configuration inherits its unassigned `state.json`. Run it
with the original user first. Other users keep separate state files. See the
[automation guide](./docs/automation_usage.md) for YAML, plugins and per-user state.

##### Pause, edit and retry

Paused tasks release their connections and stay paused across
server restarts. Resuming reloads the configuration and reruns automation startup
triggers. When saving an active configuration, confirm to pause and resume the running
persistent tasks that use it. Manually paused tasks remain paused. Wait for one-shot
runs to finish and stop all related tasks before deleting or renaming a configuration.
Runs with failed target details support retrying just those chats. Retrying repeats
their entire action sequences, including any steps that already sent messages.
A waiting task keeps its next run time. A finished task starts a separate one-shot run.

##### Statistics and maintenance

Success rates use actual chat attempts, including
retries. Legacy daily records have no attempt counts. Streaks use distinct dates with
at least one successful chat in the filtered records. If today has no record, the count
starts from yesterday. The maintenance panel migrates legacy JSON without replacing
existing SQLite records or deleting the originals. Date-based cleanup keeps the latest
check-in per task and user for scheduling. Clearing finished task history removes
its per-run logs and retains check-in records. Clearing user caches keeps sessions intact.

##### Backups

Importing a file creates an editable draft. Backups include saved task
configurations of all three types and may contain notification keys and HTTP headers.
Store them securely. Sessions, service and AI settings, runtime state and check-in records
are excluded. Restore can skip or overwrite existing names. It reports conflicts
with running tasks and never starts tasks.

##### Settings

Explicit startup options and environment variables take precedence.
The default account and log level take effect immediately. Restart the server for
proxy changes. Use startup options to change work and session directories. AI settings
share a file with `llm-config`. Re-enter the key when changing the endpoint. With
`OPENAI_API_KEY` set, the model and endpoint are read-only. Rotating a file-backed
token invalidates the old token immediately. Update other clients accordingly.

By default, the console keeps the token in the current tab's
`sessionStorage`. Select “Remember Token in this browser” to save it in
`localStorage` after a successful connection. The same browser will reconnect
automatically when you reopen the same address. Use this only on a trusted
personal device. Click “Change Token” to clear the saved token.

The console is shipped as static assets and requires no Node.js runtime or
separate frontend service.

### Configure a Proxy (Optional)

`tg-signer` does not read the system proxy. Use the `TG_PROXY` environment
variable or the `--proxy` argument instead.

If the port is omitted, SOCKS4/5 defaults to `1080` and HTTP defaults to `8080`.

For example:

```sh
export TG_PROXY=socks5://127.0.0.1:7890
```

### Login

```sh
tg-signer login
```

Follow the prompts to enter your phone number and verification code. The command
will print your recent chats, so make sure the chat you want to use for
check-ins is included.

Signer `chat_id` also supports integer IDs and `@`-prefixed usernames such as
`@neo`.

For forum-style groups, the login output also prints each topic's
`message_thread_id`, which can be used directly with `--message-thread-id`.

If a target chat is not in the recent list, create a regular Telegram folder and
manually add the target chats. You can then load it by name or ID:

```sh
tg-signer list-folders
tg-signer login --from-folder Sign
# Use the ID when multiple folders have the same name
tg-signer login --from-folder 2
```

`--from-folder` discovers chats from the folder and is also available on `run`,
`run-once`, `multi-run`, `automation run`, and `monitor run`. When specified,
all manually included or pinned chats in the folder are loaded and
`--num-of-dialogs` is ignored. Folders whose membership is generated from
dynamic rules such as contacts, bots, groups, or channels are not supported;
use a regular folder containing only manually added chats.

### Time Zone

Scheduling-related commands such as `run` and `schedule-messages` resolve the
time zone in the following order:

1. the `TZ` environment variable
2. the local time zone recognized by Python
3. `Asia/Shanghai` as the final fallback

If you need schedules to follow a specific time zone, set `TZ` before starting
the process.

### Get Group Topic IDs

```sh
tg-signer list-topics --chat_id -1003763902761
```

This prints the visible topics in the forum group, including each
`message_thread_id`, title, and status, which makes topic-based configuration
much easier.

### Send a Message Once

```sh
tg-signer send-text 8671234001 hello  # Send 'hello' to chat_id '8671234001'
tg-signer send-text @neo hello  # Send 'hello' to username '@neo'
```

### Run a Check-in Task

```sh
tg-signer run
```

Or specify the task name in advance:

```sh
tg-signer run linuxdo
```

Then follow the prompts to configure it.

#### Custom prompts for image and math questions

In the console's check-in editor or the interactive CLI, set a system prompt for
each image selection (action 4) or math question (action 5). Leave `prompt` blank
or omit it to use the default. You can also edit the chat's `actions` array directly.

```json
[
  {"action": 1, "text": "checkin"},
  {"action": 4, "prompt": "Identify the central object. Ignore backgrounds and watermarks."},
  {"action": 5, "prompt": "Ignore question numbers. Solve only the expression on the last line."}
]
```

Each prompt replaces the default instructions for that action. The app supplies
the question and available options. For image questions it also supplies the
image and JSON output instructions. For math questions with buttons, the model
is asked to return the exact text of the selected option.

#### Example

```text
Start configuring task <linuxdo>
Check-in 1
1. Chat ID (from recent chats during login or @username): 7661096533
2. Chat name (optional): jerry bot
3. Send to a topic (`message_thread_id`)? (y/N): y
4. message_thread_id: 1
5. Start configuring <actions>. Please configure them in the real check-in order.
  1: Send plain text
  2: Send a Dice emoji
  3: Click a keyboard button based on text
  4: Select an option based on an image
  5: Reply to a math question

Action 1:
1. Enter the number of the action: 1
2. Enter the text to send: checkin
3. Continue adding actions? (y/N): y
Action 2:
1. Enter the number of the action: 3
2. Enter the keyboard button text to click: Check in
3. Continue adding actions? (y/N): y
Action 3:
1. Enter the number of the action: 4
Image recognition uses the configured LLM. Make sure your model supports image input.
2. Image prompt (leave blank for the default): Identify the central object. Ignore backgrounds and watermarks.
3. Continue adding actions? (y/N): y
Action 4:
1. Enter the number of the action: 5
Math questions are answered by the configured LLM.
2. Math prompt (leave blank for the default): Ignore question numbers. Solve only the expression on the last line.
3. Continue adding actions? (y/N): y
Action 5:
1. Enter the number of the action: 2
2. Enter the dice emoji to send (for example 🎲, 🎯): 🎲
3. Continue adding actions? (y/N): n
Set `OPENAI_API_KEY` or save your settings with `tg-signer llm-config`.
The default model is `gpt-6-luna`. Use `OPENAI_MODEL` and `OPENAI_BASE_URL` to override the model and API endpoint.
6. Delete the check-in message after N seconds (wait N seconds after sending before deleting; enter '0' for immediate deletion, or press Enter to keep it), N: 10
╔════════════════════════════════════════════════╗
║ Chat ID: 7661096533                            ║
║ Name: jerry bot                                ║
║ Message Thread ID: 1                           ║
║ Delete After: 10                               ║
╟────────────────────────────────────────────────╢
║ Actions Flow:                                  ║
║ 1. [Send plain text] Text: checkin             ║
║ 2. [Click by text] Click: Check in             ║
║ 3. [Select by image]                           ║
║ 4. [Reply to math question]                    ║
║ 5. [Send Dice emoji] Dice: 🎲                  ║
╚════════════════════════════════════════════════╝
Check-in 1 configured successfully

Continue configuring check-ins? (y/N): n
Daily check-in time (time or crontab expression, such as '06:00:00' or '0 6 * * *'):
Random time deviation in seconds (default is 0): 300
```

### Configure and Run Monitoring

```sh
tg-signer monitor run my_monitor
```

Then follow the prompts.

#### Example

```text
Start configuring task <my_monitor>
Both chat IDs and user IDs support either integer IDs or string usernames. Usernames must start with @, such as @neo.

Configure monitor item 1
1. Chat ID (the ID shown in the recent chats output during login): -4573702599
2. Match rule ('exact', 'contains', 'regex', 'all'): contains
3. Rule value (required): kfc
4. Only match messages from specific user IDs (comma-separated; press Enter to match all): @neo
5. Default text to send: V Me 50
6. Regex used to extract the text to send from the message:
7. Delete the sent message after N seconds (wait N seconds after sending before deleting; enter '0' for immediate deletion, or press Enter to keep it), N:
Continue configuring? (y/N): y

Configure monitor item 2
1. Chat ID (the ID shown in the recent chats output during login): -4573702599
2. Match rule ('exact', 'contains', 'regex'): regex
3. Rule value (required): Participation keyword: 「.*?」
4. Only match messages from specific user IDs (comma-separated; press Enter to match all): 61244351
5. Default text to send:
6. Regex used to extract the text to send from the message: Participation keyword: 「(?P<keyword>(.*?))」\n
7. Text template to send (supports {extracted}/{group1}/named groups; press Enter if not needed): Join {keyword}
8. Delete the sent message after N seconds (wait N seconds after sending before deleting; enter '0' for immediate deletion, or press Enter to keep it), N: 5
Continue configuring? (y/N): y

Configure monitor item 3
1. Chat ID (the ID shown in the recent chats output during login): -4573702599
2. Match rule (exact, contains, regex, all): all
3. Only match messages from specific user IDs (comma-separated; press Enter to match all):
4. Always ignore messages sent by yourself (y/N): y
5. Default text to send (press Enter if not needed):
6. Use AI to reply? (y/N): n
7. Regex used to extract the text to send from the message (press Enter if not needed):
8. Push messages through ServerChan? (y/N): n
9. Forward to external endpoints (UDP, HTTP)? (y/N): y
10. Forward to UDP? (y/N): y
11. Enter the UDP server address and port (for example `127.0.0.1:1234`): 127.0.0.1:9999
12. Forward to HTTP? (y/N): y
13. Enter the HTTP endpoint (for example `http://127.0.0.1:1234`): http://127.0.0.1:8000/tg/user1/messages
Continue configuring? (y/N): n
```

#### Explanation

1. Both `chat_id` and `user_id` support integer IDs and string usernames.
   Usernames must start with `@`, so use `@neo` instead of `neo`. Note that a
   username may not exist. In the example above, `chat_id=-4573702599` means the
   rule only applies to that chat.

2. Matching rules are currently all case-insensitive:

   1. `exact` means exact match. The message content must equal the configured
      value.

   2. `contains` means substring matching. For example, if `contains="kfc"`,
      the message `"I like MacDonalds rather than KfC"` still matches.

   3. `regex` means regular expression matching. See
      [Python regular expressions](https://docs.python.org/3/library/re.html).
      A match is triggered as soon as the pattern is found anywhere in the
      message. In the example above, `Participation keyword: 「.*?」` can match
      a message like:

      `A new lottery has been created... Participation keyword: 「I want to join」`

      `Please DM the bot first`

   4. You can restrict matches to messages from specific users only, for
      example, group admins instead of any random participant.

   5. You can configure a default outgoing text, meaning the configured text is
      sent immediately whenever a message matches.

   6. You can extract outgoing text with a regex such as
      `Participation keyword: 「(?P<keyword>.*?)」\n`. Use parentheses `(...)` to
      capture the text you want. That pattern can extract `I want to join` from
      the example in step 3 and send it automatically. If you configure a send
      text template, use `{extracted}` or `{group1}` for the first capture group,
      or a named group such as `{keyword}`. For example, `Join {keyword}` sends
      `Join I want to join`.

3. The `Message` structure looks like this:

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
        "title": "Test Group",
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
    "text": "test, hello",
    "video_processing_pending": false,
    "outgoing": false
}
```

#### Example Runtime Output

```text
[INFO] [tg-signer] 2024-10-25 12:29:06,516 core.py 458 Starting monitoring...
[INFO] [tg-signer] 2024-10-25 12:29:37,034 core.py 439 Matched monitor item: MatchConfig(chat_id=-4573702599, rule=contains, rule_value=kfc), default_send_text=V me 50, send_text_search_regex=None
[INFO] [tg-signer] 2024-10-25 12:29:37,035 core.py 442 Sending text: V me 50
[INFO] [tg-signer] 2024-10-25 12:30:02,726 core.py 439 Matched monitor item: MatchConfig(chat_id=-4573702599, rule=regex, rule_value=参与关键词：「.*?」), default_send_text=None, send_text_search_regex=参与关键词：「(?P<keyword>(.*?))」\n
[INFO] [tg-signer] 2024-10-25 12:30:02,727 core.py 442 Sending text: 我要抽奖
[INFO] [tg-signer] 2024-10-25 12:30:03,001 core.py 226 Message "我要抽奖" to -4573702599 will be deleted after 5 seconds.
[INFO] [tg-signer] 2024-10-25 12:30:03,001 core.py 229 Waiting...
[INFO] [tg-signer] 2024-10-25 12:30:08,260 core.py 232 Message "我要抽奖" to -4573702599 deleted!
```

### Changelog

The changelog has moved to [CHANGELOG.md](CHANGELOG.md#changelog).

### Configuration and Data Storage

Data and configuration are stored in the `.signer` directory by default. If you
run `tree .signer`, you will see:

```text
.signer
├── .openai_config.json  # Optional LLM configuration
├── server_settings.json  # Console preferences for account, logging and proxy
├── data.sqlite3  # Check-in records, daily chat counts and server task history
├── active_tasks.json  # Persistent tasks to restart with the server
├── monitors  # Monitor tasks
│   ├── my_monitor  # Monitor task name
│       └── config.json  # Monitor configuration
├── users
│   └── 123456789
│       ├── latest_chats.json  # Recently fetched chats
│       └── me.json  # Personal profile
├── automations
│   └── my_auto
│       ├── config.json  # Also supports config.yaml and config.yml
│       └── state.json  # Additional users have state.<user_id>.json
└── signs  # Check-in tasks
    └── linuxdo  # Check-in task name
        ├── config.json  # Check-in configuration
        ├── 123456789
        │   └── sign_record.json  # Legacy JSON check-in records (still supported for migration)
        └── sign_record.json  # Even older JSON path (still supported for migration)

```

After migrating to SQLite, new check-in records are written only to
`data.sqlite3`, but old `sign_record.json` files can still be read. If legacy
JSON is detected while running a task, the program prints a notice and tries to
import that task's historical records into SQLite automatically.
