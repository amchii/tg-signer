import { msg, join, localized, setText, errorMessage } from "./i18n.js";
import { $, element as el, field, dialog, download } from "./ui.js";

function option(value, label) {
  return el("option", { value }, label ?? value);
}

const note = (text) => el("small", { className: "hint" }, text);
const dateKey = (date) => date.toISOString().slice(0, 10);
const atMidnight = (date) => new Date(date + "T00:00:00Z");
const pageSize = 20;

function mergedRecords(records, stats) {
  const rows = new Map();
  const key = (task, user, date) => JSON.stringify([task, user, date]);
  for (const { task, user_id, records: dates, source } of records) {
    for (const [date, timestamp] of dates) {
      rows.set(key(task, user_id, date), { task, user_id, date, timestamp, source });
    }
  }
  for (const item of stats.days) {
    const id = key(item.task, item.user_id, item.date);
    rows.set(id, { ...rows.get(id), ...item });
  }
  return [...rows.values()].sort((a, b) =>
    b.date.localeCompare(a.date) || (b.timestamp || "").localeCompare(a.timestamp || ""));
}

function csvCell(value) {
  const text = String(value ?? "");
  const prefix = /^\s*[=+@-]/.test(text) ? "'" : "";
  return '"' + prefix + text.replaceAll('"', '""') + '"';
}

