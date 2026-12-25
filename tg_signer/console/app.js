import { newChat, renderSignerForm } from "./signer-form.js";
import { createChatPicker, createRecentChatsDialog } from "./chat-picker.js";

const ACTIVE_STATUSES = new Set(["starting", "running", "stopping"]);
const STATUS_LABELS = {
  starting: "启动中",
  running: "运行中",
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
  activity: ["运行信息", "RUNTIME"],
};
const CONFIG_TEMPLATES = {
  signer: {
    _version: 3,
    chats: [],
    sign_at: "0 6 * * *",
    random_seconds: 0,
    sign_interval: 1,
  },
  monitor: { match_cfgs: [] },
};

const state = {
  token: "",
  authenticated: false,
  page: "overview",
  taskFilter: "all",
  tasks: [],
  configs: { signer: [], monitor: [] },
  configKind: "signer",
  selectedConfig: null,
  discovery: null,
  signerMode: "form",
  originalConfigText: "",
  records: [],
  users: [],
  logs: [],
  selectedLog: "signer.log",
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "className") {
      node.className = value;
    } else if (name === "dataset") {
      Object.assign(node.dataset, value);
    } else if (name === "disabled") {
      node.disabled = value;
    } else if (name.startsWith("on") && typeof value === "function") {
      node.addEventListener(name.slice(2).toLowerCase(), value);
    } else if (value !== undefined && value !== null) {
      node.setAttribute(name, String(value));
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function replaceChildren(target, children) {
  target.replaceChildren(...children);
}

function errorMessage(error) {
  return error instanceof Error ? error.message : String(error);
}

function formatTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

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
  $("#toast-region").append(node);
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
  if (body !== undefined && !(body instanceof FormData) && typeof body !== "string") {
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

function filteredTasks() {
  if (state.taskFilter === "active") {
    return state.tasks.filter((task) => ACTIVE_STATUSES.has(task.status));
  }
  if (state.taskFilter === "failed") {
    return state.tasks.filter((task) => task.status === "failed");
  }
  if (state.taskFilter === "finished") {
    return state.tasks.filter((task) => !ACTIVE_STATUSES.has(task.status));
  }
  return state.tasks;
}

function renderTaskTable() {
  const tasks = filteredTasks();
  const rows = tasks.map((task) => {
    const nameCell = element("td", {}, taskIdentity(task));
    if (task.result?.failed_chats?.length) {
      nameCell.append(element("span", { className: "failed-chats" },
        `失败聊天 ${task.result.failed_chats.join("、")}`));
    }
    if (task.error) {
      nameCell.append(element("span", { className: "error-detail", title: task.error }, task.error));
    }
    const actionCell = element("td");
    if (ACTIVE_STATUSES.has(task.status)) {
      actionCell.append(
        element(
          "button",
          {
            className: "table-action",
            type: "button",
            onClick: (event) => {
              event.stopPropagation();
              stopTask(task);
            },
          },
          task.status === "stopping" ? "停止中" : "停止",
        ),
      );
    } else if (task.mode === "persistent") {
      actionCell.append(element("button", {
        className: "table-action restart-task",
        type: "button",
        onClick: (event) => {
          event.stopPropagation();
          openTaskDialog(false, task.task_name, task);
        },
      }, "重新启动"));
    }
    return element(
      "tr",
      { onClick: () => openTaskLog(task) },
      nameCell,
      element("td", {}, `${task.kind} / ${task.mode === "one_shot" ? "一次性" : "持久"}`),
      element("td", {}, task.account),
      element("td", {}, statusBadge(task)),
      element("td", {}, formatTime(task.started_at)),
      actionCell,
    );
  });
  replaceChildren($("#task-table-body"), rows);
  $("#tasks-empty").hidden = tasks.length !== 0;
  $(".table-wrap", $("#page-tasks")).hidden = tasks.length === 0;
}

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

async function refreshOverview() {
  await checkHealth();
  const [, signerConfigs, monitorConfigs, users, accounts] = await Promise.all([
    loadTasks(false),
    loadConfigNames("signer"),
    loadConfigNames("monitor"),
    api("/api/v1/users"),
    api("/api/v1/accounts"),
  ]);
  $("#first-account").hidden = accounts.accounts.length > 0;
  state.users = users;
  $("#metric-configs").textContent = String(signerConfigs.length + monitorConfigs.length);
  $("#metric-users").textContent = String(users.length);
  renderRecentTasks();
}

async function refreshTasks() {
  await Promise.all([loadTasks(), loadConfigNames("signer"), loadConfigNames("monitor")]);
  updateTaskNameOptions();
}

function renderConfigList() {
  const entries = state.configs[state.configKind];
  const buttons = entries.map((entry) =>
    element(
      "button",
      {
        className: `config-item${state.selectedConfig === entry.name ? " is-active" : ""}`,
        type: "button",
        onClick: () => refreshConfigs(entry.name),
      },
      element("span", {}, entry.name),
      element("span", {}, state.configKind.toUpperCase()),
    ),
  );
  if (!buttons.length) {
    buttons.push(element("p", { className: "toolbar-note" }, "暂无配置，点击“新建”开始。"));
  }
  replaceChildren($("#config-list"), buttons);
}

function updateEditorGutter() {
  const lines = Math.max(1, $("#config-editor").value.split("\n").length);
  $("#editor-gutter").textContent = Array.from({ length: lines }, (_, index) => index + 1).join("\n");
}

function updateDirtyState() {
  const dirty = hasUnsavedConfigChanges();
  $("#dirty-indicator").hidden = !dirty;
  updateEditorGutter();
}

function hasUnsavedConfigChanges() {
  return $("#config-editor").value !== state.originalConfigText || (!state.selectedConfig && Boolean($("#config-name").value));
}

function confirmDiscardConfigChanges() {
  return !hasUnsavedConfigChanges()
    || window.confirm("当前配置有未保存修改，确定放弃这些修改吗？");
}

function markConfigChangesDiscarded() {
  if (!state.selectedConfig) $("#config-name").value = "";
  state.originalConfigText = $("#config-editor").value;
  updateDirtyState();
}

let configRequest = 0;
// 切换页面、切换草稿或打开另一个弹窗时，之前的预填请求失效。
let dialogRequest = 0;

async function refreshConfigs(name = null) {
  if (name && !confirmDiscardConfigChanges()) return;
  dialogRequest++;
  const request = ++configRequest;
  const kind = state.configKind;
  const layout = $(".config-layout");
  const errorPanel = $("#config-load-error");
  layout.inert = true;
  $("#config-name").disabled = true;
  errorPanel.hidden = true;
  $(".editor-panel").hidden = true;
  try {
    if (!name) {
      $("#config-list").replaceChildren();
      const entries = await loadConfigNames(kind);
      if (request !== configRequest) return;
      if (!entries.length) return newConfig(false);
      renderConfigList();
      name = entries.find((entry) => entry.name === state.selectedConfig)?.name ?? entries[0].name;
    }
    const entry = await api(`/api/v1/configs/${kind}/${encodeURIComponent(name)}`);
    if (request !== configRequest) return;
    state.discovery = null;
    state.selectedConfig = name;
    $("#config-name").value = name;
    $("#config-name").readOnly = true;
    const text = `${JSON.stringify(entry.payload, null, 2)}\n`;
    $("#config-editor").value = text;
    state.originalConfigText = text;
    $("#delete-config").disabled = false;
    $("#config-status").textContent = entry.updated_from_old ? "已迁移为当前配置格式" : "配置已加载";
    showEditor();
    renderConfigList();
  } catch (error) {
    if (request !== configRequest) return;
    state.selectedConfig = null;
    state.discovery = null;
    state.originalConfigText = "";
    $("#config-name").value = "";
    $("#config-editor").value = "";
    $("#signer-form").replaceChildren();
    if (name) renderConfigList();
    $("strong", errorPanel).textContent = name ? `无法加载配置「${name}」` : "无法加载配置列表";
    $("span", errorPanel).textContent = errorMessage(error);
    errorPanel.hidden = false;
  } finally {
    if (request === configRequest) {
      layout.inert = false;
      $("#config-name").disabled = false;
    }
  }
}

function newConfig(confirmDiscard = true) {
  if (confirmDiscard && !confirmDiscardConfigChanges()) return false;
  dialogRequest++;
  state.discovery = null;
  state.selectedConfig = null;
  $("#config-name").value = "";
  $("#config-name").readOnly = false;
  const text = `${JSON.stringify(CONFIG_TEMPLATES[state.configKind], null, 2)}\n`;
  $("#config-editor").value = text;
  state.originalConfigText = text;
  $("#delete-config").disabled = true;
  $("#config-status").textContent = "新配置尚未保存";
  showEditor();
  renderConfigList();
  $("#config-name").focus();
  return true;
}

function parseConfigEditor() {
  try {
    const payload = JSON.parse($("#config-editor").value);
    if (!payload || Array.isArray(payload) || typeof payload !== "object") {
      throw new Error("配置顶层必须是 JSON 对象");
    }
    return payload;
  } catch (error) {
    throw new Error(`JSON 解析失败：${errorMessage(error)}`);
  }
}

function writeDraft(config) {
  $("#config-editor").value = JSON.stringify(config, null, 2) + "\n";
  updateDirtyState();
}

function showEditor(mode = state.signerMode) {
  const signer = state.configKind === "signer";
  const visual = signer && mode === "form";
  if (visual) {
    const config = parseConfigEditor();
    if (!Array.isArray(config.chats) || config.chats.some((chat) => !Array.isArray(chat?.actions))) {
      throw new Error("请检查 JSON 中的 chats 和 actions 列表");
    }
    renderSignerForm($("#signer-form"), config, { element, changed: writeDraft, pick: addChat });
  }
  if (signer) state.signerMode = mode;
  $("#config-load-error").hidden = true;
  $(".editor-panel").hidden = false;
  $("#editor-mode").hidden = $("#run-config").hidden = $("#start-config").hidden = !signer;
  $("#form-mode").classList.toggle("is-active", visual);
  $("#json-mode").classList.toggle("is-active", !visual);
  $("#signer-form").hidden = !visual;
  $(".editor-wrap").hidden = visual;
  updateDirtyState();
}

async function validateCurrentConfig() {
  const name = $("#config-name").value.trim();
  if (!name) throw new Error("请输入配置名称");
  const payload = parseConfigEditor();
  if (!$("#signer-form").hidden) {
    if (!payload.chats.length) throw new Error("请至少添加一个签到对话");
    if (payload.chats.some((chat) => !chat.actions.length)) throw new Error("请为每个对话添加签到动作");
    const invalid = $("#signer-form :invalid");
    if (invalid) {
      invalid.reportValidity();
      throw new Error("请检查" + invalid.getAttribute("aria-label"));
    }
  }
  await api(`/api/v1/configs/${state.configKind}/${encodeURIComponent(name)}/validate`, {
    method: "POST",
    body: payload,
  });
  $("#config-status").textContent = "配置校验通过";
  return { name, payload };
}

async function saveCurrentConfig() {
  try {
    const { name, payload } = await validateCurrentConfig();
    if (!state.selectedConfig && state.configs[state.configKind].some((entry) => entry.name === name)
      && !confirm(`已存在配置 ${name}，确定覆盖吗？`)) return;
    const entry = await api(`/api/v1/configs/${state.configKind}/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: payload,
    });
    state.selectedConfig = name;
    const text = `${JSON.stringify(entry.payload, null, 2)}\n`;
    $("#config-editor").value = text;
    state.originalConfigText = text;
    $("#config-name").readOnly = true;
    $("#delete-config").disabled = false;
    $("#config-status").textContent = "配置已保存";
    showEditor();
    await loadConfigNames(state.configKind);
    renderConfigList();
    toast(`配置 ${name} 已保存`);
    return name;
  } catch (error) {
    $("#config-status").textContent = errorMessage(error);
    toast(errorMessage(error), true);
  }
}

async function deleteCurrentConfig() {
  const name = state.selectedConfig;
  if (!name || !window.confirm(`确定删除 ${state.configKind}/${name}？此操作不可撤销。`)) return;
  try {
    await api(`/api/v1/configs/${state.configKind}/${encodeURIComponent(name)}`, { method: "DELETE" });
    toast(`配置 ${name} 已删除`);
    state.selectedConfig = null;
    await refreshConfigs();
  } catch (error) {
    toast(errorMessage(error), true);
  }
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
    if (state.page === "configs") await refreshConfigs();
    if (state.page === "activity") await refreshActivity();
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
    if (loginPending || (state.page === "configs" && !confirmDiscardConfigChanges())) {
      history.go(historyIndex - index);
      return;
    }
    if (state.page === "configs") markConfigChangesDiscarded();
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
    if (kind !== state.configKind) state.selectedConfig = null;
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
  $("#task-name-help").textContent = kind === "automation"
    ? "Automation 配置名需手动输入。"
    : entries.length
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

async function addChat(index) {
  const request = ++dialogRequest;
  try {
    const accounts = await api("/api/v1/accounts");
    if (request !== dialogRequest) return;
    const config = parseConfigEditor();
    await pickChat(accounts, state.discovery?.account, (target, discovery) => {
      state.discovery = discovery;
      if (index === undefined) config.chats.push(newChat(target));
      else Object.assign(config.chats[index], target);
      writeDraft(config);
      showEditor();
      const cards = $$(".signer-chat");
      cards[index ?? cards.length - 1].scrollIntoView({ block: "nearest" });
    });
  } catch (error) {
    if (request === dialogRequest) toast(error.message, true);
  }
}

async function loadAccounts(discovery, request) {
  const select = $("#task-account");
  select.disabled = true;
  replaceChildren(select, [element("option", { value: "" }, "正在读取账户…")]);
  $("#account-help").textContent = "";
  loadFolders();
  try {
    const data = await api("/api/v1/accounts");
    if (request !== dialogRequest) return;
    populateAccounts(select, data);
    if (!data.accounts.length) {
      $("#account-help").textContent = "请先在「账户」添加 Telegram 账户。";
    } else if (discovery && data.accounts.includes(discovery.account)) {
      select.value = discovery.account;
    } else if (discovery) {
      $("#account-help").textContent = `原账户「${discovery.account}」不可用，请确认当前账户。`;
      if (!data.fixed) {
        select.options.add(new Option("请重新选择账户", ""), 0);
        select.value = "";
      }
    }
    await loadFolders(false, select.value === discovery?.account ? discovery.folder : "");
  } catch (error) {
    if (request !== dialogRequest) return;
    replaceChildren(select, [element("option", { value: "" }, "账户加载失败")]);
    $("#account-help").textContent = error.status === 404
      ? "当前服务不支持账户列表，请重启更新后的 API Server。"
      : errorMessage(error);
  }
}

async function launchConfig(oneShot) {
  let name = state.selectedConfig;
  if (!name || hasUnsavedConfigChanges()) {
    if (!confirm("启动前需要保存当前配置，保存并继续吗？")) return;
    name = await saveCurrentConfig();
  }
  if (name) await openTaskDialog(oneShot, name, state.discovery);
}

async function openTaskDialog(oneShot = false, name = "", discovery = null) {
  const request = ++dialogRequest;
  $("#task-form").reset();
  $("#task-mode").value = oneShot ? "one_shot" : "persistent";
  $("#task-kind").value = discovery?.kind ?? "signer";
  $("#task-form-error").textContent = "";
  try {
    await Promise.all([loadAccounts(discovery, request), loadConfigNames("signer"), loadConfigNames("monitor")]);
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
  const account = $("#task-account").value.trim();
  if (!account) {
    $("#task-form-error").textContent = "请选择已登录的账户。";
    return;
  }
  payload.account = account;
  const folder = $("#task-folder").value.trim();
  if (folder && $("#task-folder").disabled) {
    $("#task-form-error").textContent = "请等待 Folder 刷新完成。";
    return;
  }
  if (folder) {
    payload.folder = folder;
    delete payload.num_of_dialogs;
  }
  if (!payload.task_name) {
    $("#task-form-error").textContent = "请输入配置名称。";
    return;
  }
  if (mode === "persistent") payload.kind = $("#task-kind").value;

  const submitButton = $("#submit-task");
  submitButton.disabled = true;
  try {
    const path = mode === "one_shot" ? "/api/v1/actions/run-once" : "/api/v1/tasks";
    await api(path, { method: "POST", body: payload });
    $("#task-dialog").close();
    toast(mode === "one_shot" ? "一次性签到已提交" : "持久任务已启动");
    await loadTasks();
  } catch (error) {
    $("#task-form-error").textContent = errorMessage(error);
  } finally {
    submitButton.disabled = false;
  }
}

async function stopTask(task) {
  if (!window.confirm(`确定停止任务 ${task.task_name}？`)) return;
  try {
    await api(`/api/v1/tasks/${encodeURIComponent(task.id)}/stop`, { method: "POST" });
    toast(`任务 ${task.task_name} 已停止`);
    await loadTasks();
  } catch (error) {
    toast(errorMessage(error), true);
  }
}

function bindEvents() {
  $(".dialog-close", taskLogDialog).onclick = () => taskLogDialog.close();
  taskLogDialog.onclose = () => { logTask = null; };
  $("#task-log-refresh").onclick = () => loadTaskLog();
  window.addEventListener("hashchange", () => followAddress());
  $("#refresh-page").addEventListener("click", () => {
    if (state.page === "configs" && !confirmDiscardConfigChanges()) return;
    refreshPage();
  });
  $("#quick-start").addEventListener("click", () => openTaskDialog(false));
  $("#quick-run-once").addEventListener("click", () => openTaskDialog(true));
  $("#quick-sign-log").addEventListener("click", () => {
    state.selectedLog = "signer.log";
  });
  $("#task-account").addEventListener("change", () => loadFolders());
  $("#task-folder").addEventListener("change", syncDialogCount);
  $("#reload-folders").addEventListener("click", () => loadFolders(true));
  $("#task-dialog").addEventListener("close", () => { folderRequest++; });
  $("#task-form").addEventListener("submit", submitTask);
  $("#close-task-dialog").addEventListener("click", () => $("#task-dialog").close());
  $("#cancel-task-dialog").addEventListener("click", () => $("#task-dialog").close());
  $("#task-mode").addEventListener("change", updateTaskForm);
  $("#task-kind").addEventListener("change", updateTaskNameOptions);
  $("#config-name").addEventListener("input", updateDirtyState);
  $("#form-mode").onclick = () => {
    try { showEditor("form"); } catch (error) { toast(error.message, true); }
  };
  $("#json-mode").onclick = () => showEditor("json");
  $("#run-config").onclick = () => launchConfig(true);
  $("#start-config").onclick = () => launchConfig(false);
  $("#new-config").addEventListener("click", () => newConfig());
  $("#config-editor").addEventListener("input", updateDirtyState);
  $("#config-editor").addEventListener("scroll", (event) => {
    $("#editor-gutter").scrollTop = event.target.scrollTop;
  });
  $("#validate-config").addEventListener("click", async () => {
    try {
      await validateCurrentConfig();
      toast("配置校验通过");
    } catch (error) {
      $("#config-status").textContent = errorMessage(error);
      toast(errorMessage(error), true);
    }
  });
  $("#save-config").addEventListener("click", saveCurrentConfig);
  $("#delete-config").addEventListener("click", deleteCurrentConfig);
  $("#log-name").addEventListener("change", (event) => {
    state.selectedLog = event.target.value;
    loadSelectedLog();
  });
  $("#change-token").addEventListener("click", () => {
    if (state.page === "configs" && !confirmDiscardConfigChanges()) return;
    if (state.page === "configs") markConfigChangesDiscarded();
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
    if (!hasUnsavedConfigChanges()) return;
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
