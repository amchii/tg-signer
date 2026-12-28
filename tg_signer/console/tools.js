import { msg, join, setText, errorMessage } from "./i18n.js";
import { $, $$, element, previewSchedule } from "./ui.js";

const actions = { send: msg("sendMessage"), schedule: msg("createScheduled"), members: msg("lookupMembers"), topics: msg("lookupTopics") };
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
    setText(submit, actions[page]);
  }

  function clear() {
    result.replaceChildren(hint(msg("toolInitial")));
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
        result.replaceChildren(element("a", { href: "#/accounts", className: "text-button" }, msg("addAccountFirst")));
      }
      form.inert = !data.accounts.length;
    } catch (error) {
      setText(result, errorMessage(error));
    }
  }

  function render(data, action) {
    if (action === "send") {
      const deletion = $("#tool-delete").value;
      result.replaceChildren(row(msg(deletion ? "sentDeleted" : "sent"),
        hint(join([msg("chatById", chat.value), data.message?.id && msg("messageId", data.message.id)].filter(Boolean), " · "))));
      return;
    }
    if (action === "schedule" && data.id) {
      result.replaceChildren(row(msg("queued"),
        element("button", { type: "button", className: "text-button", onClick: () => openTaskLog(data) }, msg("viewLog"))));
      return;
    }
    const list = data.members || data.topics || data.scheduled || data.messages || [];
    const items = list.map((item) => {
      if (action === "members") return row([item.first_name, item.last_name, item.username && "@" + item.username].filter(Boolean).join(" "),
        hint(join(["ID " + item.id, item.is_bot && msg("bot")].filter(Boolean), " · ")));
      if (action === "topics") return row(item.name, hint(msg("topicById", item.id)),
        element("button", { type: "button", className: "text-button", onClick: () => {
          topic.value = item.id;
          location.hash = "#/tools";
        } }, msg("sendToTopic")));
      return row(item.text || item.caption || msg("nonText"), hint(item.at || item.date || msg("unknownTime")));
    });
    result.replaceChildren(hint(items.length ? msg("resultsCount", items.length) : msg("noResults")), ...items);
  }

  async function perform(action) {
    if (!account.value || !chat.value.trim()) {
      setText(result, msg("requireChat"));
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
        const operation = action === "send" ? msg("sendNow") : msg("scheduleCount", body.next_times);
        const destination = target.chat_id + (topic.value ? " · " + msg("topicNumber", topic.value) : "");
        if (!confirm(msg("sendConfirm", target.account, destination, operation))) return;
        setText(result, body.delete_after ? msg("sendingDelete") : msg("submitting"));
        data = await api("/api/v1/actions/" + method, { method: "POST", body });
      } else {
        const params = new URLSearchParams(target);
        if (action !== "scheduled-messages") params.set("limit", $("#tool-limit").value);
        if (action === "members") {
          params.set("admin", $("#tool-admin").checked);
          params.set("query", $("#tool-keyword").value);
        }
        setText(result, msg("queryingTelegram"));
        data = await api("/api/v1/actions/" + action + "?" + params);
      }
      if (id === request) render(data, action);
      else if (sending) toast(msg("toolSubmitted", target.chat_id));
    } catch (error) {
      const message = sending && (!error.status || error.status >= 500)
        ? join([errorMessage(error), msg("checkTelegram")]) : errorMessage(error);
      if (id === request) setText(result, message);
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
    }, { title: msg("selectChat"), topics: ["send", "schedule"].includes(page) });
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