export function createRecords({ api, refresh }) {
  const task = $("#record-task");
  const user = $("#record-user");
  const start = $("#record-from");
  const end = $("#record-until");
  const pages = $("#record-page");
  const actionStatus = $("#maintenance-status");
  let rows = [], filtered = [], page = 0, month, today, focusedDay = "";

  function renderCalendar(range) {
    const date = atMidnight(month + "-01");
    $("#current-month").textContent = month;
    const items = ["weekMon", "weekTue", "weekWed", "weekThu", "weekFri", "weekSat", "weekSun"]
      .map((key) => el("span", {}, msg(key)));
    const offset = (date.getUTCDay() + 6) % 7;
    for (let i = 0; i < offset; i++) items.push(el("span"));
    const days = new Map();
    for (const item of range) {
      const status = days.get(item.date) || { signed: false, failed: 0 };
      status.signed ||= Boolean(item.timestamp);
      if (item.attempted) status.failed += item.attempted - item.succeeded;
      days.set(item.date, status);
    }
    while (dateKey(date).startsWith(month)) {
      const day = dateKey(date);
      const status = days.get(day);
      const label = join([day, status?.signed ? msg("daySigned") : "",
        status?.failed ? msg("dayFailed", status.failed) : ""]);
      items.push(el("button", {
        className: [status?.failed ? "has-failure" : status?.signed ? "has-record" : "", day === today ? "is-today" : ""].join(" "),
        type: "button", title: label, "aria-label": label, "aria-pressed": focusedDay === day, disabled: !status,
        onClick: () => {
          focusedDay = focusedDay === day ? "" : day;
          page = 0;
          filter(false);
        },
      }, date.getUTCDate()));
      date.setUTCDate(date.getUTCDate() + 1);
    }
    $("#record-calendar").replaceChildren(...items);
  }

  function renderMetrics() {
    const dates = new Set(filtered.filter((record) => record.timestamp).map((record) => record.date));
    let attempted = 0, succeeded = 0;
    for (const row of filtered) {
      attempted += row.attempted || 0;
      succeeded += row.succeeded || 0;
    }
    const lastDay = focusedDay || (end.value && end.value < today ? end.value : today);
    const cursor = atMidnight(lastDay);
    let streak = 0;
    if (!focusedDay && lastDay === today && !dates.has(today)) cursor.setUTCDate(cursor.getUTCDate() - 1);
    while (dates.has(dateKey(cursor))) {
      streak++;
      cursor.setUTCDate(cursor.getUTCDate() - 1);
    }
    function metric(label, value) {
      return el("div", {}, note(label), el("strong", {}, value));
    }
    $("#record-metrics").replaceChildren(
      metric(msg("daysChecked"), dates.size),
      metric(msg("streak"), streak),
      metric(msg("successRate"), attempted ? (100 * succeeded / attempted).toFixed(1) + "%" : "—"),
      metric(msg("attempts"), attempted ? succeeded + " / " + attempted : "—"));
  }

  function renderPage() {
    const total = Math.ceil(filtered.length / pageSize);
    page = Math.min(page, Math.max(total - 1, 0));
    setText(pages, total ? msg("pageNumber", page + 1, total) : "");
    $("#record-prev").disabled = page === 0;
    $("#record-next").disabled = page + 1 >= total;
    setText($("#record-count"), join([focusedDay, msg("recordCount", filtered.length)].filter(Boolean), " · "));
    $("#record-export").disabled = !filtered.length;
    const items = filtered.slice(page * pageSize, (page + 1) * pageSize).map((item) => {
      const time = item.timestamp?.slice(11, 19) || "";
      return el("div", { className: "record-row" },
        el("strong", { title: item.task }, item.task),
        el("span", {}, item.user_id || msg("unassigned")),
        el("span", { title: item.timestamp }, item.date + " " + time),
        el("span", { className: item.attempted > item.succeeded ? "failed-count" : "" },
          item.attempted ? msg("succeeded", item.succeeded, item.attempted) : "—"),
        el("span", { className: "source-tag" }, item.source || msg("statsOnly")));
    });
    if (!items.length) items.push(el("p", { className: "hint" }, msg("noRecordsMatch")));
    $("#record-list").replaceChildren(...items);
  }

  function filter(reset = true) {
    if (reset) {
      page = 0;
      focusedDay = "";
    }
    const range = rows.filter((r) => (!task.value || task.value === r.task)
      && (!user.value || user.value === r.user_id)
      && (!start.value || start.value <= r.date) && (!end.value || end.value >= r.date));
    filtered = focusedDay ? range.filter((r) => r.date === focusedDay) : range;
    renderMetrics();
    renderCalendar(range);
    renderPage();
  }

  function updateOptions(select, key, label) {
    const previous = select.value;
    const values = [...new Set(rows.map((item) => item[key]).filter(Boolean))].sort();
    select.replaceChildren(option("", label), ...values.map((v) => option(v)));
    if (values.includes(previous)) select.value = previous;
  }

  task.onchange = user.onchange = () => filter();
  start.onchange = end.onchange = (event) => {
    if (event.target.value) month = event.target.value.slice(0, 7);
    filter();
  };
  $("#record-reset").onclick = () => {
    task.value = user.value = start.value = end.value = "";
    month = today.slice(0, 7);
    filter();
  };
  function moveMonth(offset) {
    const date = atMidnight(month + "-01");
    date.setUTCMonth(date.getUTCMonth() + offset);
    month = dateKey(date).slice(0, 7);
    filter();
  }
  $("#prev-month").onclick = () => moveMonth(-1);
  $("#next-month").onclick = () => moveMonth(1);
  $("#this-month").onclick = () => { month = today.slice(0, 7); filter(); };
  function movePage(offset) {
    page += offset;
    renderPage();
    $("#record-list").scrollIntoView({ block: "start" });
  }
  $("#record-prev").onclick = () => movePage(-1);
  $("#record-next").onclick = () => movePage(1);
  $("#record-export").onclick = () => {
    const lines = [[msg("task"), msg("userId"), msg("date"), msg("checkInTime"), msg("successes"), msg("attemptCount"), msg("source")],
      ...filtered.map((r) => [r.task, r.user_id, r.date, r.timestamp, r.succeeded, r.attempted, r.source])];
    download("check-ins-" + today + ".csv", "\uFEFF" + lines.map((line) =>
      line.map(csvCell).join(",")).join("\r\n"), "text/csv");
  };

  async function maintain(button, operation) {
    button.disabled = true;
    try {
      setText(actionStatus, await operation());
      await refresh();
    } catch (error) {
      setText(actionStatus, errorMessage(error));
    } finally {
      button.disabled = false;
    }
  }

  $("#migrate-records").onclick = (event) => {
    const user = $("#legacy-user").value.trim();
    if (user && !/^\d+$/.test(user)) {
      setText(actionStatus, msg("numericUser"));
      return;
    }
    if (!confirm(msg("confirmMigration"))) return;
    maintain(event.currentTarget, async () => {
      const data = await api("/api/v1/sign-records/migrate" + (user ? "?legacy_user_id=" + user : ""), { method: "POST" });
      return join([msg("migrationSummary", data.records, data.files),
        data.skipped.length ? msg("skipped", join(data.skipped, msg("listSeparator"))) : ""]);
    });
  };
  $("#cleanup-records").onclick = (event) => {
    const before = $("#cleanup-date").value;
    if (!before) {
      setText(actionStatus, msg("cutoff"));
      return;
    }
    if (!confirm(msg("confirmCleanup", before))) return;
    maintain(event.currentTarget, async () => {
      const data = await api("/api/v1/sign-records?before=" + before, { method: "DELETE" });
      return msg("cleanupSummary", data.records, data.stats);
    });
  };

  return (records, stats) => {
    rows = mergedRecords(records, stats);
    today = stats.today;
    month ??= today.slice(0, 7);
    updateOptions(task, "task", msg("allTasks"));
    updateOptions(user, "user_id", msg("allUsers"));
    filter(false);
  };
}

