import { $, $$, check, dialog, element, errorMessage, formatTime, replaceChildren } from "./ui.js";
import { createSettings } from "./settings.js";
import { createTools } from "./tools.js";
import { createConfigs } from "./configs.js";
import { createChatPicker, createRecentChatsDialog } from "./chat-picker.js";

import { createTaskTable, active as ACTIVE_STATUSES } from "./tasks.js";

const STATUS_LABELS = {
  starting: "启动中",
  running: "运行中",
  paused: "已暂停",
  stopping: "停止中",
  completed: "已完成",
  partial: "部分成功",
  stopped: "已停止",
  failed: "失败",
};
const PAGE_META = {
  overview: ["概览", "OVERVIEW"],
  tasks: ["任务", "TASKS"],
  accounts: ["账户", "ACCOUNTS"],
  configs: ["配置", "CONFIGS"],
  settings: ["设置", "SETTINGS"],
  tools: ["消息工具", "TOOLS"],
  activity: ["运行信息", "RUNTIME"],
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
  records: [],
  users: [],
  logs: [],
  selectedLog: "signer.log",
};

function setUpdated() {
  $("#last-updated").textContent = `更新于 ${new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date())}`;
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
  $("#auth-error", authLayer).textContent = message;
  tokenInput.focus();
}

function hideAuth() {
  tokenInput.value = "";
  tokenInput.type = "password";
  rememberToken.checked = false;
  toggleToken.textContent = "显示";
  authLayer.remove();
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
    throw new Error(`无法连接 API Server：${errorMessage(error)}`);
  }

  if (response.status === 204) return null;
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json") ? await response.json() : null;
  if (response.status === 401 && token === state.token) {
    // 其他标签页可能已保存了新的 Token。
    clearSavedToken(token);
    state.token = "";
    showAuth("Token 已失效或不正确，请重新输入。");
  }
  if (!response.ok) {
    const message = payload?.error?.message || `请求失败（HTTP ${response.status}）`;
    const error = new Error(message);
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
    $("#server-state-text").textContent = online ? "已连接" : "尚未就绪";
    $("#server-version").textContent = health.version || "—";
    return online;
  } catch {
    $("#server-state-dot").classList.remove("is-online");
    $("#server-state-text").textContent = "无法连接";
    $("#server-version").textContent = "—";
    return false;
  }
}

async function connect(token, storage) {
  state.token = token.trim();
  if (!state.token) {
    showAuth("请输入 API Token。");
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
    text.append(element("span", { className: "task-warning", role: "status" }, task.warning));
  }
  const result = task.result;
  if (Array.isArray(result?.failed_chats)) {
    text.append(element("span", { className: "task-result" },
      `签到成功 ${result.succeeded}/${result.total}，失败 ${result.failed}`));
  }
  return element("button", {
    type: "button",
    className: "task-identity",
    "aria-haspopup": "dialog",
    "aria-label": `查看 ${task.task_name} 的运行日志，账户 ${task.account}，任务 ${task.id.slice(0, 10)}`,
  }, kindMark(task.kind), text);
}

function updateTaskMetrics() {
  const active = state.tasks.filter((task) => ACTIVE_STATUSES.has(task.status)).length;
  const failed = state.tasks.filter((task) => task.status === "failed").length;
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
        element("strong", {}, "暂无任务"),
        element("span", {}, "从右侧快捷操作启动第一个任务。"),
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
  state.tasks = await api("/api/v1/tasks");
  updateTaskMetrics();
  if (render) {
    renderRecentTasks();
    renderTaskTable();
  } else if (state.page === "overview") {
    renderRecentTasks();
  } else if (state.page === "tasks") {
    renderTaskTable();
  }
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
  const [, configs, users, accounts] = await Promise.all([
    loadTasks(false),
    loadAllConfigs(),
    api("/api/v1/users"),
    api("/api/v1/accounts"),
  ]);
  $("#first-account").hidden = accounts.accounts.length > 0;
  state.users = users;
  $("#metric-configs").textContent = String(configs.flat().length);
  $("#metric-users").textContent = String(users.length);
  renderRecentTasks();
}

async function refreshTasks() {
  await Promise.all([loadTasks(), loadAllConfigs()]);
  updateTaskNameOptions();
}

