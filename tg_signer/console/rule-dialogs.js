import { msg, join, setText, errorMessage } from "./i18n.js";
import { element as el, dialog, field, check, formatTime } from "./ui.js";
import { actions } from "./rule-form.js";

const row = (...children) => el("div", { className: "control-row" }, ...children);
const hint = (text) => el("small", { className: "hint" }, text);
const results = () => el("div", { className: "result-list", role: "status" });
const submit = (text) => el("button", { type: "submit", className: "button button-primary" }, text);

export function pickMember(api, accounts, previous, chatId, onPick) {
  const account = el("select", { required: true }, accounts.accounts.map((name) => el("option", { value: name }, name)));
  if (accounts.accounts.includes(previous)) account.value = previous;
  else if (accounts.accounts.includes(accounts.default_account)) account.value = accounts.default_account;
  const chat = el("input", { required: true, value: chatId || "", placeholder: msg("idOrUser") });
  const query = el("input", { type: "search" });
  const admin = el("input", { type: "checkbox" });
  admin.onchange = () => { query.disabled = admin.checked; };
  const button = submit(msg("lookupMembers"));
  const list = results();
  const form = el("form", { className: "rule-stack" },
    el("div", { className: "field-row" }, field(msg("account"), account), field(msg("groupChannel"), chat)),
    field(msg("memberQuery"), query), row(check(msg("adminFilter"), admin), button));
  const view = dialog(msg("pickSender"), form, list);
  form.oninput = () => list.replaceChildren();
  form.onsubmit = async (event) => {
    event.preventDefault();
    const params = new URLSearchParams({ account: account.value, chat_id: chat.value, query: query.value, admin: admin.checked, limit: 50 });
    form.inert = true;
    setText(list, msg("searching"));
    try {
      const { members } = await api("/api/v1/actions/members?" + params);
      list.replaceChildren(...members.map((user) =>
        el("button", { type: "button", className: "result-row", onClick: () => {
          onPick(user);
          view.close();
        } }, [user.first_name, user.last_name, user.username && "@" + user.username, user.id].filter(Boolean).join(" · "))));
      if (!members.length) setText(list, msg("membersMissing"));
    } catch (error) {
      if (error.status === 401) view.close();
      setText(list, errorMessage(error));
    } finally {
      form.inert = false;
    }
  };
}

export function simulate(api, kind, config) {
  const rule = config.rules?.find((item) => item.enabled && item.triggers.some((t) => t.type === "message"));
  const first = config.match_cfgs?.[0] ?? rule?.triggers.find((t) => t.type === "message").params;
  if (!first) {
    return dialog(msg("simulate"), hint(kind === "monitor" ? msg("needMonitor")
      : msg("noTriggersEnabled")));
  }
  const scope = rule?.filters;
  const source = first.chat_id || first.chat_ids?.[0] || scope?.chat_id || scope?.chat_ids?.[0];
  const from = first.from_user_ids?.[0] ?? scope?.from_user_ids?.[0];
  const chat = el("input", { required: true, value: source || "", placeholder: msg("idOrUser") });
  const sender = el("input", { value: from || "", placeholder: msg("idOrUser") });
  const replyId = el("input", { type: "number", min: 1, value: first.reply_to_message_id });
  const self = el("input", { type: "checkbox" });
  const senderChat = el("input", { type: "checkbox" });
  senderChat.onchange = () => {
    sender.disabled = self.disabled = senderChat.checked;
  };
  const reply = el("input", { type: "checkbox" });
  const content = el("textarea", { required: true, rows: 3, autofocus: true });
  self.checked = from === "me" || from === "self";
  reply.checked = Boolean(first.reply_to_me);
  if (["exact", "contains"].includes(first.rule || scope?.text_rule)) {
    content.value = first.rule_value ?? scope?.text_value ?? "";
  }
  const list = results();
  const button = submit(msg("testMatch"));
  const form = el("form", { className: "rule-stack" },
    el("div", { className: "field-row" }, field(msg("sourceChat"), chat), field(msg("optionalSender"), sender)),
    field(msg("messageText"), content),
    row(check(msg("fromMe"), self), check(msg("sentAsChat"), senderChat),
      kind === "automation" ? check(msg("replyToMine"), reply) : null),
    kind === "automation" ? field(msg("optionalReply"), replyId) : null,
    button);
  const view = dialog(msg("simulate"), hint(msg("simulationHelp")), form, list);
  form.oninput = () => list.replaceChildren();
  form.onsubmit = async (event) => {
    event.preventDefault();
    const body = {
      config, chat_id: chat.value, sender: senderChat.checked ? null : sender.value.trim() || null, text: content.value,
      is_self: !senderChat.checked && self.checked, is_sender_chat: senderChat.checked,
      reply_to_me: reply.checked, reply_to_message_id: Number(replyId.value) || null,
    };
    button.disabled = true;
    try {
      const data = await api("/api/v1/rules/" + kind + "/preview", { method: "POST", body });
      list.replaceChildren(...data.map((item) => {
        if (kind === "automation") return el("div", { className: "result-row" },
          el("strong", {}, msg("matchedRule", item.rule, item.trigger)),
          hint(item.handlers.length ? join(item.handlers.map((key) => actions[key] || key), " → ") : msg("noActions")));
        const extra = [...item.external, item.server_chan && msg("serverChan")].filter(Boolean);
        return el("div", { className: "result-row" }, el("strong", {}, msg("matchedMonitor", item.rule, item.target)),
          el("span", {}, item.ai ? msg("aiGenerated") : item.reply || msg("noReply")),
          item.reply_to_message === null && (item.ai || item.reply) ? hint(msg("replyTargetUnknown")) : null,
          item.reply_to_message && (item.ai || item.reply) ? hint(msg("replyInSource")) : null,
          extra.length ? hint(msg("extraDest", join(extra, msg("listSeparator")))) : null);
      }));
      if (!data.length) setText(list, msg("notMatched"));
    } catch (error) {
      if (error.status === 401) view.close();
      setText(list, errorMessage(error));
    } finally {
      button.disabled = false;
    }
  };
}

export function showTriggers(api, path) {
  const list = results();
  const reload = el("button", { className: "button button-secondary", type: "button" }, msg("refresh"));
  const view = dialog(msg("historyTitle"), hint(msg("historyHint")), list, reload);
  const outcomes = { completed: msg("actionsCompleted"), failed: msg("actionFailed"), stop: msg("earlyStop"), defer: msg("deferred") };
  const types = { message: msg("message"), timer: msg("timer"), startup: msg("startup") };
  reload.onclick = async () => {
    reload.disabled = true;
    try {
      const data = await api(path + "/triggers");
      list.replaceChildren(...data.map((item) =>
        el("div", { className: "result-row" },
          el("strong", {}, join([item.rule, item.trigger, join([types[item.type], item.enabled ? "" : msg("disabledSuffix")])], " · ")),
          hint(join([item.user_id && msg("userNumber", item.user_id), msg("triggerCount", item.count),
            msg("lastRun", formatTime(item.last_run_at)), outcomes[item.outcome],
            item.enabled && item.next_run_at && msg("triggerNext", formatTime(item.next_run_at))].filter(Boolean), " · ")))));
      if (!data.length) setText(list, msg("noTriggers"));
    } catch (error) {
      if (error.status === 401) view.close();
      setText(list, errorMessage(error));
    } finally {
      reload.disabled = false;
    }
  };
  reload.click();
}
