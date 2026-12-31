import { msg, t, localized } from "./i18n.js";
import { element as el } from "./ui.js";
import { scheduleLabel } from "./config-fields.js";
import { actions } from "./rule-form.js";

function quote(text) {
  if (!text) return t("pending");
  const value = String(text).trim().replace(/\s+/g, " ");
  return "“" + value.slice(0, 36) + (value.length > 36 ? "…" : "") + "”";
}

function randomDelay(seconds) {
  return seconds ? t("delayPreview", seconds) : "";
}

function deletion(seconds) {
  if (seconds == null) return "";
  return seconds ? t("deletePreview", seconds) : t("immediateDelete");
}

function signAction(item, deleteAfter) {
  switch (item.action) {
    case 1: return t("sendPreview", quote(item.text)) + deletion(deleteAfter);
    case 2: return t("dicePreview", item.dice) + deletion(deleteAfter);
    case 3: return t("buttonPreview", quote(item.text));
    case 4: return t("imagePreview");
    case 5: return t("mathPreview");
  }
}

function matchLabel(type, value) {
  switch (type) {
    case "contains": return t("containsPreview", quote(value));
    case "exact": return t("exactPreview", quote(value));
    case "regex": return t("regexPreview", quote(value));
    default: return t("anyMessage");
  }
}

function monitorLabel(item) {
  const results = [];
  const dest = (item.forward_to_chat_id ? t("replyTo", item.forward_to_chat_id) : "") + deletion(item.delete_after);
  if (item.ai_reply) results.push(t("aiReply") + dest);
  else if (item.send_text_search_regex || item.send_text_template) results.push(t("templatePreview") + dest);
  else if (item.default_send_text) results.push(t("replyPreview", quote(item.default_send_text)) + dest);
  if (results.length && item.reply_to_message) {
    const source = String(item.chat_id || "").trim().toLowerCase();
    const target = String(item.forward_to_chat_id || source).trim().toLowerCase();
    if (source === target) results.push(t("replyInSource"));
    else if (source && source.startsWith("@") !== target.startsWith("@")) results.push(t("replyTargetUnknown"));
  }
  if (item.external_forwards?.length) results.push(t("externalPreview"));
  if (item.push_via_server_chan) results.push(t("serverChanPush"));
  const source = [item.chat_id || t("pendingChat"), item.from_user_ids?.join(t("listSeparator")),
    item.ignore_sender_chat && t("ignoreSenderChat")].filter(Boolean).join(" · ");
  return [source, matchLabel(item.rule || "exact", item.rule_value),
    results.join(t("listSeparator")) || t("matchOnly")].join(" → ");
}

function scope(model) {
  return [model?.chat_id, ...(model?.chat_ids || [])].filter(Boolean).join(t("listSeparator"));
}

function triggerLabel({ type, params }, filters) {
  const context = params.chat_id ? t("defaultPreview", params.chat_id) : "";
  if (type === "startup") return t("startupPreview") + context;
  if (type === "timer") {
    const period = params.cron ? scheduleLabel(params.cron)
      : params.interval_seconds ? t("intervalPreview", params.interval_seconds) : t("byActionPreview");
    return period + randomDelay(params.random_seconds) + context;
  }
  const chats = [scope(params), scope(filters)].filter(Boolean).join(t("and"))
    || (params.chat_id === "" ? t("pendingSource") : t("allChats"));
  const match = matchLabel(filters?.text_rule, filters?.text_value);
  const sender = [params.from_user_ids, filters?.from_user_ids].map((ids) => ids?.join(t("listSeparator"))).filter(Boolean).join(t("and"));
  return [chats, sender && t("senderPreview", sender),
    (params.ignore_sender_chat || filters?.ignore_sender_chat) && t("ignoreSenderChat"),
    params.reply_to_me && t("replyToSelf"), match].filter(Boolean).join(" · ");
}

function ruleLabel(rule) {
  if (rule.enabled === false) return t("disabledPreview", rule.id);
  function step({ handler, params }) {
    const target = params?.chat_id || params?.to_chat_id;
    if (handler === "forward") return t("forwardPreview", target || t("pendingTarget"));
    if (handler === "send_text" || handler === "reply_text") {
      const text = t(handler === "send_text" ? "sendPreview" : "replyPreview", quote(params?.text));
      return (target ? t("toChat", target, text) : text) + deletion(params?.delete_after);
    }
    if (handler === "ai_reply" && params?.store_var) return t("storePreview");
    return actions[handler] || handler || t("unnamedAction");
  }
  if (rule.triggers.length && rule.handlers.some((item) => item.trigger_type)) {
    return rule.triggers.map((trigger) => {
      const steps = rule.handlers.filter((item) => !item.trigger_type || item.trigger_type === trigger.type);
      return triggerLabel(trigger, rule.filters) + " → " + (steps.map(step).join(" → ") || t("noActions"));
    }).join(" · ");
  }
  const when = rule.triggers.map((trigger) => triggerLabel(trigger, rule.filters)).join(t("or"));
  return [when || t("missingTrigger"), rule.handlers.map(step).join(" → ") || t("missingAction")].join(" → ");
}

// 仅摘要展示常用字段，不输出提示词、请求头、密钥或自定义参数。
export function renderReview(target, kind, config, { oneShot, ai } = {}) {
  let lines, needsAI;
  let header = msg("executionPreview");
  if (kind === "signer") {
    if (!oneShot) header = localized(() =>
      t("executionPreview") + " · " + scheduleLabel(config.sign_at, true) + randomDelay(config.random_seconds));
    needsAI = config.chats.some((c) => c.actions.some((a) => a.action === 4 || a.action === 5));
    lines = config.chats.map((chat) => localized(() => {
      const title = [chat.name, chat.chat_id, chat.message_thread_id && t("topicNumber", chat.message_thread_id)].filter(Boolean);
      const steps = chat.actions.map((action) => signAction(action, chat.delete_after));
      return [title.join(" · ") || t("pendingChat"), steps.join(" → ") || t("pendingAction")].join(" → ");
    }));
  } else if (kind === "monitor") {
    lines = config.match_cfgs.map((item) => localized(() => monitorLabel(item)));
    needsAI = config.match_cfgs.some((item) => item.ai_reply);
  } else {
    lines = config.rules.map((rule) => localized(() => ruleLabel(rule)));
    needsAI = config.rules.some((r) => r.enabled !== false && r.handlers.some((h) => h.handler === "ai_reply"));
  }
  target.replaceChildren(el("strong", {}, header), ...lines.map((text) => el("p", {}, text)));
  if (needsAI && ai?.configured === false) {
    target.append(el("p", { className: "review-warning" }, msg("noAiKey")));
  }
  target.hidden = !lines.length;
}
