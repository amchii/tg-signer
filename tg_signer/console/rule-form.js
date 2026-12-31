import { msg, t, setText, setValidity, uiError } from "./i18n.js";
import { $, element as el, field } from "./ui.js";
import { advanced, examples, revealExample, scheduleFields } from "./config-fields.js";

const matches = { contains: msg("contains"), exact: msg("exact"), regex: msg("regex"), all: msg("allMessages") };
const triggers = { message: msg("incoming"), timer: msg("timer"), startup: msg("startupTrigger") };
export const actions = {
  send_text: msg("sendText"), reply_text: msg("replyText"), ai_reply: msg("aiReply"), forward: msg("forwardMessage"),
  external_forward: msg("forwardExternal"), server_chan: msg("serverChanPush"), extract_regex: msg("extractRegex"),
  blacklist_filter: msg("blacklist"), delay: msg("wait"), schedule_next: msg("scheduleNext"),
  random_pick: msg("randomPick"), store_state: msg("storeVar"), load_state: msg("loadVar"), custom: msg("customHandler"),
};

const row = (...children) => el("div", { className: "control-row" }, ...children);
const grid = (...children) => el("div", { className: "rule-grid" }, ...children);
const note = (text) => el("small", { className: "hint" }, text);
const button = (text, onClick) =>
  el("button", { type: "button", className: "text-button", onClick }, text);
const idValue = (value) => /^-?\d+$/.test(value.trim()) ? Number(value) : value.trim();
const parts = (value) => value.split(/[,，\n]/).map((s) => s.trim()).filter(Boolean);
const toIds = (value) => parts(value).map(idValue);
const lines = (value) => value.split("\n").filter(Boolean);

function dropdown(label, choices, value, onChange) {
  const control = el("select", {}, Object.entries(choices).map(([id, text]) => el("option", { value: id }, text)));
  control.value = value;
  control.onchange = () => onChange(control.value);
  return field(label, control);
}

const monitorItem = () => ({
  chat_id: "", rule: "contains", rule_value: "", ignore_case: true, always_ignore_me: true,
});

function ruleExamples(automation) {
  if (!automation) return [
    { name: msg("keywordReply"), description: msg("keywordReplyHelp"),
      value: () => ({ ...monitorItem(), rule_value: t("hours"), default_send_text: t("hoursReply") }) },
    { name: msg("aiSample"), description: msg("aiSampleHelp"),
      value: () => ({ ...monitorItem(), rule_value: t("askExample"), ai_reply: true,
        ai_prompt: t("aiPromptSample") }) },
    { name: msg("signup"), description: msg("signupHelp"),
      value: () => ({ ...monitorItem(), rule_value: t("signupText"), push_via_server_chan: true }) },
  ];
  return [
    { name: msg("weekdayName"), description: msg("weekdayHelp"),
      value: () => ({ id: "weekday", triggers: [{ type: "timer", params: { cron: "0 9 * * 1-5" } }],
        handlers: [{ handler: "send_text", params: { text: t("morning") } }] }) },
    { name: msg("keywordForward"), description: msg("forwardHelp"),
      value: () => ({ id: "forward", triggers: [{ type: "message", params: { chat_id: "" } }],
        filters: { text_rule: "contains", text_value: t("notice"), ignore_case: true },
        handlers: [{ handler: "forward", params: {} }] }) },
    { name: msg("startupAlert"), description: msg("startupHelp"),
      value: () => ({ id: "startup", triggers: [{ type: "startup", params: {} }],
        handlers: [{ handler: "send_text", params: { text: t("startupExample") } }] }) },
  ];
}