function flattenRecords() {
  return state.records
    .flatMap((group) =>
      group.records.map(([date, timestamp]) => ({
        task: group.task,
        userId: group.user_id || "—",
        date,
        timestamp,
        source: group.source,
      })),
    )
    .sort((left, right) => String(right.timestamp).localeCompare(String(left.timestamp)))
    .slice(0, 200);
}

function renderRecords() {
  const records = flattenRecords();
  $("#record-count").textContent = `${records.length} 条`;
  if (!records.length) {
    replaceChildren($("#record-list"), [
      element("div", { className: "empty-state" }, element("strong", {}, "暂无签到记录")),
    ]);
    return;
  }
  replaceChildren(
    $("#record-list"),
    records.map((record) =>
      element(
        "div",
        { className: "record-row" },
        element("strong", {}, record.task),
        element("span", {}, record.userId),
        element("span", {}, `${record.date} · ${formatTime(record.timestamp)}`),
        element("span", { className: "source-tag" }, record.source),
      ),
    ),
  );
}

function userDisplayName(user) {
  const data = user.data || {};
  return [data.first_name, data.last_name].filter(Boolean).join(" ") || data.username || `用户 ${user.user_id}`;
}

function renderUsers() {
  $("#user-count").textContent = `${state.users.length} 个`;
  if (!state.users.length) {
    replaceChildren($("#user-grid"), [
      element("div", { className: "empty-state" }, element("strong", {}, "暂无用户缓存")),
    ]);
    return;
  }
  replaceChildren(
    $("#user-grid"),
    state.users.map((user) => {
      const name = userDisplayName(user);
      const initial = [...name][0]?.toUpperCase() || "U";
      return element(
        "article",
        { className: "user-card" },
        element("span", { className: "user-avatar", "aria-hidden": "true" }, initial),
        element("strong", { title: name }, name),
        element("small", {}, `ID ${user.user_id}`),
        element("small", {}, `${user.latest_chats.length} 个缓存对话`),
      );
    }),
  );
}

function renderLogOptions() {
  const select = $("#log-name");
  const labels = { "signer.log": "签到日志", "tasks.log": "任务状态" };
  const options = state.logs.map((name) => element("option", { value: name }, labels[name] || name));
  if (!options.length) options.push(element("option", { value: "" }, "暂无任务日志"));
  replaceChildren(select, options);
  if (state.selectedLog && state.logs.includes(state.selectedLog)) {
    select.value = state.selectedLog;
  } else {
    state.selectedLog = state.logs[0] || "";
    select.value = state.selectedLog;
  }
  select.disabled = !state.logs.length;
}

function renderLog(view, lines, empty, followEnd) {
  const follow = followEnd || view.scrollHeight - view.scrollTop - view.clientHeight < 32;
  const content = lines.length ? lines.join("\n") : empty;
  if (view.textContent !== content) view.textContent = content;
  if (follow) view.scrollTop = view.scrollHeight;
}

const taskLogDialog = $("#task-log-dialog");
let logTask = null;

function renderTaskLogInfo(task) {
  $("#task-log-status").replaceChildren(statusBadge(task));
  $("#task-log-info").textContent = [
    task.account, task.kind, task.mode === "one_shot" ? "一次性" : "持久",
    task.id.slice(0, 10), `${formatTime(task.started_at)} 开始`,
    ...(task.next_run_at ? ["下次执行 " + formatTime(task.next_run_at)] : []),
    ...(task.finished_at ? [`${formatTime(task.finished_at)} 结束`] : []),
  ].join(" · ");
  $("#task-log-auto").disabled = !ACTIVE_STATUSES.has(task.status);
}

function openTaskLog(task) {
  logTask = { ...task };
  $("#task-log-title").textContent = `${task.task_name} · 运行日志`;
  renderTaskLogInfo(task);
  $("#task-log-view").textContent = "正在读取日志…";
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
    if (ACTIVE_STATUSES.has(task.status) && !ACTIVE_STATUSES.has(log.status)) {
      const finished = await api(path);
      if (logTask !== task) return;
      Object.assign(task, finished);
    }
    renderTaskLogInfo({ ...task, status: log.status });
    renderLog($("#task-log-view"), log.lines, "暂无运行日志", initial);
    $("#task-log-hint").textContent = `最近 ${log.lines.length} 条 · 最多保留 500 条`;
  } catch (error) {
    if (logTask !== task) return;
    if (error.status === 401) taskLogDialog.close();
    if (initial) $("#task-log-view").textContent = "";
    if (error.status === 404) $("#task-log-auto").disabled = true;
    $("#task-log-hint").textContent = error.status === 404
      ? "未找到该任务的运行记录。" : errorMessage(error);
  } finally {
    if (logTask === task) refresh.disabled = false;
  }
}