export function createUsers({ api, refresh, toast }) {
  function showChats(user) {
    const search = el("input", { type: "search", placeholder: msg("searchChatHint"), autofocus: true });
    const list = el("div", { className: "result-list" });
    function filter() {
      const query = search.value.trim().toLowerCase();
      const matches = user.latest_chats.map((chat) =>
        [chat.title || [chat.first_name, chat.last_name].filter(Boolean).join(" "), chat.username && "@" + chat.username, chat.id]
          .filter(Boolean).join(" · ")).filter((label) => label.toLowerCase().includes(query));
      list.replaceChildren(...matches.map((label) => el("div", { className: "result-row" }, label)));
      if (!matches.length) setText(list, msg("noCachedMatches"));
    }
    search.oninput = filter;
    filter();
    dialog(msg("userChats", user.user_id), field(msg("searchCache"), search), list);
  }
  async function clear(user) {
    if (!confirm(msg("confirmClearUser", user.user_id))) return;
    try {
      await api("/api/v1/users/" + encodeURIComponent(user.user_id) + "/cache", { method: "DELETE" });
      await refresh();
      toast(msg("cacheCleared"));
    } catch (error) {
      toast(errorMessage(error), true);
    }
  }
  return (users) => {
    setText($("#user-count"), msg("userCount", users.length));
    const cards = users.map((user) => {
      const data = user.data || {};
      const name = [data.first_name, data.last_name].filter(Boolean).join(" ") || data.username || msg("userNumber", user.user_id);
      return el("article", { className: "user-card" },
        el("span", { className: "user-avatar", "aria-hidden": "true" }, localized(() => String(name)[0].toUpperCase())),
        el("strong", { title: name }, name), note("ID " + user.user_id),
        el("div", { className: "control-row" },
          el("button", { className: "text-button", type: "button", onClick: () => showChats(user) },
            msg("cacheCount", user.latest_chats.length)),
          el("button", { className: "text-button", type: "button", onClick: () => clear(user) }, msg("clearCache"))));
    });
    if (!cards.length) cards.push(note(msg("emptyCache")));
    $("#user-grid").replaceChildren(...cards);
  };
}

export function createLogControls(view, name) {
  const search = el("input", { type: "search", "aria-label": msg("searchLogs"), placeholder: msg("searchLogs") });
  const level = el("select", { "aria-label": msg("logLevel") }, option("", msg("allLevels")),
    option("ERROR", msg("error")), option("WARNING", msg("warning")), option("INFO", msg("info")), option("DEBUG", msg("debug")));
  const count = note("");
  const save = el("button", { type: "button", className: "text-button" }, msg("downloadLog"));
  view.before(el("div", { className: "log-filter" },
    el("div", { className: "field" }, search), el("div", { className: "field" }, level), count, save));
  let lines = [], empty = msg("noLogs"), shown = [];

  function render(followEnd) {
    const follow = followEnd || view.scrollHeight - view.scrollTop - view.clientHeight < 32;
    const match = search.value.trim().toLowerCase();
    shown = lines.filter((line) => {
      if (!line.toLowerCase().includes(match)) return false;
      if (!level.value) return true;
      const tag = line.match(/\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]/)?.[1]
        || (line.endsWith(" failed") ? "ERROR" : "INFO");
      return tag === level.value || (tag === "CRITICAL" && level.value === "ERROR");
    });
    save.disabled = shown.length === 0;
    setText(count, msg("logCount", shown.length, lines.length));
    const content = shown.length ? shown.join("\n") : lines.length ? msg("noMatchingLogs") : empty;
    if (view.textContent !== String(content)) setText(view, content);
    if (follow) view.scrollTop = view.scrollHeight;
  }
  search.oninput = level.onchange = () => render(true);
  save.onclick = () => download(name(), shown.join("\n") + "\n");
  return (data, placeholder, followEnd, reset = false) => {
    if (reset) level.value = search.value = "";
    lines = data;
    empty = placeholder;
    render(followEnd);
  };
}
