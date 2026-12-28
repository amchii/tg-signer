import { msg, join, setText, errorMessage, serverMessage } from "./i18n.js";
import { $, $$, element as el, dialog, formatTime } from "./ui.js";

export const active = new Set(["starting", "running", "stopping"]);
const kinds = { signer: msg("signer"), monitor: msg("monitor"), automation: msg("automation") };
const labels = { stop: msg("stop"), pause: msg("pause"), resume: msg("resume"), restart: msg("restart"), "retry-failed": msg("retryFailed") };
const allowed = {
  stop: (t) => ["running", "starting", "paused"].includes(t.status),
  pause: (t) => t.mode === "persistent" && ["starting", "running"].includes(t.status),
  resume: (t) => t.status === "paused",
  restart: (t) => t.mode === "persistent" && t.status !== "stopping",
  "retry-failed": (t) => t.can_retry,
};

export function createTaskTable({ api, toast, state, loadTasks, taskIdentity, statusBadge, openTaskLog, openTaskDialog }) {
  const body = $("#task-table-body");
  const search = $("#task-search");
  const kind = $("#task-type-filter");
  const account = $("#task-account-filter");
  const all = $("#task-select-all");
  const selected = new Set();
  let visible = [], pending = false;

  function matches(task) {
    if (kind.value && task.kind !== kind.value) return false;
    if (account.value && task.account !== account.value) return false;
    if (!(task.task_name + " " + task.id).toLowerCase().includes(search.value.trim().toLowerCase())) return false;
    switch (state.taskFilter) {
      case "active": return active.has(task.status);
      case "paused": return task.status === "paused";
      case "failed": return task.status === "failed";
      case "finished": return !active.has(task.status) && task.status !== "paused";
      default: return true;
    }
  }

  function chosen() {
    return visible.filter((task) => selected.has(task.id));
  }

  function selection() {
    const tasks = chosen();
    all.checked = tasks.length > 0 && tasks.length === visible.length;
    all.indeterminate = Boolean(tasks.length && !all.checked);
    $("#task-batch").hidden = !tasks.length;
    setText($("#task-selected"), msg("selectedCount", tasks.length));
    for (const button of $$("[data-control]")) {
      button.disabled = pending || !tasks.every(allowed[button.dataset.control]);
    }
  }

  async function perform(action, tasks) {
    if (pending || !tasks.length) return;
    const title = tasks.length === 1 ? tasks[0].account + " / " + tasks[0].task_name : msg("tasksCount", tasks.length);
    let note = "";
    if (action === "retry-failed") note = msg("retryWarning");
    if (action === "pause") note = msg("pauseWarning");
    if (["restart", "resume"].includes(action) && tasks.some((t) => t.kind === "automation")) {
      note = msg("restartWarning");
    }
    if (action === "restart") {
      const unique = new Set(tasks.map((t) => JSON.stringify([t.account, t.kind, t.task_name])));
      if (unique.size !== tasks.length) return toast(msg("duplicateTask"), true);
    }
    if (!confirm(msg("confirmControl", labels[action], title, note))) return;
    pending = true;
    $("#page-tasks .table-panel").inert = true;
    const failed = [];
    try {
      const results = await Promise.allSettled(tasks.map((task) =>
        api("/api/v1/tasks/" + task.id + "/" + action, { method: "POST" })));
      results.forEach((result, i) => {
        const task = tasks[i];
        if (result.status === "rejected") failed.push(join([task.account, " / ", task.task_name, " · ", errorMessage(result.reason)]));
        else selected.delete(task.id);
      });
      await loadTasks();
      if (failed.length) dialog(msg("failedActions"), ...failed.map((text) => el("div", { className: "result-row" }, text)));
      else if (action === "retry-failed") openTaskLog(results[0].value);
      else toast(msg("actionSubmitted", labels[action], tasks.length));
    } catch (error) {
      toast(errorMessage(error), true);
    } finally {
      pending = false;
      $("#page-tasks .table-panel").inert = false;
      selection();
    }
  }

  function renderRow(task) {
    const name = el("td", {}, taskIdentity(task));
    if (task.result?.failed_chats?.length) {
      name.append(el("span", { className: "failed-chats" }, msg("failedChats", join(task.result.failed_chats, msg("listSeparator")))));
    }
    if (task.error) {
      const error = serverMessage(task.error);
      name.append(el("span", { className: "error-detail", title: error }, error));
    }
    const actions = el("div", { className: "control-row" });
    const button = (text, callback, danger = false) => el("button", {
      type: "button", className: "table-action" + (danger ? "" : " restart-task"),
      onClick: (event) => { event.stopPropagation(); callback(); },
    }, text);
    for (const action of ["pause", "resume", "stop", "retry-failed"]) {
      if (allowed[action](task)) actions.append(button(labels[action], () => perform(action, [task]), action === "stop"));
    }
    if (task.mode === "persistent" && !active.has(task.status) && task.status !== "paused") {
      actions.append(button(msg("restart"), () => openTaskDialog(false, task.task_name, task)));
    }
    const check = el("input", { type: "checkbox", "aria-label": msg("selectTask", task.account, task.task_name) });
    check.checked = selected.has(task.id);
    check.onchange = () => {
      if (check.checked) selected.add(task.id);
      else selected.delete(task.id);
      selection();
    };
    const paused = task.status === "paused";
    const timing = el("td", { className: "task-times" }, formatTime(task.started_at));
    if (task.next_run_at) timing.append(el("span", {}, msg("nextTask", formatTime(task.next_run_at))));
    if (paused) timing.append(el("span", {}, msg("waitingResume")));
    return el("tr", { onClick: () => openTaskLog(task) },
      el("td", { onClick: (event) => event.stopPropagation() }, check), name,
      el("td", {}, kinds[task.kind], " · ", task.mode === "one_shot" ? msg("oneShot") : msg("persistent")),
      el("td", {}, task.account), el("td", {}, statusBadge(task)), timing, el("td", {}, actions));
  }

  function render() {
    const names = [...new Set(state.tasks.map((task) => task.account))].sort();
    if (account.dataset.names !== JSON.stringify(names)) {
      const prev = account.value;
      account.replaceChildren(el("option", { value: "" }, msg("allAccounts")), ...names.map((name) => el("option", { value: name }, name)));
      if (names.includes(prev)) account.value = prev;
      account.dataset.names = JSON.stringify(names);
    }
    visible = state.tasks.filter(matches);
    const ids = new Set(visible.map((t) => t.id));
    for (const id of selected) if (!ids.has(id)) selected.delete(id);
    body.replaceChildren(...visible.map(renderRow));
    $("#tasks-empty").hidden = Boolean(visible.length);
    $("#page-tasks .table-wrap").hidden = !visible.length;
    selection();
  }

  all.onchange = () => {
    for (const task of visible) {
      if (all.checked) selected.add(task.id);
      else selected.delete(task.id);
    }
    render();
  };
  search.oninput = kind.onchange = account.onchange = render;
  $("#task-reset").onclick = () => {
    search.value = kind.value = account.value = "";
    if (state.taskFilter !== "all") location.hash = "#/tasks";
    else render();
  };
  $("#task-unselect").onclick = () => { selected.clear(); render(); };
  for (const button of $$("[data-control]")) {
    button.onclick = () => perform(button.dataset.control, chosen());
  }
  $("#clear-task-history").onclick = async () => {
    if (!confirm(msg("confirmClearHistory"))) return;
    try {
      const data = await api("/api/v1/task-history", { method: "DELETE" });
      await loadTasks();
      toast(msg("historyCleared", data.removed));
    } catch (error) {
      toast(errorMessage(error), true);
    }
  };
  return render;
}
