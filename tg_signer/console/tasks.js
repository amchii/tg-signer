import { $, $$, element as el, dialog, formatTime } from "./ui.js";

export const active = new Set(["starting", "running", "stopping"]);
const kinds = { signer: "签到", monitor: "监控", automation: "自动化" };
const labels = { stop: "停止", pause: "暂停", resume: "恢复", restart: "重新启动", "retry-failed": "重试失败对话" };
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
    $("#task-selected").textContent = "已选 " + tasks.length + " 项";
    for (const button of $$("[data-control]")) {
      button.disabled = pending || !tasks.every(allowed[button.dataset.control]);
    }
  }

  async function perform(action, tasks) {
    if (pending || !tasks.length) return;
    const title = tasks.length === 1 ? tasks[0].account + " / " + tasks[0].task_name : tasks.length + " 个任务";
    let note = "";
    if (action === "retry-failed") note = "只重试上轮失败对话的全部动作，会实际发送消息。";
    if (action === "pause") note = "将释放连接，服务重启后保持暂停。";
    if (["restart", "resume"].includes(action) && tasks.some((t) => t.kind === "automation")) {
      note = "自动化启动触发器将再次执行。";
    }
    if (action === "restart") {
      const unique = new Set(tasks.map((t) => JSON.stringify([t.account, t.kind, t.task_name])));
      if (unique.size !== tasks.length) return toast("同账户、同类型、同配置只选一次运行记录即可", true);
    }
    if (!confirm("确定" + labels[action] + "「" + title + "」？" + note)) return;
    pending = true;
    $("#page-tasks .table-panel").inert = true;
    const failed = [];
    try {
      const results = await Promise.allSettled(tasks.map((task) =>
        api("/api/v1/tasks/" + task.id + "/" + action, { method: "POST" })));
      results.forEach((result, i) => {
        const task = tasks[i];
        if (result.status === "rejected") failed.push(task.account + " / " + task.task_name + " · " + result.reason.message);
        else selected.delete(task.id);
      });
      await loadTasks();
      if (failed.length) dialog("部分操作未完成", ...failed.map((text) => el("div", { className: "result-row" }, text)));
      else if (action === "retry-failed") openTaskLog(results[0].value);
      else toast(labels[action] + "操作已提交 · " + tasks.length + " 项");
    } catch (error) {
      toast(error.message, true);
    } finally {
      pending = false;
      $("#page-tasks .table-panel").inert = false;
      selection();
    }
  }

  function renderRow(task) {
    const name = el("td", {}, taskIdentity(task));
    if (task.result?.failed_chats?.length) {
      name.append(el("span", { className: "failed-chats" }, "失败对话 " + task.result.failed_chats.join("、")));
    }
    if (task.error) name.append(el("span", { className: "error-detail", title: task.error }, task.error));
    const actions = el("div", { className: "control-row" });
    const button = (text, callback, danger = false) => el("button", {
      type: "button", className: "table-action" + (danger ? "" : " restart-task"),
      onClick: (event) => { event.stopPropagation(); callback(); },
    }, text);
    for (const action of ["pause", "resume", "stop", "retry-failed"]) {
      if (allowed[action](task)) actions.append(button(labels[action], () => perform(action, [task]), action === "stop"));
    }
    if (task.mode === "persistent" && !active.has(task.status) && task.status !== "paused") {
      actions.append(button("重新启动", () => openTaskDialog(false, task.task_name, task)));
    }
    const check = el("input", { type: "checkbox", "aria-label": "选择 " + task.account + " / " + task.task_name });
    check.checked = selected.has(task.id);
    check.onchange = () => {
      if (check.checked) selected.add(task.id);
      else selected.delete(task.id);
      selection();
    };
    const paused = task.status === "paused";
    const timing = el("td", { className: "task-times" }, formatTime(task.started_at));
    if (task.next_run_at) timing.append(el("span", {}, "下次 " + formatTime(task.next_run_at)));
    if (paused) timing.append(el("span", {}, "等待恢复"));
    return el("tr", { onClick: () => openTaskLog(task) },
      el("td", { onClick: (event) => event.stopPropagation() }, check), name,
      el("td", {}, kinds[task.kind] + " · " + (task.mode === "one_shot" ? "一次性" : "持久")),
      el("td", {}, task.account), el("td", {}, statusBadge(task)), timing, el("td", {}, actions));
  }

  function render() {
    const names = [...new Set(state.tasks.map((task) => task.account))].sort();
    if (account.dataset.names !== JSON.stringify(names)) {
      const prev = account.value;
      account.replaceChildren(el("option", { value: "" }, "全部账户"), ...names.map((name) => el("option", { value: name }, name)));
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
    if (!confirm("永久清空所有已结束任务的运行历史和单次日志？正在运行或暂停的任务及签到记录将保留。")) return;
    try {
      const data = await api("/api/v1/task-history", { method: "DELETE" });
      await loadTasks();
      toast("已清除 " + data.removed + " 条运行历史");
    } catch (error) {
      toast(error.message, true);
    }
  };
  return render;
}
