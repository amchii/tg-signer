import { element as el } from "./ui.js";
import { scheduleLabel } from "./config-fields.js";
import { actions } from "./rule-form.js";

function quote(text) {
  if (!text) return "（待填写）";
  const value = String(text).trim().replace(/\s+/g, " ");
  return "“" + value.slice(0, 36) + (value.length > 36 ? "…" : "") + "”";
}

function randomDelay(seconds) {
  return seconds ? "，随机延迟 0–" + seconds + " 秒" : "";
}

function deletion(seconds) {
  if (seconds == null) return "";
  return seconds ? "（" + seconds + " 秒后删除）" : "（立即删除）";
}

function signAction(item, deleteAfter) {
  switch (item.action) {
    case 1: return "发送" + quote(item.text) + deletion(deleteAfter);
    case 2: return "发送 " + item.dice + deletion(deleteAfter);
    case 3: return "点击含" + quote(item.text) + "的按钮";
    case 4: return "用 AI 看图选择";
    case 5: return "用 AI 回答计算题";
  }
}

function matchLabel(type, value) {
  switch (type) {
    case "contains": return "包含" + quote(value);
    case "exact": return "等于" + quote(value);
    case "regex": return "符合正则 " + quote(value);
    default: return "任意消息";
  }
}

function monitorLabel(item) {
  const results = [];
  const dest = (item.forward_to_chat_id ? "至 " + item.forward_to_chat_id : "") + deletion(item.delete_after);
  if (item.ai_reply) results.push("AI 回复" + dest);
  else if (item.send_text_search_regex || item.send_text_template) results.push("按提取或模板规则回复" + dest);
  else if (item.default_send_text) results.push("回复" + quote(item.default_send_text) + dest);
  if (item.external_forwards?.length) results.push("转发到外部服务");
  if (item.push_via_server_chan) results.push("Server 酱推送");
  const source = [item.chat_id || "待选择对话", item.from_user_ids?.join("、")].filter(Boolean).join(" · ");
  return [source, matchLabel(item.rule || "exact", item.rule_value),
    results.join("、") || "只匹配，不回复或推送"].join(" → ");
}

function scope(model) {
  return [model?.chat_id, ...(model?.chat_ids || [])].filter(Boolean).join("、");
}

function triggerLabel({ type, params }, filters) {
  const context = params.chat_id ? " · 默认对话 " + params.chat_id : "";
  if (type === "startup") return "启动或恢复时" + context;
  if (type === "timer") {
    const period = params.cron ? scheduleLabel(params.cron)
      : params.interval_seconds ? "每 " + params.interval_seconds + " 秒" : "由动作安排时间";
    return period + randomDelay(params.random_seconds) + context;
  }
  const chats = [scope(params), scope(filters)].filter(Boolean).join(" 且 ")
    || (params.chat_id === "" ? "待选择来源" : "所有对话");
  const match = matchLabel(filters?.text_rule, filters?.text_value);
  const sender = [params.from_user_ids, filters?.from_user_ids].map((ids) => ids?.join("、")).filter(Boolean).join(" 且 ");
  return [chats, sender && "发送者 " + sender, params.reply_to_me && "回复我", match].filter(Boolean).join(" · ");
}

function ruleLabel(rule) {
  if (rule.enabled === false) return rule.id + " 已停用";
  const when = rule.triggers.map((t) => triggerLabel(t, rule.filters)).join(" 或 ");
  const steps = rule.handlers.map(({ handler, params }) => {
    const target = params?.chat_id || params?.to_chat_id;
    if (handler === "forward") return "转发到 " + (target || "（待选择）");
    if (handler === "send_text" || handler === "reply_text") {
      const text = handler === "send_text" ? "发送" : "回复";
      return (target ? "向 " + target + " " : "") + text + quote(params?.text) + deletion(params?.delete_after);
    }
    if (handler === "ai_reply" && params?.store_var) return "把 AI 结果存入变量";
    return actions[handler] || handler || "未命名动作";
  });
  return [when || "没有触发器", steps.join(" → ") || "没有动作"].join(" → ");
}

// 仅摘要展示常用字段，不输出提示词、请求头、密钥或自定义参数。
export function renderReview(target, kind, config, { oneShot, ai } = {}) {
  let lines, needsAI;
  const header = el("strong", {}, "执行预览");
  if (kind === "signer") {
    if (!oneShot) header.textContent += " · " + scheduleLabel(config.sign_at, true) + randomDelay(config.random_seconds);
    needsAI = config.chats.some((c) => c.actions.some((a) => a.action === 4 || a.action === 5));
    lines = config.chats.map((chat) => {
      const title = [chat.name, chat.chat_id, chat.message_thread_id && "话题 " + chat.message_thread_id].filter(Boolean);
      const steps = chat.actions.map((action) => signAction(action, chat.delete_after));
      return [title.join(" · ") || "待选择对话", steps.join(" → ") || "待添加动作"].join(" → ");
    });
  } else if (kind === "monitor") {
    lines = config.match_cfgs.map(monitorLabel);
    needsAI = config.match_cfgs.some((item) => item.ai_reply);
  } else {
    lines = config.rules.map(ruleLabel);
    needsAI = config.rules.some((r) => r.enabled !== false && r.handlers.some((h) => h.handler === "ai_reply"));
  }
  target.replaceChildren(header, ...lines.map((text) => el("p", {}, text)));
  if (needsAI && ai?.configured === false) {
    target.append(el("p", { className: "review-warning" }, "服务端还没有 AI 密钥。请先保存草稿，再到「设置 → 大模型」配置。"));
  }
  target.hidden = !lines.length;
}
