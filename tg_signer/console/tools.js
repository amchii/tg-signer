import { $, $$, element, previewSchedule } from "./ui.js";

const actions = { send: "发送消息", schedule: "创建定时消息", members: "查询成员", topics: "查询话题" };
const row = (...items) => element("div", { className: "result-row" }, ...items);
const hint = (text) => element("small", { className: "hint" }, text);

export function createTools({ api, toast, populateAccounts, pickChat, openTaskLog }) {
  const form = $("#tool-form");
  const account = $("#tool-account");
  const chat = $("#tool-chat");
  const topic = $("#tool-topic");
  const content = $("#tool-text");
  const result = $("#tool-result");
  const submit = $("#tool-submit");
  let page, accounts, request = 0;

  function updateFields() {
    for (const section of $$("[data-tools]", form)) {
      section.hidden = !section.dataset.tools.split(" ").includes(page);
      for (const input of $$("input, select", section)) input.disabled = section.hidden;
    }
    const dice = page === "send" && $("#tool-kind").value === "dice";
    $("#tool-emoji-field").hidden = !dice;
    $("#tool-text-field").hidden = !(content.required = page === "schedule" || (page === "send" && !dice));
    $("#tool-keyword").disabled = page !== "members" || $("#tool-admin").checked;
    submit.textContent = actions[page];
  }

  function clear() {
    result.replaceChildren(hint("提交操作后，结果将显示在这里。"));
  }

  function resetChat() {
    topic.value = "";
    $("#tool-chat-label").textContent = "";
    clear();
  }

  function leave() {
    request++;
    clear();
  }

  async function refresh(tab = "send") {
    const id = ++request;
    page = tab;
    updateFields();
    clear();
    form.inert = true;
    try {
      const data = await api("/api/v1/accounts");
      if (id !== request) return;
      accounts = data;
      const previous = account.value;
      populateAccounts(account, data);
      if (data.accounts.includes(previous)) account.value = previous;
      else {
        if (data.accounts.length === 1) account.value = data.accounts[0];
        if (previous) {
          chat.value = "";
          resetChat();
        }
      }
      if (!data.accounts.length) {
        result.replaceChildren(element("a", { href: "#/accounts", className: "text-button" }, "请先添加 Telegram 账户 →"));
      }
      form.inert = !data.accounts.length;
    } catch (error) {
      result.textContent = error.message;
    }
  }

  function render(data, action) {
    if (action === "send") {
      const deletion = $("#tool-delete").value;
      result.replaceChildren(row("消息已发送" + (deletion ? "并已删除" : ""),
        hint("对话 " + chat.value + (data.message?.id ? " · 消息 ID " + data.message.id : ""))));
      return;
    }
    if (action === "schedule" && data.id) {
      result.replaceChildren(row("定时消息已提交后台处理",
        element("button", { type: "button", className: "text-button", onClick: () => openTaskLog(data) }, "查看任务日志")));
      return;
    }
    const list = data.members || data.topics || data.scheduled || data.messages || [];
    const items = list.map((item) => {
      if (action === "members") return row([item.first_name, item.last_name, item.username && "@" + item.username].filter(Boolean).join(" "),
        hint("ID " + item.id + (item.is_bot ? " · 机器人" : "")));
      if (action === "topics") return row(item.name, hint("话题 ID " + item.id),
        element("button", { type: "button", className: "text-button", onClick: () => {
          topic.value = item.id;
          location.hash = "#/tools";
        } }, "在此话题发消息 →"));
      return row(item.text || item.caption || "非文本消息", hint(item.at || item.date || "时间未知"));
    });
    result.replaceChildren(hint(items.length ? "共 " + items.length + " 条" : "没有查询到结果"), ...items);
  }

  async function perform(action) {
    if (!account.value || !chat.value.trim()) {
      result.textContent = "请先选择账户并填写对话";
      return;
    }
    const sending = action === "send" || action === "schedule";
    const target = { account: account.value, chat_id: chat.value.trim() };
    const id = ++request;
    form.inert = true;
    try {
      let data;
      if (sending) {
        const dice = action === "send" && $("#tool-kind").value === "dice";
        const body = { ...target, message_thread_id: Number(topic.value) || null };
        if (dice) body.emoji = $("#tool-emoji").value;
        else body.text = content.value;
        let method = dice ? "send-dice" : "send-text";
        if (action === "schedule") {
          method = "schedule-messages";
          body.crontab = $("#tool-cron").value.trim();
          body.next_times = Number($("#tool-times").value);
          body.random_seconds = Number($("#tool-random").value);
        } else {
          const delay = $("#tool-delete").value;
          body.delete_after = delay === "" ? null : Number(delay);
        }
        const operation = action === "send" ? "立即发送消息" : "创建 " + body.next_times + " 条定时消息";
        const destination = target.chat_id + (topic.value ? " · 话题 " + topic.value : "");
        if (!confirm("确定使用账户 " + target.account + " 向 " + destination + " " + operation + "？")) return;
        result.textContent = body.delete_after ? "正在发送并等待删除…" : "正在提交…";
        data = await api("/api/v1/actions/" + method, { method: "POST", body });
      } else {
        const params = new URLSearchParams(target);
        if (action !== "scheduled-messages") params.set("limit", $("#tool-limit").value);
        if (action === "members") {
          params.set("admin", $("#tool-admin").checked);
          params.set("query", $("#tool-keyword").value);
        }
        result.textContent = "正在查询 Telegram…";
        data = await api("/api/v1/actions/" + action + "?" + params);
      }
      if (id === request) render(data, action);
      else if (sending) toast("消息操作已提交 · " + target.chat_id);
    } catch (error) {
      const message = error.message + (sending && (!error.status || error.status >= 500)
        ? "。请先检查 Telegram 中是否已发送或排期，再决定是否重试。" : "");
      if (id === request) result.textContent = message;
      else if (sending) toast(message, true);
    } finally {
      if (id === request) form.inert = false;
    }
  }

  $("#tool-choose").onclick = () => {
    pickChat(accounts, account.value, (target, source) => {
      clear();
      account.value = source.account;
      chat.value = target.chat_id;
      topic.value = target.message_thread_id || "";
      $("#tool-chat-label").textContent = target.name;
    }, { title: "选择对话", topics: ["send", "schedule"].includes(page) });
  };
  account.onchange = () => { chat.value = ""; resetChat(); };
  chat.oninput = resetChat;
  $("#tool-kind").onchange = $("#tool-admin").onchange = updateFields;
  $("#tool-preview").onclick = () => previewSchedule(api, $("#tool-cron").value);
  $("#tool-clear").onclick = clear;
  $("#tool-list").onclick = () => perform("scheduled-messages");
  form.onsubmit = (event) => {
    event.preventDefault();
    perform(page);
  };
  return { refresh, leave };
}