async function loadSelectedLog(silent = false) {
  if (!state.selectedLog) {
    $("#log-view").textContent = "暂无日志";
    return;
  }
  try {
    const log = await api(`/api/v1/logs/${encodeURIComponent(state.selectedLog)}?tail=500`);
    if (log.name !== state.selectedLog) return;
    const empty = log.name === "signer.log" ? "暂无签到日志，启动签到任务后会显示执行进度。" : "暂无任务状态变化";
    renderLog($("#log-view"), log.lines, empty, !silent);
    if (!silent) setUpdated();
  } catch (error) {
    if (!silent) toast(errorMessage(error), true);
  }
}

async function refreshActivity() {
  const [records, users, logs] = await Promise.all([
    api("/api/v1/sign-records"),
    api("/api/v1/users"),
    api("/api/v1/logs"),
  ]);
  state.records = records;
  state.users = users;
  state.logs = logs;
  renderRecords();
  renderUsers();
  renderLogOptions();
  if ($("#activity-logs").classList.contains("is-active")) await loadSelectedLog(true);
}

async function refreshPage() {
  if (!state.authenticated) return;
  const refreshButton = $("#refresh-page");
  refreshButton.disabled = true;
  try {
    if (state.page === "overview") await refreshOverview();
    if (state.page === "tasks") await refreshTasks();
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
  state.page = page;
  document.title = `${PAGE_META[page][0]} · tg-signer Console`;
  $$(".page").forEach((node) => node.classList.toggle("is-active", node.id === `page-${page}`));
  $$(".nav-item, .segmented a").forEach((link) => {
    const active = link.hash === (link.classList.contains("nav-item") ? `#/${page}` : hash);
    link.classList.toggle("is-active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  $("#page-title").textContent = PAGE_META[page][0];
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

function updateTaskNameOptions() {
  const kind = $("#task-kind").value;
  const name = $("#task-name");
  // datalist 会按输入框的当前值过滤，切换类型时不能沿用上一类的配置名。
  if (name.dataset.kind !== kind) {
    name.value = "";
    name.dataset.kind = kind;
    $("#task-form-error").textContent = "";
  }
  const entries = state.configs[kind] || [];
  replaceChildren(
    $("#task-name-options"),
    entries.map((entry) => element("option", { value: entry.name })),
  );
  $("#task-name-help").textContent = entries.length
      ? `可选择 ${entries.length} 个已有配置。`
      : "暂无已有配置，也可以手动输入名称。";
}

function updateTaskForm() {
  const oneShot = $("#task-mode").value === "one_shot";
  const kind = $("#task-kind");
  if (oneShot) kind.value = "signer";
  kind.disabled = oneShot;
  $("#task-dialog-count").value = oneShot ? "50" : "20";
  $("#submit-task").textContent = oneShot ? "执行一次" : "启动任务";
  updateTaskNameOptions();
}

function folderOptions(folders) {
  return folders.map((folder) => {
    const dynamic = folder.dynamic_rules.length > 0;
    const detail = dynamic ? "动态规则，暂不支持" : `${folder.chat_count} 个对话`;
    return element("option", { value: folder.id, disabled: dynamic },
      `${folder.name}（ID ${folder.id} · ${detail}）`);
  });
}

let folderRequest = 0;
const recentOption = () => element("option", { value: "" }, "扫描最近对话");

function syncDialogCount() {
  const folder = $("#task-folder");
  const multi = $("#task-multi").checked;
  if (multi) {
    folder.setCustomValidity("");
    $("#task-dialog-count").disabled = Boolean($("#task-common-folder").value.trim());
    return;
  }
  const invalid = folder.value === "unavailable";
  folder.setCustomValidity(invalid ? "请重新选择 Folder，或明确选择扫描最近对话。" : "");
  $("#task-dialog-count").disabled = Boolean(folder.value);
  $("#folder-warning").hidden = !invalid;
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
  button.textContent = refresh ? "刷新中…" : "刷新";
  $("#folder-error").textContent = "";
  if (!account) {
    hint.textContent = "选择账户后读取本地缓存。";
    return;
  }
  if (!refresh) hint.textContent = "正在读取本地缓存…";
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
    if (missing) choices.unshift(element("option", { value: "unavailable", disabled: true }, "请重新选择 Folder"));
    replaceChildren(select, choices);
    select.value = missing ? "unavailable" : previous;
    syncDialogCount();
    if (updatedAt) {
      const time = new Date(updatedAt).toLocaleString("zh-CN", { hour12: false });
      hint.textContent = `上次更新 ${time}${folders.length ? "" : " · 没有普通 Folder"}`;
    } else {
      hint.textContent = "暂无 Folder 缓存。点击刷新从 Telegram 获取，也可直接使用最近对话。";
    }
  } catch (error) {
    if (requestId !== folderRequest) return;
    if (!refresh) hint.textContent = "";
    $("#folder-error").textContent = `${refresh ? "刷新" : "读取缓存"}失败，${errorMessage(error)}`;
  } finally {
    if (requestId === folderRequest) {
      button.disabled = false;
      button.textContent = "刷新";
      select.disabled = select.options.length === 1;
    }
  }
}


const recentChats = createRecentChatsDialog({ $, api, element });

async function refreshAccounts() {
  const { accounts, fixed, in_memory: memory, default_account: defaultName, profiles } = await api("/api/v1/accounts");
  $("#add-account").hidden = fixed;
  $("#login-storage").textContent = memory
    ? "内存模式下会话仅保留至服务退出，重启后需要重新登录。"
    : "会话保存在服务端的 .session 文件中。";
  $("#add-account").onclick = () => openLogin(accounts.includes(defaultName) ? "" : defaultName);
  $("#accounts-note").textContent = fixed ? "服务已绑定固定会话。"
    : memory ? "内存模式 · 服务重启后需要重新登录。可通过「添加账户」登录或导入会话。"
    : accounts.length ? "列表显示本地会话。点击检查登录状态可连接 Telegram 验证授权。"
      : "尚未登录。添加账户后，前往「配置」新建签到。";
  replaceChildren($("#account-list"), accounts.map((account) => {
    const profile = profiles[account];
    const status = element("small", { role: "status" }, profile
      ? [profile.name, profile.username && "@" + profile.username, profile.user_id].filter(Boolean).join(" · ")
      : "尚未检查");
    const action = (label, path, danger = false) => element("button", {
      type: "button", className: "button button-small " + (danger ? "button-danger-text" : "button-secondary"),
      async onClick(event) {
        if (danger && !confirm(`确定退出 ${account} 并撤销此 Telegram 会话吗？`)) return;
        const button = event.currentTarget;
        button.disabled = true;
        try {
          const result = await api("/api/v1/" + path, { method: "POST", body: { account } });
          if (danger) return await refreshAccounts();
          status.textContent = path === "accounts/check"
            ? `已登录 · ${result.name} · ${result.user_id}`
            : `已刷新 ${result.folders.length} 个 Folder`;
        } catch (error) {
          status.textContent = errorMessage(error);
        } finally {
          button.disabled = false;
        }
      },
    }, label);
    const recent = { type: "button", "aria-haspopup": "dialog", onClick: recentChats(account) };
    return element("div", { className: "account-row" },
      element("button", { ...recent, className: "account-identity", "aria-label": `查看 ${account} 的最近对话` },
        element("strong", {}, account + (account === defaultName ? "（默认）" : "")), status),
      action("检查登录状态", "accounts/check"),
      element("button", { ...recent, className: "button button-small button-secondary" }, "最近对话"),
      action("刷新 Folder", "folders/refresh"),
      fixed ? null : element("button", { type: "button", className: "text-button", onClick: () => openLogin(account, true) }, "重新登录"),
      fixed ? null : action("退出登录", "accounts/logout", true));
  }));
}

const loginDialog = $("#login-dialog");
let loginId;

function showLoginStep(step) {
  const [label, type, placeholder, submit] = {
    phone: ["手机号（含国际区号）", "tel", "+86…", "发送验证码"],
    session_string: ["Session String", "password", "粘贴 Kurigram 会话字符串", "验证并导入"],
    code: ["Telegram 验证码", "text", "输入收到的验证码", "验证"],
    password: ["两步验证密码", "password", "输入 Telegram 两步验证密码", "登录"],
  }[step];
  $("#login-error").textContent = "";
  $("#login-method-field").hidden = Boolean(loginId);
  $("#login-account").readOnly = Boolean(loginId) || loginDialog.dataset.replace === "true";
  $("#login-label").textContent = label;
  Object.assign($("#login-value"), { value: "", type, placeholder });
  $("#submit-login").textContent = submit;
  $("#login-value").focus();
}

function openLogin(account, replace = false) {
  $("#login-form").reset();
  loginDialog.dataset.replace = replace;
  $("#login-title").textContent = replace ? "重新登录" : "添加账户";
  $("#login-account").value = account;
  $("#login-note").textContent = replace ? "成功后会替换此名称下的本地会话。" : "自定义本地名称，供启动任务时选择。";
  loginDialog.showModal();
  showLoginStep("phone");
  if (!account) $("#login-account").focus();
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
  if (loginId) api(`/api/v1/accounts/login/${loginId}`, { method: "DELETE" }).catch((error) => toast(error.message, true));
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
    loginDialog.close();
    toast(`${account} 已登录`);
    await refreshAccounts();
  } catch (error) {
    if (loginId && error.code !== "invalid_login") {
      loginId = null;
      showLoginStep($("#login-method").value);
    }
    $("#login-value").value = "";
    $("#login-error").textContent = errorMessage(error);
  } finally {
    $("#submit-login").disabled = false;
    $("#login-method").disabled = $("#login-account").disabled = $("#login-value").disabled = false;
    if (loginDialog.open) $("#login-value").focus();
  }
};

function populateAccounts(select, { accounts, fixed, default_account: defaultAccount, profiles }) {
  const options = accounts.map((name) => {
    const suffix = fixed ? "（固定会话）" : name === defaultAccount ? "（默认）" : "";
    const profile = profiles[name];
    const display = profile ? [profile.name, profile.username && `@${profile.username}`].filter(Boolean).join(" ") : "";
    return element("option", { value: name }, name + (display ? ` · ${display}` : "") + suffix);
  });
  if (!accounts.includes(defaultAccount)) {
    options.unshift(element("option", { value: "", disabled: true },
      accounts.length ? "请选择账户" : "未发现会话"));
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
const configs = createConfigs({ api, toast, pickChat, openTaskDialog, loadConfigNames, loadAllConfigs });

function toggleMulti() {
  const multi = $("#task-multi").checked;
  $("#task-multi-panel").hidden = !multi;
  $("#task-single").hidden = $("#task-single-folder").hidden = multi;
  $("#task-account").required = !multi;
  if (multi && !$("#task-accounts :checked")) {
    for (const input of $$("#task-accounts input")) input.checked = input.value === $("#task-account").value;
  }
  syncDialogCount();
}

async function loadAccounts(discovery, request) {
  const select = $("#task-account");
  select.disabled = true;
  $("#task-multi-toggle").hidden = true;
  $("#task-accounts").replaceChildren();
  toggleMulti();
  replaceChildren(select, [element("option", { value: "" }, "正在读取账户…")]);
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
      $("#account-help").textContent = "请先在「账户」添加 Telegram 账户。";
    } else if (discovery && data.accounts.includes(discovery.account)) {
      select.value = discovery.account;
    } else if (discovery?.account) {
      $("#account-help").textContent = `原账户「${discovery.account}」不可用，请确认当前账户。`;
      if (!data.fixed) {
        select.options.add(new Option("请重新选择账户", ""), 0);
        select.value = "";
      }
    }
    if (!discovery?.account && data.accounts.length === 1) select.value = data.accounts[0];
    await loadFolders(false, select.value === discovery?.account ? discovery.folder : "");
  } catch (error) {
    if (request !== dialogRequest) return;
    replaceChildren(select, [element("option", { value: "" }, "账户加载失败")]);
    $("#account-help").textContent = error.status === 404
      ? "当前服务不支持账户列表，请重启更新后的 API Server。"
      : errorMessage(error);
  }
}

async function openTaskDialog(oneShot = false, name = "", discovery = null) {
  const request = ++dialogRequest;
  $("#task-form").reset();
  $("#task-all-accounts").textContent = "全选";
  $("#task-mode").value = oneShot ? "one_shot" : "persistent";
  $("#task-kind").value = discovery?.kind ?? "signer";
  $("#task-form-error").textContent = "";
  try {
    await Promise.all([loadAccounts(discovery, request), loadAllConfigs()]);
  } catch (error) {
    if (request === dialogRequest) toast(errorMessage(error), true);
  }
  if (request !== dialogRequest) return;
  updateTaskForm();
  $("#task-name").value = name;
  if (discovery?.num_of_dialogs) $("#task-dialog-count").value = discovery.num_of_dialogs;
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
    error.textContent = "请至少选择一个已登录的账户。";
    return;
  }
  const folder = $(multi ? "#task-common-folder" : "#task-folder").value.trim();
  if (!multi && folder && $("#task-folder").disabled) {
    error.textContent = "请等待 Folder 刷新完成。";
    return;
  }
  if (folder) {
    payload.folder = folder;
    delete payload.num_of_dialogs;
  }
  if (!payload.task_name) {
    error.textContent = "请输入配置名称。";
    return;
  }
  if (mode === "persistent") payload.kind = $("#task-kind").value;
  if (multi && !confirm("确认用 " + accounts.length + " 个账户" +
      (mode === "persistent" ? "启动任务" : "立即签到并实际发送消息") + "「" + payload.task_name + "」？")) return;

  const submitButton = $("#submit-task");
  submitButton.disabled = true;
  const request = dialogRequest;
  try {
    const path = mode === "one_shot" ? "/api/v1/actions/run-once" : "/api/v1/tasks";
    const responses = await Promise.allSettled(accounts.map((account) =>
      api(path, { method: "POST", body: { ...payload, account } })));
    if (request !== dialogRequest || !state.authenticated) return;
    const failed = responses.flatMap((item, i) =>
      item.status === "rejected" ? [accounts[i] + " · " + item.reason.message] : []);
    if (failed.length === accounts.length) {
      error.textContent = failed.join("\n");
      return;
    }
    $("#task-dialog").close();
    if (failed.length) {
      dialog("部分账户未启动", ...failed.map((message) => element("div", { className: "result-row" }, message)));
    } else toast((mode === "one_shot" ? "一次性签到已提交" : "持久任务已启动") + " · " + accounts.length + " 个账户");
    await loadTasks();
  } catch (problem) {
    toast(problem.message, true);
  } finally {
    submitButton.disabled = false;
  }
}

function bindEvents() {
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
    $("#task-all-accounts").textContent = checked ? "取消全选" : "全选";
  };
  $("#task-account").addEventListener("change", () => loadFolders());
  $("#task-folder").addEventListener("change", syncDialogCount);
  $("#reload-folders").addEventListener("click", () => loadFolders(true));
  $("#task-dialog").addEventListener("close", () => { folderRequest++; });
  $("#task-form").addEventListener("submit", submitTask);
  $("#close-task-dialog").addEventListener("click", () => $("#task-dialog").close());
  $("#cancel-task-dialog").addEventListener("click", () => $("#task-dialog").close());
  $("#task-mode").addEventListener("change", updateTaskForm);
  $("#task-kind").addEventListener("change", updateTaskNameOptions);
  $("#log-name").addEventListener("change", (event) => {
    state.selectedLog = event.target.value;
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
    toggleToken.textContent = tokenInput.type === "password" ? "显示" : "隐藏";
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

  window.setInterval(async () => {
    if (!state.authenticated || document.hidden) return;
    const shouldPollTasks = ["overview", "tasks"].includes(state.page)
      && state.tasks.some((task) => ACTIVE_STATUSES.has(task.status));
    if (shouldPollTasks) {
      try {
        await loadTasks(false);
        setUpdated();
      } catch {
        // 交互式刷新会显示错误；后台轮询保持静默。
      }
    }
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
