import {
  msg, join, setText, setAttr, setValidity, textNode, uiError,
  errorMessage, serverMessage, displayDate, initLanguage,
} from "./i18n.js";
import { $, $$, check, dialog, element, formatTime, replaceChildren } from "./ui.js";
import { createRecords, createUsers, createLogControls } from "./activity.js";
import { createSettings } from "./settings.js";
import { createTools } from "./tools.js";
import { createConfigs, pathFor } from "./configs.js";
import { renderReview } from "./config-review.js";
import { createChatPicker, createRecentChatsDialog } from "./chat-picker.js";
import { createTaskTable, active as ACTIVE_STATUSES } from "./tasks.js";

const STATUS_LABELS = {
  starting: msg("starting"),
  running: msg("running"),
  paused: msg("paused"),
  stopping: msg("stopping"),
  completed: msg("completed"),
  partial: msg("partial"),
  stopped: msg("stopped"),
  failed: msg("failed"),
};
const PAGE_META = {
  overview: [msg("overview"), "OVERVIEW"],
  tasks: [msg("tasks"), "TASKS"],
  accounts: [msg("accounts"), "ACCOUNTS"],
  configs: [msg("configs"), "CONFIGS"],
  settings: [msg("settings"), "SETTINGS"],
  tools: [msg("tools"), "TOOLS"],
  activity: [msg("runtime"), "RUNTIME"],
};
let dialogRequest = 0;
const state = {
  token: "",
  authenticated: false,
  page: "overview",
  taskFilter: "all",
  tasks: [],
  configs: { signer: [], monitor: [], automation: [] },
  configKind: "signer",
  logs: [],
  selectedLog: "signer.log",
};