export function renderRules(root, kind, config, { changed, chooseChat, chooseMembers, suggestName, timezone, previewCron }) {
  const automation = kind === "automation";
  const rules = automation ? config.rules : config.match_cfgs;
  if (!Array.isArray(rules)) throw uiError(automation ? msg("rulesInvalid") : msg("monitorsInvalid"));
  const opened = new WeakSet();
  if (rules[0]) opened.add(rules[0]);
  const edited = () => changed(config);
  function redraw() {
    draw();
    edited();
  }

  function input(model, key, label, options = {}) {
    const { area, convert, placeholder, type = "text", required, min, step, initial, className } = options;
    const value = model[key] ?? initial ?? "";
    const control = el(area ? "textarea" : "input", {
      type: area ? null : type, rows: area, placeholder, required: required || null,
      min, step, name: options.name, className: className || "", autocomplete: "off",
    });
    control.value = Array.isArray(value) ? value.join(area ? "\n" : ", ") : value;
    control.oninput = () => {
      const raw = control.value;
      if (!raw && !control.required) delete model[key];
      else model[key] = convert ? convert(raw) : type === "number" ? Number(raw) : raw;
      edited();
    };
    return field(label, control);
  }

  function number(model, key, label, min = 0, options = {}) {
    return input(model, key, label, { type: "number", min, ...options });
  }

  function check(model, key, label, initial = false, refresh = false) {
    const control = el("input", { type: "checkbox" });
    control.checked = model[key] ?? initial;
    control.onchange = () => {
      model[key] = control.checked;
      if (refresh) redraw();
      else edited();
    };
    return el("label", { className: "checkbox" }, control, label);
  }

  function json(model, key, label) {
    const control = el("textarea", { rows: 3, spellcheck: "false", className: "json-field" });
    const raw = model[key];
    control.value = typeof raw === "string" ? raw : JSON.stringify(raw ?? {}, null, 2);
    if (typeof raw === "string") setValidity(control, msg("jsonInvalid"));
    control.oninput = () => {
      try {
        const value = JSON.parse(control.value || "{}");
        if (!value || typeof value !== "object" || Array.isArray(value)) throw uiError(msg("jsonRequired"));
        model[key] = value;
        setValidity(control, "");
      } catch {
        // 暂存还未写完的内容，添加其他动作时不会清掉输入。
        model[key] = control.value;
        setValidity(control, msg("jsonInvalid"));
      }
      edited();
    };
    return field(label, control);
  }

  function target(model, key = "chat_id", label = msg("chatId"), required = false) {
    const control = input(model, key, label, { required, convert: idValue,
      className: automation ? "rule-chat" : "chat-id", placeholder: msg("numericUsername") });
    return el("div", { className: "inline-field" }, control, button(msg("chooseChat"), () => {
      chooseChat((chat) => {
        model[key] = chat.chat_id;
        $("input", control).value = chat.chat_id;
        $("input", control).dispatchEvent(new Event("input", { bubbles: true }));
      });
    }));
  }

  function senders(model, source) {
    const control = input(model, "from_user_ids", msg("senders"), {
      placeholder: msg("senderHint"), convert: toIds,
    });
    return el("div", { className: "inline-field" }, control, button(msg("chooseMember"), () => {
      chooseMembers(model.chat_id ?? model.chat_ids?.[0] ?? source?.chat_id, (user) => {
        model.from_user_ids = [...new Set([...(model.from_user_ids || []), user.id])];
        $("input", control).value = model.from_user_ids.join(", ");
        edited();
      });
    }));
  }

  function moveActions(list, index, label) {
    function move(offset) {
      const [item] = list.splice(index, 1);
      list.splice(index + offset, 0, item);
      redraw();
    }
    return row(index ? button(msg("up"), () => move(-1)) : null,
      index < list.length - 1 ? button(msg("down"), () => move(1)) : null,
      button(label, () => { list.splice(index, 1); redraw(); }));
  }

  function matching(model, key, valueKey) {
    const rule = model[key] || (automation ? "all" : "exact");
    return grid(dropdown(msg("matchMode"), matches, rule, (v) => { model[key] = v; redraw(); }),
      rule === "all" ? null : input(model, valueKey, msg("matchText"), {
        required: true, name: "match-value", placeholder: rule === "regex" ? msg("regexExample") : msg("matchExample"),
      }),
      rule === "all" ? null : check(model, "ignore_case", msg("ignoreCase"), true));
  }

  function forwards(model, key) {
    const items = model[key] || [];
    return el("div", { className: "rule-stack" },
      items.map((item, i) => el("div", { className: "rule-step" },
        row(el("strong", {}, item.type.toUpperCase()), button(msg("removeTarget"), () => { items.splice(i, 1); redraw(); })),
        item.type === "http"
          ? grid(input(item, "url", msg("postUrl"), { type: "url", required: true }), json(item, "headers", msg("headers")))
          : grid(input(item, "host", msg("host"), { required: true }), number(item, "port", msg("port"), 1, { required: true })))),
      row(["http", "udp"].map((type) => button(msg("addForward", type.toUpperCase()), () => {
        (model[key] ??= []).push({ type });
        redraw();
      }))));
  }

  function monitor(rule) {
    return [
      el("h4", {}, msg("whatToMatch")),
      grid(target(rule, "chat_id", msg("listenChat"), true), senders(rule)),
      matching(rule, "rule", "rule_value"),
      row(check(rule, "always_ignore_me", msg("ignoreSelf")),
        check(rule, "ignore_sender_chat", msg("ignoreSenderChat"))),
      el("h4", {}, msg("whatToDo")),
      rule.ai_reply
        ? note(msg("aiPriority"))
        : input(rule, "default_send_text", msg("defaultReply"), {
          area: 2, placeholder: msg("defaultReplyHint"),
        }),
      check(rule, "reply_to_message", msg("replyInSource")),
      advanced(msg("replyOptions"),
        rule.forward_to_chat_id || rule.delete_after != null || rule.send_text_search_regex || rule.send_text_template || rule.ai_reply,
        grid(target(rule, "forward_to_chat_id", msg("replyElsewhere")),
          number(rule, "delete_after", msg("deleteAfter"))),
        grid(input(rule, "send_text_search_regex", msg("optionalRegex"), { placeholder: msg("regexExample") }),
          input(rule, "send_text_template", msg("optionalTemplate"), { placeholder: msg("templateExample") })),
        check(rule, "ai_reply", msg("useAi"), false, true),
        rule.ai_reply ? input(rule, "ai_prompt", msg("aiPrompt"), { area: 3, required: true }) : null),
      advanced(msg("externalOptions"), rule.external_forwards?.length || rule.push_via_server_chan,
        forwards(rule, "external_forwards"),
        check(rule, "push_via_server_chan", msg("useServerChan"), false, true),
        rule.push_via_server_chan ? input(rule, "server_chan_send_key", msg("sendKeyEnv"),
          { type: "password", placeholder: msg("sendKeyHint") }) : null),
    ];
  }

  function trigger(item, index, list) {
    const p = item.params ??= {};
    const type = item.type;
    const options = [input(item, "id", msg("optionalTrigger"))];
    let source, sourceHint;
    let active = item.id;
    if (type === "message") {
      // 空字符串表示示例尚未选来源。已有配置省略 chat_id 时仍支持不限对话。
      source = target(p, "chat_id", msg("listenChat"), p.chat_id != null);
      $("input", source).name = "source-chat";
      const other = input(p, "chat_ids", msg("moreChats"), { convert: toIds });
      const chat = $("input", source);
      sourceHint = row();
      function updateScope() {
        const scoped = p.chat_id != null && !p.chat_ids?.length;
        chat.required = scoped;
        sourceHint.replaceChildren(scoped
          ? note(msg("pickSource"))
          : note(msg("allSourcesHint")));
        if (scoped) sourceHint.append(button(msg("anySource"), () => { delete p.chat_id; redraw(); }));
      }
      source.oninput = other.oninput = updateScope;
      updateScope();
      options.push(other, senders(p), check(p, "ignore_sender_chat", msg("ignoreSenderChat")),
        number(p, "reply_to_message_id", msg("replyIdFilter"), 1), check(p, "reply_to_me", msg("replyToMe")));
      active ||= p.chat_ids?.length || p.from_user_ids?.length || p.ignore_sender_chat || p.reply_to_message_id || p.reply_to_me;
    } else {
      options.push(target(p, "chat_id", msg("defaultChat")));
      if (type === "timer") options.push(number(p, "random_seconds", msg("randomDelay"), 0, { initial: 0 }));
      active ||= p.chat_id || p.random_seconds;
    }
    return el("div", { className: "rule-step" },
      grid(dropdown(msg("triggerType"), triggers, type, (v) => {
        item.type = v;
        item.params = { chat_id: p.chat_id };
        if (v === "timer") item.params.cron = "0 9 * * *";
        redraw();
      }), source),
      type === "timer" ? scheduleFields(p, { timezone, changed: edited, previewCron }) : null,
      type === "startup" ? note(msg("startupNote")) : null,
      sourceHint,
      advanced(type === "message" ? msg("triggerOptions") : msg("timerOptions"), active, grid(...options)),
      moveActions(list, index, msg("removeTrigger")));
  }

  function handler(item, index, list, triggerTypes) {
    const p = item.params ??= {};
    const name = Object.hasOwn(actions, item.handler) ? item.handler : "custom";
    const fields = [];
    const messageOnly = item.trigger_type ? item.trigger_type === "message"
      : triggerTypes.size === 1 && triggerTypes.has("message");
    if (triggerTypes.size > 1 || item.trigger_type) {
      const choices = { "": msg("allTriggers") };
      for (const type of triggerTypes) choices[type] = triggers[type];
      if (item.trigger_type) choices[item.trigger_type] = triggers[item.trigger_type];
      fields.push(dropdown(msg("actionTrigger"), choices, item.trigger_type || "", (v) => {
        if (v) item.trigger_type = v;
        else delete item.trigger_type;
        redraw();
      }));
    }
    switch (name) {
      case "send_text": case "reply_text": case "ai_reply": {
        if (name === "ai_reply") {
          fields.push(input(p, "prompt", msg("prompt"), { area: 2, required: true }),
            grid(input(p, "input", msg("customInput")), number(p, "recent_limit", msg("recentLimit")),
              input(p, "store_var", msg("resultVar"))));
        } else {
          fields.push(input(p, "text", msg("textTemplate"), { area: 2, required: true, placeholder: msg("variableHint") }));
        }
        const dest = target(p, "chat_id", messageOnly ? msg("currentChat") : msg("destChat"));
        if (!messageOnly) {
          if (name === "send_text") $("input", dest).dataset.sendTarget = item.trigger_type || "";
          fields.push(dest);
        }
        fields.push(advanced(messageOnly ? msg("destOptions") : msg("deleteOptions"),
          messageOnly && p.chat_id || p.delete_after != null || p.reply_to_message_id,
          grid(messageOnly ? dest : null, number(p, "delete_after", msg("deleteAfter")),
            number(p, "reply_to_message_id", msg("replyId"), 1))));
        break;
      }
      case "forward":
        fields.push(target(p, p.to_chat_id && !p.chat_id ? "to_chat_id" : "chat_id", msg("forwardDest"), true));
        break;
      case "external_forward": fields.push(forwards(p, "targets")); break;
      case "server_chan":
        fields.push(grid(input(p, "title", msg("title")), input(p, "send_key", msg("optionalKey"), { type: "password" })),
          input(p, "body", msg("notificationBody"), { area: 2 }));
        break;
      case "extract_regex":
        fields.push(grid(input(p, p.regex && !p.pattern ? "regex" : "pattern", msg("regex"), { required: true }),
          input(p, "group", msg("regexGroup"), { convert: idValue, placeholder: "1" }),
          input(p, "var", msg("saveAs"))), check(p, "ignore_case", msg("ignoreCase"), true));
        break;
      case "blacklist_filter":
        fields.push(grid(input(p, "keywords", msg("keywords"), { area: 3, convert: lines }),
          input(p, "regex", msg("regex")), input(p, "source_var", msg("sourceVar"))), check(p, "ignore_case", msg("ignoreCase")));
        break;
      case "delay":
        fields.push(number(p, p.delay_seconds != null && p.seconds == null ? "delay_seconds" : "seconds", msg("waitSeconds"), 0, { step: "any" }));
        break;
      case "schedule_next": {
        const unit = String(p.from_var_unit || "").trim().toLowerCase();
        const minutes = unit ? ["minute", "minutes", "min", "m"].includes(unit)
          : ["true", "1", "yes", "y", "on"].includes(String(p.from_var_minutes).toLowerCase());
        const minuteOffset = p.offset_seconds == null && (p.offset_minutes != null || minutes);
        fields.push(grid(input(p, "trigger_id", msg("targetTimer")), number(p, "delay_seconds", msg("delaySeconds")),
          input(p, "from_var", msg("fromVar")),
          dropdown(msg("varUnit"), { seconds: msg("unitSeconds"), minutes: msg("unitMinutes") },
            minutes ? "minutes" : "seconds", (v) => { p.from_var_unit = v; redraw(); }),
          number(p, minuteOffset ? "offset_minutes" : "offset_seconds", minuteOffset ? msg("offsetMinutes") : msg("offset"), null)));
        break;
      }
      case "random_pick":
        fields.push(input(p, "choices", msg("choices"), { area: 3, convert: lines, required: true }),
          grid(input(p, "var", msg("optionalResult")), target(p)));
        break;
      case "store_state": fields.push(input(p, "keys", msg("varNames"), { convert: parts })); break;
      case "load_state": fields.push(note(msg("loadHint"))); break;
      default: fields.push(input(item, "handler", msg("handlerName"), { required: true }),
        json(item, "params", msg("params")));
    }
    return el("div", { className: "rule-step" },
      dropdown(msg("actionNumber", index + 1), actions, name, (v) => {
        item.handler = v === "custom" ? "" : v;
        item.params = {};
        redraw();
      }), ...fields, moveActions(list, index, msg("removeAction")));
  }

  function ruleBody(rule) {
    const filters = rule.filters;
    const triggerTypes = new Set(rule.triggers.map((item) => item.type));
    const messages = triggerTypes.has("message");
    return [
      row(el("h4", {}, msg("when")), check(rule, "enabled", msg("enableRule"), true)),
      ...rule.triggers.map(trigger),
      button(msg("addTrigger"), () => { rule.triggers.push({ type: "message", params: {} }); redraw(); }),
      messages ? row(el("h4", {}, msg("whatMessages")),
        button(filters ? msg("removeFilter") : msg("addFilter"), () => {
          rule.filters = filters ? null : { text_rule: "contains", ignore_case: true };
          redraw();
        })) : null,
      messages && !filters ? note(msg("noFilter")) : null,
      messages && filters ? matching(filters, "text_rule", "text_value") : null,
      messages && filters ? advanced(msg("moreFilters"),
        filters.chat_id || filters.chat_ids?.length || filters.from_user_ids?.length || filters.ignore_sender_chat,
        grid(target(filters), input(filters, "chat_ids", msg("moreChats"), { convert: toIds }),
          senders(filters, rule.triggers[0]?.params), check(filters, "ignore_sender_chat", msg("ignoreSenderChat")))) : null,
      el("h4", {}, msg("actionOrder")),
      ...rule.handlers.map((item, index, list) => handler(item, index, list, triggerTypes)),
      button(msg("addAction"), () => { rule.handlers.push({ handler: "send_text", params: {} }); redraw(); }),
      advanced(msg("ruleOptions"), !rule.id || Object.keys(rule.vars ?? {}).length,
        input(rule, "id", msg("ruleId"), { required: true }),
        note(msg("ruleIdHelp")),
        json(rule, "vars", msg("initialVars"))),
    ];
  }

  function ruleCard(rule, index) {
    const label = automation ? msg("rule") : msg("monitorItem");
    const detail = el("details", { className: "rule-card" },
      el("summary"),
      el("div", { className: "rule-stack" }, ...(automation ? ruleBody(rule) : monitor(rule)),
        moveActions(rules, index, automation ? msg("removeRule") : msg("removeMonitor"))));
    detail.oninput = () => {
      const name = automation ? rule.id || msg("unnamedRule") : rule.chat_id || msg("noChat");
      setText($("summary", detail), msg("ruleSummary", label, index + 1, name, rule.enabled === false ? msg("disabledSuffix") : ""));
      if (automation) {
        detail.querySelectorAll("[data-send-target]").forEach((input) => {
          const scope = input.dataset.sendTarget;
          input.required = rule.triggers.some((t) =>
            (!scope || scope === t.type) && t.type !== "message" && !t.params?.chat_id);
        });
      }
    };
    detail.oninput();
    detail.onchange = detail.oninput;
    detail.open = opened.has(rule);
    detail.ontoggle = () => { if (detail.open) opened.add(rule); else opened.delete(rule); };
    return detail;
  }

  function append(rule, example = false) {
    rules.push(rule);
    opened.add(rule);
    redraw();
    const card = $(".rule-card:last-of-type", root);
    if (example) return revealExample(card);
    const target = $(".chat-id, .rule-chat:required, input[name='source-chat']", card);
    if (target) target.focus();
    else card.scrollIntoView({ block: "start" });
  }

  function add() {
    let serial = rules.length + 1;
    while (rules.some((item) => item.id === "rule_" + serial)) serial++;
    append(automation ? {
      id: "rule_" + serial, enabled: true,
      triggers: [{ type: "message", params: {} }],
      filters: { text_rule: "contains", text_value: "", ignore_case: true },
      handlers: [{ handler: "send_text", params: { text: "" } }],
    } : monitorItem());
  }

  function draw() {
    root.replaceChildren(row(el("h3", { className: "section-title" }, automation ? msg("automationRules") : msg("messageMonitor")),
      button(automation ? msg("addRule") : msg("addMonitor"), add)),
      ...rules.map(ruleCard));
    if (!rules.length) {
      root.prepend(examples(ruleExamples(automation), (name, value) => {
        suggestName(name);
        append(value, true);
      }));
      root.append(note(automation ? msg("combineHelp")
        : msg("monitorHelp")));
    }
  }
  draw();
}
