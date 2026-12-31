# API Server and web console guide

[Back to README](../README_EN.md) · [简体中文](./api_server_usage.md) · [Docker (Chinese)](../docker/README.md) · [API design (Chinese)](./api_server_design.md)

## Start the server and connect

```sh
pip install -U "tg-signer[api,yaml]"
tg-signer serve --host 127.0.0.1 --port 8080
```

Open the [web console](http://127.0.0.1:8080/console/). By default, the server creates `.signer/api.token` on first start.
If you set `--workdir`, look for `api.token` in that directory. Each working directory supports one server process with one worker.

The console opens in Chinese for Chinese browser locales and in English otherwise. Use **English** or **中文** on the connection screen or in the top bar. The browser remembers your choice. Switching languages preserves unsaved edits, bot commands and button text.

- Both the server and the `tg-signer server` client give `TG_SIGNER_API_TOKEN` priority. Use `--api-token-file` or `TG_SIGNER_API_TOKEN_FILE` to specify a token file.
- By default, the token stays in the current browser tab. Only select Remember token in this browser on a trusted personal device. Change token clears the saved token.
- If the server uses a token file, you can generate a new token in Settings. The old token expires immediately. Update other clients as well.
- Send `Authorization: Bearer <token>` with requests to the API, `/docs` and `/openapi.json`. Health checks are public. Use a reverse proxy with HTTPS for remote access.

## Sign in to Telegram

Open Accounts, add a local account name and enter your phone number, verification code and two-step password if enabled.
You can also import a Kurigram session string. Only submit credentials to a trusted local server or over HTTPS.

You can start editing a configuration before signing in. If you have no accounts, choosing a chat or member opens the sign-in dialog and preserves the draft.

| Session mode | What happens after a restart |
| --- | --- |
| File mode (default) | The server reuses `<account>.session` in the session directory. Check authorization in Accounts. |
| `tg-signer --in-memory serve` | Sign in again after restarting the server. A separate `tg-signer --in-memory login` process cannot authorize the server. |
| `--session-string` or `TG_SESSION_STRING` | Supply the session string at startup to bind the server to one account. Import legacy `.session_string` files manually. |

Stop tasks using a session before replacing it or logging out. Logging out revokes the Telegram session and, in memory mode, removes all aliases sharing it.
The working directory retains configurations, caches and check-in records in every session mode.

## Configure a task

| Goal | Where to start |
| --- | --- |
| Send a command, click a button or roll dice | In Configs → Check-in, choose an example and set the chat, actions and schedule. The preview shows the next five times in the server time zone, excluding random delays. |
| Reply or send a notification when a message matches | In Configs → Monitor, choose the chat, senders, match conditions and response. |
| Combine triggers, filters and actions | In Configs → Automation, choose a message, timer or startup trigger. See the [automation examples (Chinese)](./automation_usage.md). |
| Send a message manually or find members and topics | Open Message tools. Telegram delivers scheduled messages even when the server is offline. |

All three task types support form and JSON editing. Automation looks for `config.json`, `config.yaml` and `config.yml` in that order. Edit the YAML source directly to preserve comments.
Validate checks the configuration format. Simulate message tests monitor and automation rules against a draft without sending messages, calling AI or running handlers.

When upgrading an automation with a legacy `state.json` that has no user ID, run it with the original Telegram account first. The first user inherits that state. Other users get separate state files.

### Check-in actions

Actions run from top to bottom. For example, send `/start`, then click the button containing `Check in` in the bot's reply. Adapt both strings to your bot.

For image and math questions, set a separate `prompt` per action or leave it blank for the default. Image questions require a model that accepts images.
Configure the model under Settings → AI, run `tg-signer llm-config` or set `OPENAI_API_KEY` before starting the task. The server never prompts for a key.

### Message matching

Monitors support `exact`, `contains`, `regex` and `all`. Matching ignores case by default.
To reply with a reference number, match messages containing `Order`, set the extraction pattern to `Order (?P<code>\d+)` and use the reply template `Received {code}`.
The message `Order 123` produces `Received 123`. You can also reference the first capture group as `{group1}` or `{extracted}`.
For automatic replies, select Ignore my own messages to avoid replying to yourself.

- A sender list matches only the listed users. With the list empty, select **Ignore messages sent as a channel or group** to exclude channel identities and anonymous admins. Test this with **Sent as a channel or group** in Simulate message.
- Select **Reply to the matched message in the original chat** to link text, template and AI replies to the original message and keep its forum topic. Messages sent to another chat go out without the reply link. If one chat uses a numeric ID and the other a username, the offline preview cannot tell whether they refer to the same chat.
- When combining message and timer triggers, choose **Run this action on** for each action. See the [dynamic check-in example](./examples/cooldown.json).

### Find a missing chat or topic

1. Search by name, username or ID. The chat picker uses the cache when available. With no cache, it fetches up to 50 recent chats. Click Refresh chats to update the list.
2. If the chat is still missing, add it manually to a Telegram folder, refresh the folders and select it. Only manually added or pinned chats are supported. Use the folder ID if names collide.
3. For a forum group, choose a topic after selecting the group. If topics fail to load after an in-memory restart, refresh the chat list containing the group.

In the start dialog, expand Chat discovery to change the scan limit or choose a folder. Choosing a folder overrides the scan limit. The configuration determines the recipients.
Each launch looks up the selected folder again. If it no longer exists, a check-in task logs a warning and uses the configured chat IDs directly.
Ambiguous names, dynamic folders, login failures and network errors still raise errors.

## Start, pause and resume tasks

Save the configuration, select the account and review the actions. Select Run on multiple accounts to start one task per account.

- **Run once** performs a check-in immediately, even if you already checked in today. One-shot tasks never restart automatically.
- **Start task** keeps the task running. With no successful run on record, a check-in runs immediately. On restart, the server checks the last success against the schedule. For a daily 06:00 task that succeeded yesterday, restarting at 01:00 waits until 06:00. Restarting at 08:00 catches up once if today's check-in is still due.
- **Pause** releases the connection. Paused tasks stay paused after a restart. Resuming reloads the saved configuration. Stopped and finished tasks stay stopped.
- **Saving changes** to an active configuration asks for confirmation before restarting the persistent tasks that use it. Paused tasks stay paused. Wait for one-shot runs to finish. Stop related tasks before deleting or renaming a configuration.

Automation `startup` triggers run on every start and resume, including automatic recovery after a restart. They may send messages.

After a persistent task signs in, the server stores its launch parameters and Telegram user ID in `active_tasks.json` without session credentials.
Reuse the same working and session directories when restarting. If a local account name now belongs to a different Telegram user, the server skips recovery for that task.
Check the failed run's log, verify the account and choose Restart.

### Manage the server from the CLI

Open another terminal in the same directory. Substitute your saved configuration names, account and folder. Use the task ID from the first command to stop a task.

```sh
tg-signer server tasks
tg-signer server start signer my_sign --account alice
tg-signer server start monitor my_monitor
tg-signer server start automation my_auto --from-folder Sign
tg-signer server run-once my_sign --from-folder 7
tg-signer server stop TASK_ID
```

The `server` commands use HTTP. Set the server address with `TG_SIGNER_API_URL` or run `tg-signer server --api-url https://example.com tasks`.
`server run-once` waits for the result by default. Pass `--no-wait` to return immediately after submission.
Standalone commands such as `tg-signer run my_sign` run locally. Avoid using the same Telegram session in two processes at once.

## Check results and troubleshoot

- **Check-in results** count a chat as successful when all its actions finish. Check the bot's reply for confirmation. A partial success writes a daily record. If all chats fail or the list is empty, existing records stay unchanged. Local `run-once` and `server run-once` in wait mode then exit with a nonzero status.
- **Retry failed chats** repeats the full action sequence for each failed chat, including any messages already sent. A waiting task keeps its next scheduled time. Retrying a finished task creates a separate one-shot run.
- **Run logs** open from Tasks or Recent tasks on the overview. Active logs refresh every four seconds by default. The server retains the last 500 entries for each of the latest 200 finished runs. Press Ctrl+C once and wait for shutdown to preserve the logs.
- **Global logs** appear under Runtime → Logs. `signer.log` shows check-in progress and the next run. `tasks.log` tracks task status changes. Each keeps the latest 2,000 entries until the server restarts.
- **The calendar** under Runtime → Check-ins supports filters and CSV export. Partial successes count toward streaks. Success rates include retries and exclude legacy records without attempt counts.

## Backups and maintenance

- Back up all in Configs exports all three types of saved configuration. The file may contain notification keys and HTTP headers. Store it securely. It excludes sessions, server and AI settings, runtime state and check-in history.
- Restore lets you skip or overwrite matching names and reports conflicts. Restoring never starts a task. Importing a single file creates an editable draft.
- Under Check-in records, migrate legacy JSON without replacing existing SQLite records or deleting the originals. Date-based cleanup retains the latest record per task and user for scheduling.
- Clearing finished task history removes its run logs and keeps check-in records. Clearing the user cache leaves sessions intact.
- Changes to the default account and log level take effect immediately. Restart the server to apply proxy changes. Explicit startup options and environment variables take precedence.