function setUpdated() {
  const time = displayDate(new Date(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  setText($("#last-updated"), msg("updated", time));
}

function toast(message, isError = false) {
  const node = element(
    "div",
    { className: `toast${isError ? " is-error" : ""}`, role: "status" },
    message,
  );
  $("#toast-region").replaceChildren(node);
  window.setTimeout(() => node.remove(), 3600);
}

// 自动连接时不挂载密码表单，也不把已保存的 Token 回填到输入框。
const TOKEN_KEY = "tg-signer-api-token";
const authLayer = $("#auth-template").content.querySelector("#auth-layer");
initLanguage(authLayer);
const tokenInput = $("#api-token", authLayer);
const toggleToken = $("#toggle-token", authLayer);
const rememberToken = $("#remember-token", authLayer);

function clearSavedToken(token) {
  for (const storage of [sessionStorage, localStorage]) {
    if (token === undefined || storage.getItem(TOKEN_KEY) === token) storage.removeItem(TOKEN_KEY);
  }
}

function showAuth(message = "") {
  state.authenticated = false;
  $$("dialog[open]").forEach((view) => view.close());
  $("#settings-grid").replaceChildren();
  $("#tool-form").reset();
  $("#connecting").hidden = true;
  $(".app-shell").hidden = true;
  if (!authLayer.isConnected) document.body.append(authLayer);
  setText($("#auth-error", authLayer), message);
  tokenInput.focus();
}

function hideAuth() {
  tokenInput.value = "";
  tokenInput.type = "password";
  rememberToken.checked = false;
  setText(toggleToken, msg("show"));
  $("#auth-template").content.append(authLayer);
  $("#connecting").hidden = true;
  $(".app-shell").hidden = false;
}

async function api(path, options = {}) {
  const token = state.token;
  const headers = new Headers(options.headers || {});
  headers.set("Accept", "application/json");
  headers.set("Authorization", `Bearer ${token}`);
  let body = options.body;
  if (body !== undefined && !(body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(path, { ...options, headers, body });
  } catch (error) {
    throw uiError(msg("unreachable", errorMessage(error)));
  }

  if (response.status === 204) return null;
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json") ? await response.json() : null;
  if (response.status === 401 && token === state.token) {
    // 其他标签页可能已保存了新的 Token。
    clearSavedToken(token);
    state.token = "";
    showAuth(msg("expiredToken"));
  }
  if (!response.ok) {
    const problem = payload?.error;
    const error = uiError(problem?.message
      ? serverMessage(problem.message, problem.code)
      : msg("httpError", response.status));
    error.status = response.status;
    error.code = payload?.error?.code;
    throw error;
  }
  return payload;
}

async function checkHealth() {
  try {
    const response = await fetch("/api/v1/health/ready", {
      headers: { Accept: "application/json" },
    });
    const health = await response.json();
    const online = response.ok && health.status === "ok";
    $("#server-state-dot").classList.toggle("is-online", online);
    setText($("#server-state-text"), online ? msg("connected") : msg("notReady"));
    $("#server-version").textContent = health.version || "—";
    return online;
  } catch {
    $("#server-state-dot").classList.remove("is-online");
    setText($("#server-state-text"), msg("offline"));
    setText($("#server-version"), "—");
    return false;
  }
}

async function connect(token, storage) {
  state.token = token.trim();
  if (!state.token) {
    showAuth(msg("enterToken"));
    return;
  }
  const tasks = await api("/api/v1/tasks");
  state.tasks = tasks;
  state.authenticated = true;
  if (storage) {
    clearSavedToken();
    storage.setItem(TOKEN_KEY, state.token);
  }
  updateTaskMetrics();
  hideAuth();
  await followAddress(true);
}

function statusBadge(task) {
  const status = task.status === "completed" && task.result?.outcome === "partial"
    ? "partial" : task.status;
  return element(
    "span",
    { className: `status-badge status-${status}` },
    STATUS_LABELS[status] || status,
  );
}

function kindMark(kind) {
  return element("span", { className: "kind-mark", "aria-hidden": "true" }, kind.slice(0, 2).toUpperCase());
}

function taskIdentity(task) {
  const text = element(
    "span",
    {},
    element("span", { className: "task-name" }, task.task_name),
    element("span", { className: "task-subtitle" }, task.id.slice(0, 10)),
  );
  if (task.warning) {
    text.append(element("span", { className: "task-warning", role: "status" }, serverMessage(task.warning)));
  }
  const result = task.result;
  if (Array.isArray(result?.failed_chats)) {
    text.append(element("span", { className: "task-result" },
      msg("checkInResult", result.succeeded, result.total, result.failed)));
  }
  return element("button", {
    type: "button",
    className: "task-identity",
    "aria-haspopup": "dialog",
    "aria-label": msg("viewTaskLog", task.task_name, task.account, task.id.slice(0, 10)),
  }, kindMark(task.kind), text);
}

function updateTaskMetrics() {
  const active = state.tasks.filter((task) => ACTIVE_STATUSES.has(task.status)).length;
  const failed = state.tasks.filter((task) => task.status === "failed").length;
  const paused = state.tasks.filter((task) => task.status === "paused").length;
  setText($("#metric-paused"), paused ? msg("pausedCount", paused) : msg("includesStarting"));
  const next = state.tasks.filter((task) => task.next_run_at).sort((a, b) => Date.parse(a.next_run_at) - Date.parse(b.next_run_at))[0];
  setText($("#overview-next"), next
    ? msg("nextRun", formatTime(next.next_run_at), next.account, next.task_name)
    : msg("noScheduled"));
  $("#metric-running").textContent = String(active);
  $("#metric-failed").textContent = String(failed);
  $("#nav-task-count").textContent = String(active);
  $("#nav-task-count").hidden = active === 0;
}

function renderRecentTasks() {
  const container = $("#recent-tasks");
  if (!state.tasks.length) {
    replaceChildren(container, [
      element(
        "div",
        { className: "empty-state" },
        element("strong", {}, msg("noTasks")),
        element("span", {}, msg("startHint")),
      ),
    ]);
    return;
  }
  const rows = state.tasks.slice(0, 5).map((task) =>
    element(
      "div",
      { className: "task-row", onClick: () => openTaskLog(task) },
      taskIdentity(task),
      statusBadge(task),
    ),
  );
  replaceChildren(container, [element("div", { className: "task-list" }, rows)]);
}

const renderTaskTable = createTaskTable({
  api, toast, state, loadTasks, taskIdentity, statusBadge, openTaskLog, openTaskDialog,
});

async function loadTasks(render = true) {
  const [tasks, stats] = await Promise.all([api("/api/v1/tasks"),
    state.page === "overview" ? api("/api/v1/sign-records/stats?today_only=true") : null]);
  state.tasks = tasks;
  const attempted = stats?.days.reduce((sum, item) => sum + item.attempted, 0);
  if (stats) {
    const succeeded = stats.days.reduce((sum, item) => sum + item.succeeded, 0);
    setText($("#overview-day"), msg("todayByChat", stats.today));
    setText($("#overview-outcome"), attempted
      ? msg("stats", succeeded, attempted - succeeded)
      : msg("noStats"));
    if (attempted || tasks.length) $("#page-overview").classList.remove("is-new");
  }
  updateTaskMetrics();
  if (render) {
    renderRecentTasks();
    renderTaskTable();
  } else if (state.page === "overview") {
    renderRecentTasks();
  } else if (state.page === "tasks") {
    renderTaskTable();
  }
  return attempted;
}

async function loadConfigNames(kind) {
  state.configs[kind] = await api(`/api/v1/configs/${kind}`);
  return state.configs[kind];
}

function loadAllConfigs() {
  return Promise.all(Object.keys(state.configs).map(loadConfigNames));
}

async function refreshOverview() {
  await checkHealth();
  const [attempted, configs, users, accounts] = await Promise.all([
    loadTasks(false),
    loadAllConfigs(),
    api("/api/v1/users"),
    api("/api/v1/accounts"),
  ]);
  const count = configs.flat().length;
  const needsAccount = !accounts.accounts.length;
  const guide = !attempted && !state.tasks.length && (needsAccount || !count);
  $("#page-overview").classList.toggle("is-new", guide);
  $("#first-account").hidden = !needsAccount;
  $("#first-account").onclick = () => openLogin(accounts);
  $$(".setup-steps li").forEach((item, i) => {
    item.toggleAttribute("data-current", i === (needsAccount ? 0 : 1));
  });
  setText($("#setup-title"), needsAccount ? msg("getStarted") : msg("chooseGoal"));
  setText($("#setup-hint"), needsAccount
    ? msg("loginGuide")
    : msg("goalGuide"));
  $("#metric-configs").textContent = String(count);
  $("#metric-users").textContent = String(users.length);
  renderRecentTasks();
}

const renderRecords = createRecords({ api, refresh: refreshActivity });
const renderUsers = createUsers({ api, refresh: refreshActivity, toast });

function renderLogOptions() {
  const select = $("#log-name");
  const labels = { "signer.log": msg("signerLog"), "tasks.log": msg("taskLog") };
  const options = state.logs.map((name) => element("option", { value: name }, labels[name] || name));
  if (!options.length) options.push(element("option", { value: "" }, msg("noTaskLog")));
  replaceChildren(select, options);
  if (state.selectedLog && state.logs.includes(state.selectedLog)) {
    select.value = state.selectedLog;
  } else {
    state.selectedLog = state.logs[0] || "";
    select.value = state.selectedLog;
  }
  select.disabled = !state.logs.length;
}

const renderLog = createLogControls($("#log-view"), () => state.selectedLog);
const renderTaskLog = createLogControls($("#task-log-view"), () => "task-" + logTask.id + ".log");

const taskLogDialog = $("#task-log-dialog");
let logTask = null;

function renderTaskLogInfo(task) {
  $("#task-log-status").replaceChildren(statusBadge(task));
  setText($("#task-log-info"), join([
    task.account, msg(task.kind), task.mode === "one_shot" ? msg("oneShot") : msg("persistent"),
    task.id.slice(0, 10), msg("startedAt", formatTime(task.started_at)),
    ...(task.next_run_at ? [msg("nextAt", formatTime(task.next_run_at))] : []),
    ...(task.finished_at ? [msg("endedAt", formatTime(task.finished_at))] : []),
  ], " · "));
  $("#task-log-auto").disabled = !ACTIVE_STATUSES.has(task.status);
}

function openTaskLog(task) {
  logTask = { ...task };
  setText($("#task-log-title"), msg("taskLogTitle", task.task_name));
  renderTaskLogInfo(task);
  renderTaskLog([], msg("loadingLogs"), true, true);
  $("#task-log-hint").textContent = "";
  taskLogDialog.showModal();
  loadTaskLog(true);
}

async function loadTaskLog(initial = false) {
  const task = logTask;
  const path = `/api/v1/tasks/${encodeURIComponent(task.id)}`;
  const refresh = $("#task-log-refresh");
  refresh.disabled = true;
  try {
    const log = await api(`${path}/logs`);
    if (logTask !== task) return;
    // 日志可能先于任务列表进入终态，签到结果和结束时间以本次任务详情为准。
    if (task.status !== log.status || ACTIVE_STATUSES.has(log.status)) {
      const finished = await api(path);
      if (logTask !== task) return;
      Object.assign(task, finished);
    }
    renderTaskLogInfo({ ...task, status: log.status });
    renderTaskLog(log.lines, msg("noRunLog"), initial);
    setText($("#task-log-hint"), msg("runLogCount", log.lines.length));
  } catch (error) {
    if (logTask !== task) return;
    if (error.status === 401) taskLogDialog.close();
    if (initial) $("#task-log-view").textContent = "";
    if (error.status === 404) $("#task-log-auto").disabled = true;
    setText($("#task-log-hint"), error.status === 404
      ? msg("missingRun") : errorMessage(error));
  } finally {
    if (logTask === task) refresh.disabled = false;
  }
}

async function loadSelectedLog(silent = false) {
  if (!state.selectedLog) {
    renderLog([], msg("noLogs"), true);
    return;
  }
  try {
    const log = await api(`/api/v1/logs/${encodeURIComponent(state.selectedLog)}?tail=2000`);
    if (log.name !== state.selectedLog) return;
    const empty = log.name === "signer.log" ? msg("emptySignerLog") : msg("emptyTaskLog");
    renderLog(log.lines, empty, !silent);
    if (!silent) setUpdated();
  } catch (error) {
    if (!silent) toast(errorMessage(error), true);
  }
}

async function refreshActivity() {
  const [records, stats, users, logs] = await Promise.all([
    api("/api/v1/sign-records"),
    api("/api/v1/sign-records/stats"),
    api("/api/v1/users"),
    api("/api/v1/logs"),
  ]);
  state.logs = logs;
  renderRecords(records, stats);
  renderUsers(users);
  renderLogOptions();
  if ($("#activity-logs").classList.contains("is-active")) await loadSelectedLog(true);
}

async function refreshPage() {
  if (!state.authenticated) return;
  const refreshButton = $("#refresh-page");
  refreshButton.disabled = true;
  try {
    if (state.page === "overview") await refreshOverview();
    if (state.page === "tasks") await loadTasks();
    if (state.page === "accounts") await refreshAccounts();
    if (state.page === "settings") await settings.refresh();
    if (state.page === "configs") await configs.refresh(state.configKind);
    if (state.page === "activity") await refreshActivity();
    if (state.page === "tools") await tools.refresh(currentHash.split("/")[2]);
    setUpdated();
  } catch (error) {
    toast(errorMessage(error), true);
  } finally {
    refreshButton.disabled = false;
  }
}

const routes = new Set($$(".nav-item, .segmented a").map((link) => link.hash));
let currentHash = "";
let historyIndex = 0;

async function followAddress(initial = false) {
  if (!state.authenticated) return;
  const hash = routes.has(location.hash) ? location.hash : "#/overview";
  // 给浏览器原生的锚点历史编号，取消离开编辑页时回到原条目，保留前进和后退记录。
  const index = history.state?.index ?? (initial ? 0 : historyIndex + 1);
  history.replaceState({ index }, "", hash);
  const changed = hash !== currentHash;
  if (changed) {
    const loginPending = loginDialog.open && $("#submit-login").disabled;
    if (loginPending || (state.page === "configs" && !configs.confirmDiscard())) {
      history.go(historyIndex - index);
      return;
    }
    if (state.page === "settings") settings.leave();
    if (state.page === "tools") tools.leave();
    if (state.page === "configs") configs.leave();
    dialogRequest++;
    $$("dialog[open]").forEach((dialog) => dialog.close());
  }
  historyIndex = index;
  if (!changed && !initial) return;
  currentHash = hash;
  const [page, tab] = hash.slice(2).split("/");
  const samePage = !initial && state.page === page;
  if (changed && (!samePage || page === "configs")) window.scrollTo(0, 0);
  state.page = page;
  setText($("title"), join([PAGE_META[page][0], " · tg-signer Console"]));
  $$(".page").forEach((node) => node.classList.toggle("is-active", node.id === `page-${page}`));
  $$(".nav-item, .segmented a").forEach((link) => {
    const active = link.hash === (link.classList.contains("nav-item") ? `#/${page}` : hash);
    link.classList.toggle("is-active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  setText($("#page-title"), PAGE_META[page][0]);
  $("#breadcrumb").textContent = PAGE_META[page][1];
  $("#quick-start").hidden = page === "configs";
  if (page === "tasks") {
    state.taskFilter = tab || "all";
    if (samePage) return renderTaskTable();
  } else if (page === "configs") {
    const kind = tab || "signer";
    state.configKind = kind;
  } else if (page === "activity") {
    const panel = `activity-${tab || "records"}`;
    $$(".activity-panel").forEach((node) => node.classList.toggle("is-active", node.id === panel));
    if (samePage) {
      if (tab === "logs") await loadSelectedLog();
      return;
    }
  }
  if (initial && page !== "overview") checkHealth();
  await refreshPage();
}

let reviewRequest = 0;

async function reviewTask() {
  const id = ++reviewRequest;
  const kind = $("#task-kind").value;
  const name = $("#task-name").value;
  const oneShot = $("#task-mode").value === "one_shot";
  const submit = $("#submit-task");
  const review = $("#task-review");
  const effect = $("#task-effect");
  const error = $("#task-form-error");
  error.textContent = "";
  submit.disabled = true;
  review.hidden = true;
  effect.textContent = "";
  if (!name) return;
  $("#task-name-help").textContent = "";
  setText(effect, msg("loadingConfig"));
  try {
    const { payload } = await api(pathFor(kind, name));
    if (id !== reviewRequest) return;
    renderReview(review, kind, payload, { oneShot });
    setText(effect, oneShot ? msg("confirmOneHint")
      : kind === "signer" ? msg("confirmSignHint")
      : kind === "monitor" ? msg("confirmMonitorHint")
      : msg("confirmAutoHint"));
    if (review.hidden) setText(effect, kind === "signer" ? msg("noChatConfig") : msg("noRuleConfig"));
    submit.disabled = !$("#task-login").hidden || ($("#task-account").disabled && !$("#task-account").value);
  } catch (problem) {
    if (id !== reviewRequest) return;
    effect.textContent = "";
    setText(error, msg("readConfigFailed", errorMessage(problem)));
  }
}

function updateTaskForm(preferred = "") {
  const oneShot = $("#task-mode").value === "one_shot";
  const kind = $("#task-kind");
  if (oneShot) kind.value = "signer";
  kind.disabled = oneShot;
  setText($("#task-dialog-title"), oneShot ? msg("confirmCheckIn") : msg("confirmStart"));
  setText($("#submit-task"), oneShot ? msg("runNow") : msg("startTask"));
  const names = state.configs[kind.value].map((entry) => entry.name);
  const select = $("#task-name");
  const help = $("#task-name-help");
  const missing = preferred && !names.includes(preferred);
  const options = names.map((name) => element("option", { value: name }, name));
  if (names.length !== 1 || missing) {
    options.unshift(element("option", { value: "", disabled: true }, names.length ? msg("pickConfig") : msg("noKind")));
  }
  select.replaceChildren(...options);
  select.disabled = !names.length;
  // 历史任务的配置可能已删除或改名，不能自动改用其他配置。
  select.value = missing ? "" : preferred || (names.length === 1 ? names[0] : "");
  setText(help, missing ? msg("missingConfig", preferred) : "");
  if (!names.length) {
    const href = kind.value === "signer" ? "#/configs" : "#/configs/" + kind.value;
    help.append(element("a", { href, className: "text-button", onClick: () => $("#task-dialog").close() }, msg("goNew")));
  }
  reviewTask();
}

function folderOptions(folders) {
  return folders.map((folder) => {
    const dynamic = folder.dynamic_rules.length > 0;
    const detail = dynamic ? msg("dynamicFolder") : msg("chatCount", folder.chat_count);
    return element("option", { value: folder.id, disabled: dynamic },
      msg("folderOption", folder.name, folder.id, detail));
  });
}

let folderRequest = 0;
const recentOption = () => element("option", { value: "" }, msg("scanRecent"));

function syncDialogCount() {
  const folder = $("#task-folder");
  const multi = $("#task-multi").checked;
  if (multi) {
    setValidity(folder, "");
    $("#task-dialog-count").disabled = Boolean($("#task-common-folder").value.trim());
    return;
  }
  const invalid = folder.value === "unavailable";
  setValidity(folder, invalid ? msg("reselectFolder") : "");
  $("#task-dialog-count").disabled = Boolean(folder.value);
  $("#folder-warning").hidden = !invalid;
  if (invalid) $("#task-more").open = true;
}

async function loadFolders(refresh = false, preferred = "") {
  const requestId = ++folderRequest;
  const account = $("#task-account").value;
  const select = $("#task-folder");
  const hint = $("#folder-help");
  const button = $("#reload-folders");
  let previous = refresh ? select.value : preferred || "";
  if (!refresh) {
    replaceChildren(select, [recentOption()]);
    syncDialogCount();
  }
  select.disabled = true;
  button.disabled = true;
  setText(button, refresh ? msg("refreshing") : msg("refresh"));
  $("#folder-error").textContent = "";
  if (!account) {
    setText(hint, msg("selectFirst"));
    return;
  }
  if (!refresh) setText(hint, msg("loadingCache"));
  try {
    const snapshot = refresh
      ? await api("/api/v1/folders/refresh", { method: "POST", body: { account } })
      : await api(`/api/v1/folders?account=${encodeURIComponent(account)}`);
    if (requestId !== folderRequest) return;
    const { folders, updated_at: updatedAt } = snapshot;
    const options = folderOptions(folders);
    // CLI 启动的历史任务也可以按名称指定 Folder。
    if (previous && !options.some((option) => option.value === previous)) {
      const matches = folders.filter((folder) => folder.name === previous);
      if (matches.length === 1) previous = String(matches[0].id);
    }
    const missing = previous && !options.some((option) => option.value === previous && !option.disabled);
    const choices = [recentOption(), ...options];
    if (missing) choices.unshift(element("option", { value: "unavailable", disabled: true }, msg("pickFolder")));
    replaceChildren(select, choices);
    select.value = missing ? "unavailable" : previous;
    syncDialogCount();
    if (updatedAt) {
      const time = displayDate(updatedAt);
      setText(hint, msg(folders.length ? "lastUpdated" : "noRegularFolders", time));
    } else {
      setText(hint, msg("emptyFolders"));
    }
  } catch (error) {
    if (requestId !== folderRequest) return;
    if (!refresh) hint.textContent = "";
    setText($("#folder-error"), msg(refresh ? "refreshFailed" : "cacheFailed", errorMessage(error)));
  } finally {
    if (requestId === folderRequest) {
      button.disabled = false;
      setText(button, msg("refresh"));
      select.disabled = select.options.length === 1;
    }
  }
}


const recentChats = createRecentChatsDialog({ $, api, element });

async function refreshAccounts() {
  const data = await api("/api/v1/accounts");
  const { accounts, fixed, in_memory: memory, default_account: defaultName, profiles } = data;
  $("#add-account").hidden = fixed;
  $("#add-account").onclick = () => openLogin(data);
  $("#account-next").hidden = !accounts.length;
  setText($("#accounts-note"), fixed ? msg("fixedSession")
    : memory ? msg("inMemoryHint")
    : accounts.length ? msg("sessionListHint")
      : msg("addFirstAccount"));
  replaceChildren($("#account-list"), accounts.map((account) => {
    const profile = profiles[account];
    const status = element("small", { role: "status" }, profile
      ? [profile.name, profile.username && "@" + profile.username, profile.user_id].filter(Boolean).join(" · ")
      : msg("unchecked"));
    const action = (label, path, danger = false) => element("button", {
      type: "button", className: "button button-small " + (danger ? "button-danger-text" : "button-secondary"),
      async onClick(event) {
        if (danger && !confirm(msg("logoutConfirm", account))) return;
        const button = event.currentTarget;
        button.disabled = true;
        try {
          const result = await api("/api/v1/" + path, { method: "POST", body: { account } });
          if (danger) return await refreshAccounts();
          setText(status, path === "accounts/check"
            ? msg("sessionOk", result.name, result.user_id)
            : msg("foldersLoaded", result.folders.length));
        } catch (error) {
          setText(status, errorMessage(error));
        } finally {
          button.disabled = false;
        }
      },
    }, label);
    const recent = { type: "button", "aria-haspopup": "dialog", onClick: recentChats(account) };
    return element("div", { className: "account-row" },
      element("button", { ...recent, className: "account-identity", "aria-label": msg("viewRecent", account) },
        element("strong", {}, account, account === defaultName ? msg("defaultSuffix") : ""), status),
      action(msg("checkSession"), "accounts/check"),
      element("button", { ...recent, className: "button button-small button-secondary" }, msg("recentChats")),
      action(msg("fetchFolders"), "folders/refresh"),
      fixed ? null : element("button", { type: "button", className: "text-button", onClick: () => openLogin(data, account) }, msg("loginAgain")),
      fixed ? null : action(msg("logout"), "accounts/logout", true));
  }));
}

const loginDialog = $("#login-dialog");
let loginId;

function showLoginStep(step) {
  const [label, type, placeholder, submit] = {
    phone: [msg("phone"), "tel", "+86…", msg("sendCode")],
    session_string: ["Session String", "password", msg("sessionPlaceholder"), msg("verifyImport")],
    code: [msg("verificationCode"), "text", msg("enterCode"), msg("verify")],
    password: [msg("twoStep"), "password", msg("enterPassword"), msg("login")],
  }[step];
  $("#login-error").textContent = "";
  $("#login-method-field").hidden = Boolean(loginId);
  $("#login-account").readOnly = Boolean(loginId) || loginDialog.dataset.replace === "true";
  setText($("#login-label"), label);
  Object.assign($("#login-value"), { value: "", type });
  setAttr($("#login-value"), "placeholder", placeholder);
  setText($("#submit-login"), submit);
  $("#login-value").focus();
}

function openLogin({ accounts, default_account: defaultName, in_memory: memory }, replaceAccount) {
  const replace = Boolean(replaceAccount);
  const account = replaceAccount || (accounts.includes(defaultName) ? "" : defaultName);
  $("#login-form").reset();
  loginDialog.returnValue = "";
  loginDialog.dataset.replace = replace;
  setText($("#login-storage"), memory
    ? msg("memoryStorage")
    : msg("fileStorage"));
  setText($("#login-title"), replace ? msg("loginAgain") : msg("addAccount"));
  $("#login-account").value = account;
  setText($("#login-note"), replace ? msg("replaceSession")
    : state.page === "configs" ? msg("draftLogin")
    : msg("localName"));
  loginDialog.showModal();
  showLoginStep("phone");
  if (!account) $("#login-account").focus();
  return new Promise((resolve) => {
    loginDialog.addEventListener("close", () => resolve(loginDialog.returnValue), { once: true });
  });
}

function cancelLogin() {
  if (!$("#submit-login").disabled) loginDialog.close();
}

$("#login-method").onchange = (event) => showLoginStep(event.target.value);
$("#cancel-login").onclick = $(".dialog-close", loginDialog).onclick = cancelLogin;
loginDialog.oncancel = (event) => {
  if ($("#submit-login").disabled) event.preventDefault();
};
loginDialog.onclose = () => {
  $("#login-form").reset();
  if (loginId) api(`/api/v1/accounts/login/${loginId}`, { method: "DELETE" }).catch((error) => toast(errorMessage(error), true));
  loginId = null;
};
$("#login-form").onsubmit = async (event) => {
  event.preventDefault();
  const account = $("#login-account").value.trim();
  const value = $("#login-value").value;
  const body = loginId ? { value } : {
    account, replace: loginDialog.dataset.replace === "true", [$("#login-method").value]: value.trim(),
  };
  $("#submit-login").disabled = true;
  $("#login-method").disabled = $("#login-account").disabled = $("#login-value").disabled = true;
  $("#login-error").textContent = "";
  try {
    const result = await api("/api/v1/accounts/login" + (loginId ? "/" + loginId : ""), { method: "POST", body });
    loginId = result.login_id;
    if (loginId) return showLoginStep(result.step);
    loginDialog.close(account);
    toast(msg("signedIn", account));
    if (!$("#task-dialog").open && (state.page === "accounts" || state.page === "overview")) await refreshPage();
  } catch (error) {
    if (loginId && error.code !== "invalid_login") {
      loginId = null;
      showLoginStep($("#login-method").value);
    }
    $("#login-value").value = "";
    setText($("#login-error"), errorMessage(error));
  } finally {
    $("#submit-login").disabled = false;
    $("#login-method").disabled = $("#login-account").disabled = $("#login-value").disabled = false;
    if (loginDialog.open) $("#login-value").focus();
  }
};

function populateAccounts(select, { accounts, fixed, default_account: defaultAccount, profiles }) {
  const options = accounts.map((name) => {
    const suffix = fixed ? msg("fixedSuffix") : name === defaultAccount ? msg("defaultSuffix") : "";
    const profile = profiles[name];
    const display = profile ? [profile.name, profile.username && `@${profile.username}`].filter(Boolean).join(" ") : "";
    return element("option", { value: name }, name, display ? ` · ${display}` : "", suffix);
  });
  if (!accounts.includes(defaultAccount)) {
    options.unshift(element("option", { value: "", disabled: true },
      accounts.length ? msg("chooseAccount") : msg("notSignedIn")));
  }
  replaceChildren(select, options);
  select.value = accounts.includes(defaultAccount) ? defaultAccount : "";
  select.disabled = fixed || !accounts.length;
}

const pickChat = createChatPicker({ $, api, element, populateAccounts, folderOptions });

const settings = createSettings({ api, toast, updateToken(token) {
  const storage = localStorage.getItem(TOKEN_KEY) === state.token ? localStorage : sessionStorage;
  clearSavedToken();
  state.token = token;
  storage.setItem(TOKEN_KEY, token);
} });
const tools = createTools({ api, toast, populateAccounts, pickChat, openTaskLog });
const configs = createConfigs({ api, toast, pickChat, openLogin, openTaskDialog, loadConfigNames, loadAllConfigs });

function toggleMulti() {
  const multi = $("#task-multi").checked;
  $("#task-multi-panel").hidden = $("#task-multi-folder").hidden = !multi;
  $("#task-single").hidden = $("#task-single-folder").hidden = multi;
  $("#task-account").required = !multi;
  if (multi && !$("#task-accounts :checked")) {
    for (const input of $$("#task-accounts input")) input.checked = input.value === $("#task-account").value;
  }
  syncDialogCount();
}

async function loadAccounts(discovery, request) {
  const select = $("#task-account");
  const login = $("#task-login");
  login.hidden = true;
  select.disabled = true;
  $("#task-multi-toggle").hidden = true;
  $("#task-accounts").replaceChildren();
  toggleMulti();
  replaceChildren(select, [element("option", { value: "" }, msg("loadingAccounts"))]);
  $("#account-help").textContent = "";
  loadFolders();
  try {
    const data = await api("/api/v1/accounts");
    if (request !== dialogRequest) return;
    populateAccounts(select, data);
    $("#task-multi-toggle").hidden = data.accounts.length < 2;
    $("#task-accounts").replaceChildren(...data.accounts.map((name) =>
      check(name, element("input", { type: "checkbox", value: name }))));
    if (!data.accounts.length) {
      login.hidden = false;
      login.onclick = async () => {
        const account = await openLogin(data);
        if (!account || request !== dialogRequest) return;
        await loadAccounts({ account }, request);
        if (request === dialogRequest) reviewTask();
      };
    } else if (discovery && data.accounts.includes(discovery.account)) {
      select.value = discovery.account;
    } else if (discovery?.account) {
      setText($("#account-help"), msg("oldAccount", discovery.account));
      if (!data.fixed) {
        select.options.add(element("option", { value: "" }, msg("pickAnotherAccount")), 0);
        select.value = "";
      }
    }
    if (!discovery?.account && data.accounts.length === 1) select.value = data.accounts[0];
    await loadFolders(false, select.value === discovery?.account ? discovery.folder : "");
  } catch (error) {
    if (request !== dialogRequest) return;
    replaceChildren(select, [element("option", { value: "" }, msg("accountsFailed"))]);
    setText($("#account-help"), error.status === 404
      ? msg("noAccountsApi")
      : errorMessage(error));
  }
}

async function openTaskDialog(oneShot = false, name = "", discovery = null) {
  const request = ++dialogRequest;
  $("#task-form").reset();
  setText($("#task-all-accounts"), msg("selectAll"));
  $("#task-mode").value = oneShot ? "one_shot" : "persistent";
  $("#task-more").open = Boolean(discovery?.folder);
  $("#task-dialog-count").value = discovery?.num_of_dialogs ?? (oneShot ? 50 : 20);
  $("#task-form-error").textContent = "";
  try {
    await Promise.all([loadAccounts(discovery, request), loadAllConfigs()]);
  } catch (error) {
    if (request === dialogRequest) toast(errorMessage(error), true);
    return;
  }
  if (request !== dialogRequest) return;
  $("#task-kind").value = discovery?.kind ?? Object.keys(state.configs).find((k) => state.configs[k].length) ?? "signer";
  updateTaskForm(name);
  $("#task-dialog").showModal();
}

async function submitTask(event) {
  event.preventDefault();
  const mode = $("#task-mode").value;
  const payload = {
    task_name: $("#task-name").value.trim(),
    num_of_dialogs: Number($("#task-dialog-count").value),
  };
  const multi = $("#task-multi").checked;
  const accounts = multi ? $$("#task-accounts input:checked").map((input) => input.value)
    : [$("#task-account").value].filter(Boolean);
  const error = $("#task-form-error");
  error.textContent = "";
  if (!accounts.length) {
    setText(error, msg("selectSignedIn"));
    return;
  }
  const folder = $(multi ? "#task-common-folder" : "#task-folder").value.trim();
  if (!multi && folder && $("#task-folder").disabled) {
    setText(error, msg("waitFolders"));
    return;
  }
  if (folder) {
    payload.folder = folder;
    delete payload.num_of_dialogs;
  }
  if (!payload.task_name) {
    setText(error, msg("chooseSaved"));
    return;
  }
  if (mode === "persistent") payload.kind = $("#task-kind").value;
  if (multi && !confirm(msg(mode === "persistent" ? "multiConfirm" : "multiCheckIn",
      accounts.length, payload.task_name))) return;

  const submitButton = $("#submit-task");
  submitButton.disabled = true;
  $("#task-form .dialog-body").inert = true;
  const request = dialogRequest;
  try {
    const path = mode === "one_shot" ? "/api/v1/actions/run-once" : "/api/v1/tasks";
    const responses = await Promise.allSettled(accounts.map((account) =>
      api(path, { method: "POST", body: { ...payload, account } })));
    if (request !== dialogRequest || !state.authenticated) return;
    const failed = responses.flatMap((item, i) =>
      item.status === "rejected" ? [join([accounts[i], errorMessage(item.reason)], " · ")] : []);
    if (failed.length === accounts.length) {
      setText(error, join(failed, "\n"));
      return;
    }
    $("#task-dialog").close();
    if (state.page === "configs") {
      const task = responses.find((item) => item.status === "fulfilled").value;
      const link = multi ? element("a", { className: "text-button", href: "#/tasks" }, msg("viewTasks"))
        : element("button", { type: "button", className: "text-button", onClick: () => openTaskLog(task) }, msg("viewThisLog"));
      $("#config-status").replaceChildren(textNode(msg("submitted", task.task_name)), " ", link);
    }
    if (failed.length) {
      dialog(msg("partialStart"), ...failed.map((message) => element("div", { className: "result-row" }, message)));
    } else toast(msg(mode === "one_shot" ? "checkInSubmitted" : "taskStarted", accounts.length));
    await loadTasks();
  } catch (problem) {
    toast(errorMessage(problem), true);
  } finally {
    $("#task-form .dialog-body").inert = false;
    submitButton.disabled = false;
  }
}

function bindEvents() {
  document.addEventListener("click", () => $("#toast-region").replaceChildren(), true);
  $(".dialog-close", taskLogDialog).onclick = () => taskLogDialog.close();
  taskLogDialog.onclose = () => { logTask = null; };
  $("#task-log-refresh").onclick = () => loadTaskLog();
  window.addEventListener("hashchange", () => followAddress());
  $("#refresh-page").addEventListener("click", () => {
    if (state.page === "configs" && !configs.confirmDiscard()) return;
    refreshPage();
  });
  $("#quick-start").addEventListener("click", () => openTaskDialog(false));
  $("#quick-run-once").addEventListener("click", () => openTaskDialog(true));
  $("#quick-sign-log").addEventListener("click", () => {
    state.selectedLog = "signer.log";
  });
  $("#task-multi").onchange = toggleMulti;
  $("#task-common-folder").oninput = syncDialogCount;
  $("#task-all-accounts").onclick = () => {
    const items = $$("#task-accounts input");
    const checked = items.some((item) => !item.checked);
    for (const item of items) item.checked = checked;
    setText($("#task-all-accounts"), checked ? msg("clearSelection") : msg("selectAll"));
  };
  $("#task-account").addEventListener("change", () => {
    $("#account-help").textContent = "";
    loadFolders();
  });
  $("#task-folder").addEventListener("change", syncDialogCount);
  $("#reload-folders").addEventListener("click", () => loadFolders(true));
  $("#task-dialog").addEventListener("close", () => {
    folderRequest++;
    reviewRequest++;
    $("#task-review").replaceChildren();
  });
  $("#task-more").addEventListener("invalid", () => { $("#task-more").open = true; }, true);
  $("#task-form").addEventListener("submit", submitTask);
  $("#close-task-dialog").addEventListener("click", () => $("#task-dialog").close());
  $("#cancel-task-dialog").addEventListener("click", () => $("#task-dialog").close());
  $("#task-mode").addEventListener("change", () => {
    $("#task-dialog-count").value = $("#task-mode").value === "one_shot" ? 50 : 20;
    updateTaskForm($("#task-kind").value === "signer" ? $("#task-name").value : "");
  });
  $("#task-kind").addEventListener("change", () => updateTaskForm());
  $("#task-name").addEventListener("change", reviewTask);
  $("#log-name").addEventListener("change", (event) => {
    state.selectedLog = event.target.value;
    renderLog([], msg("loadingLogs"), true, true);
    loadSelectedLog();
  });
  $("#change-token").addEventListener("click", () => {
    if (state.page === "configs" && !configs.confirmDiscard()) return;
    if (state.page === "settings") settings.leave();
    if (state.page === "tools") tools.leave();
    if (state.page === "configs") configs.leave();
    clearSavedToken();
    state.token = "";
    showAuth();
  });
  toggleToken.addEventListener("click", () => {
    tokenInput.type = tokenInput.type === "password" ? "text" : "password";
    setText(toggleToken, tokenInput.type === "password" ? msg("show") : msg("hide"));
  });
  $("#auth-form", authLayer).addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("button[type='submit']", event.currentTarget);
    button.disabled = rememberToken.disabled = true;
    try {
      await connect(tokenInput.value, rememberToken.checked ? localStorage : sessionStorage);
    } catch (error) {
      showAuth(errorMessage(error));
    } finally {
      button.disabled = rememberToken.disabled = false;
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (!configs.dirty()) return;
    event.preventDefault();
    event.returnValue = "";
  });
}

async function bootstrap() {
  bindEvents();
  const savedToken = sessionStorage.getItem(TOKEN_KEY) || localStorage.getItem(TOKEN_KEY);
  if (savedToken) {
    try {
      await connect(savedToken);
    } catch (error) {
      showAuth(errorMessage(error));
    }
  } else {
    showAuth();
  }

  // 空闲时仍需发现 CLI 或另一个浏览器启动的任务。
  let polling = false;
  let lastPoll = Date.now();
  async function pollTasks() {
    if (polling || !state.authenticated || document.hidden || !["overview", "tasks"].includes(state.page)) return;
    polling = true;
    lastPoll = Date.now();
    try {
      await loadTasks(false);
      setUpdated();
    } catch {
      // 交互式刷新会显示错误；后台轮询保持静默。
    } finally {
      polling = false;
    }
  }
  document.addEventListener("visibilitychange", pollTasks);
  window.setInterval(() => {
    if (state.tasks.some((task) => ACTIVE_STATUSES.has(task.status)) || Date.now() - lastPoll >= 10000) pollTasks();
  }, 2500);

  window.setInterval(() => {
    if (!state.authenticated || document.hidden) return;
    if (logTask && $("#task-log-auto").checked && !$("#task-log-auto").disabled && !$("#task-log-refresh").disabled) {
      loadTaskLog();
    }
    if (
      state.page === "activity"
      && $("#activity-logs").classList.contains("is-active")
      && $("#log-auto-refresh").checked
    ) {
      loadSelectedLog(true);
    }
  }, 4000);
}

bootstrap();
