import { $, element as el, field } from "./ui.js";
import { advanced, examples, revealExample, scheduleFields } from "./config-fields.js";

const matches = { contains: "包含", exact: "完全相同", regex: "正则表达式", all: "全部消息" };
const triggers = { message: "收到或编辑消息", timer: "定时", startup: "任务启动" };
export const actions = {
  send_text: "发送文本", reply_text: "回复消息", ai_reply: "AI 回复", forward: "转发原消息",
  external_forward: "转发到 HTTP / UDP", server_chan: "Server 酱推送", extract_regex: "正则提取",
  blacklist_filter: "黑名单拦截", delay: "等待", schedule_next: "安排下次触发",
  random_pick: "随机选择", store_state: "保存变量", load_state: "读取变量", custom: "自定义 handler",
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
    { name: "关键词回复", description: "有人问营业时间时自动回复",
      value: { ...monitorItem(), rule_value: "营业时间", default_send_text: "每天 9:00 到 18:00。" } },
    { name: "AI 答疑", description: "遇到提问时调用大模型",
      value: { ...monitorItem(), rule_value: "请问", ai_reply: true,
        ai_prompt: "用简短的中文回答问题。如果不确定，请建议对方联系管理员。" } },
    { name: "报名通知", description: "通过 Server 酱推送报名消息",
      value: { ...monitorItem(), rule_value: "报名", push_via_server_chan: true } },
  ];
  return [
    { name: "工作日提醒", description: "周一至周五 09:00 发消息",
      value: { id: "weekday", triggers: [{ type: "timer", params: { cron: "0 9 * * 1-5" } }],
        handlers: [{ handler: "send_text", params: { text: "早上好，记得查看今天的安排。" } }] } },
    { name: "关键词转发", description: "把含“通知”的消息转给另一处",
      value: { id: "forward", triggers: [{ type: "message", params: { chat_id: "" } }],
        filters: { text_rule: "contains", text_value: "通知", ignore_case: true },
        handlers: [{ handler: "forward", params: {} }] } },
    { name: "启动提醒", description: "每次启动或恢复时发一条消息",
      value: { id: "startup", triggers: [{ type: "startup", params: {} }],
        handlers: [{ handler: "send_text", params: { text: "自动化任务已启动。" } }] } },
  ];
}

export function renderRules(root, kind, config, { changed, chooseChat, chooseMembers, suggestName, timezone, previewCron }) {
  const automation = kind === "automation";
  const rules = automation ? config.rules : config.match_cfgs;
  if (!Array.isArray(rules)) throw new Error(automation ? "请检查 rules 列表" : "请检查 match_cfgs 列表");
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
      min, step, className: className || "", autocomplete: "off",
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
    if (typeof raw === "string") control.setCustomValidity("请填写有效的 JSON 对象");
    control.oninput = () => {
      try {
        const value = JSON.parse(control.value || "{}");
        if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("需填写 JSON 对象");
        model[key] = value;
        control.setCustomValidity("");
      } catch (error) {
        // 暂存还未写完的内容，添加其他动作时不会清掉输入。
        model[key] = control.value;
        control.setCustomValidity(error.message);
      }
      edited();
    };
    return field(label, control);
  }

  function target(model, key = "chat_id", label = "对话 ID 或 @用户名", required = false) {
    const control = input(model, key, label, { required, convert: idValue,
      className: automation ? "rule-chat" : "chat-id", placeholder: "数字 ID 或 @用户名" });
    return el("div", { className: "inline-field" }, control, button("选对话", () => {
      chooseChat((chat) => {
        model[key] = chat.chat_id;
        $("input", control).value = chat.chat_id;
        $("input", control).dispatchEvent(new Event("input", { bubbles: true }));
      });
    }));
  }

  function senders(model, source) {
    const control = input(model, "from_user_ids", "发送者 ID、@用户名或 me", {
      placeholder: "逗号分隔，留空匹配所有人", convert: toIds,
    });
    return el("div", { className: "inline-field" }, control, button("选成员", () => {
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
    return row(index ? button("上移", () => move(-1)) : null,
      index < list.length - 1 ? button("下移", () => move(1)) : null,
      button("移除" + label, () => { list.splice(index, 1); redraw(); }));
  }

  function matching(model, key, valueKey) {
    const rule = model[key] || (automation ? "all" : "exact");
    return grid(dropdown("匹配方式", matches, rule, (v) => { model[key] = v; redraw(); }),
      rule === "all" ? null : input(model, valueKey, "匹配内容", {
        required: true, placeholder: rule === "regex" ? "例如 编号 (\\d+)" : "例如 营业时间",
      }),
      rule === "all" ? null : check(model, "ignore_case", "忽略大小写", true));
  }

  function forwards(model, key) {
    const items = model[key] || [];
    return el("div", { className: "rule-stack" },
      items.map((item, i) => el("div", { className: "rule-step" },
        row(el("strong", {}, item.type.toUpperCase()), button("移除目标", () => { items.splice(i, 1); redraw(); })),
        item.type === "http"
          ? grid(input(item, "url", "POST 地址", { type: "url", required: true }), json(item, "headers", "请求头（JSON）"))
          : grid(input(item, "host", "主机", { required: true }), number(item, "port", "端口", 1, { required: true })))),
      row(["http", "udp"].map((type) => button("＋ " + type.toUpperCase() + " 转发", () => {
        (model[key] ??= []).push({ type });
        redraw();
      }))));
  }

  function monitor(rule) {
    return [
      el("h4", {}, "收到什么消息"),
      grid(target(rule, "chat_id", "监听对话", true), senders(rule)),
      matching(rule, "rule", "rule_value"),
      check(rule, "always_ignore_me", "忽略自己发送的消息"),
      el("h4", {}, "匹配后做什么"),
      rule.ai_reply
        ? note("AI 回复优先于默认回复和模板。先在「设置 → 大模型」配置模型。")
        : input(rule, "default_send_text", "默认回复（留空不发）", {
          area: 2, placeholder: "例如 每天 9:00 到 18:00。默认发送到原对话。",
        }),
      advanced("其他回复选项 · 指定对话、模板与 AI",
        rule.forward_to_chat_id || rule.delete_after != null || rule.send_text_search_regex || rule.send_text_template || rule.ai_reply,
        grid(target(rule, "forward_to_chat_id", "回复到其他对话（可选）"),
          number(rule, "delete_after", "发送后删除（秒）")),
        grid(input(rule, "send_text_search_regex", "正则提取（可选）", { placeholder: "例如 编号 (\\d+)" }),
          input(rule, "send_text_template", "回复模板（可选）", { placeholder: "例如 收到 {group1}，原文 {text}" })),
        check(rule, "ai_reply", "使用 AI 回复", false, true),
        rule.ai_reply ? input(rule, "ai_prompt", "AI 提示词", { area: 3, required: true }) : null),
      advanced("外部转发与推送通知", rule.external_forwards?.length || rule.push_via_server_chan,
        forwards(rule, "external_forwards"),
        check(rule, "push_via_server_chan", "通过 Server 酱推送", false, true),
        rule.push_via_server_chan ? input(rule, "server_chan_send_key", "SendKey（留空使用环境变量）",
          { type: "password", placeholder: "服务端可通过 SERVER_CHAN_SEND_KEY 提供" }) : null),
    ];
  }

  function trigger(item, index, list) {
    const p = item.params ??= {};
    const type = item.type;
    const options = [input(item, "id", "触发器 ID（可选）")];
    let source, sourceHint;
    let active = item.id;
    if (type === "message") {
      // 空字符串表示示例尚未选来源。已有配置省略 chat_id 时仍支持不限对话。
      source = target(p, "chat_id", "监听对话", p.chat_id != null);
      const other = input(p, "chat_ids", "其他对话（逗号分隔）", { convert: toIds });
      const chat = $("input", source);
      sourceHint = row();
      function updateScope() {
        const scoped = p.chat_id != null && !p.chat_ids?.length;
        chat.required = scoped;
        sourceHint.replaceChildren(scoped
          ? note("选择消息来源，可在下方添加更多对话。")
          : note("不指定来源时监听所有对话，仍需满足下方过滤条件。"));
        if (scoped) sourceHint.append(button("不限来源对话", () => { delete p.chat_id; redraw(); }));
      }
      source.oninput = other.oninput = updateScope;
      updateScope();
      options.push(other, senders(p),
        number(p, "reply_to_message_id", "指定被回复的消息 ID", 1), check(p, "reply_to_me", "仅当回复我时"));
      active ||= p.chat_ids?.length || p.from_user_ids?.length || p.reply_to_message_id || p.reply_to_me;
    } else {
      options.push(target(p, "chat_id", "各动作的默认对话"));
      if (type === "timer") options.push(number(p, "random_seconds", "随机延迟（秒）", 0, { initial: 0 }));
      active ||= p.chat_id || p.random_seconds;
    }
    return el("div", { className: "rule-step" },
      grid(dropdown("触发方式", triggers, type, (v) => {
        item.type = v;
        item.params = { chat_id: p.chat_id };
        if (v === "timer") item.params.cron = "0 9 * * *";
        redraw();
      }), source),
      type === "timer" ? scheduleFields(p, { timezone, changed: edited, previewCron }) : null,
      type === "startup" ? note("每次任务启动或恢复时都会执行，包括服务重启后自动恢复。") : null,
      sourceHint,
      advanced(type === "message" ? "发送者、其他对话与回复条件" : "默认对话与触发器选项", active, grid(...options)),
      moveActions(list, index, "触发器"));
  }

  function handler(item, index, list, messageOnly) {
    const p = item.params ??= {};
    const name = Object.hasOwn(actions, item.handler) ? item.handler : "custom";
    const fields = [];
    switch (name) {
      case "send_text": case "reply_text": case "ai_reply": {
        if (name === "ai_reply") {
          fields.push(input(p, "prompt", "提示词", { area: 2, required: true }),
            grid(input(p, "input", "自定义输入"), number(p, "recent_limit", "最近消息数"),
              input(p, "store_var", "结果变量（设置后不发送）")));
        } else {
          fields.push(input(p, "text", "文本或模板", { area: 2, required: true, placeholder: "可引用 {message.text} 或 {变量名}" }));
        }
        const dest = target(p, "chat_id", messageOnly ? "目标对话（默认当前）" : "目标对话");
        if (!messageOnly) {
          if (name === "send_text") $("input", dest).dataset.sendTarget = "";
          fields.push(dest);
        }
        fields.push(advanced(messageOnly ? "发送到其他对话、自动删除与回复" : "自动删除与回复",
          messageOnly && p.chat_id || p.delete_after != null || p.reply_to_message_id,
          grid(messageOnly ? dest : null, number(p, "delete_after", "发送后删除（秒）"),
            number(p, "reply_to_message_id", "回复消息 ID", 1))));
        break;
      }
      case "forward":
        fields.push(target(p, p.to_chat_id && !p.chat_id ? "to_chat_id" : "chat_id", "转发目标", true));
        break;
      case "external_forward": fields.push(forwards(p, "targets")); break;
      case "server_chan":
        fields.push(grid(input(p, "title", "标题"), input(p, "send_key", "SendKey（可选）", { type: "password" })),
          input(p, "body", "通知内容（默认消息正文）", { area: 2 }));
        break;
      case "extract_regex":
        fields.push(grid(input(p, p.regex && !p.pattern ? "regex" : "pattern", "正则表达式", { required: true }),
          input(p, "group", "分组（序号或名称）", { convert: idValue, placeholder: "1" }),
          input(p, "var", "写入变量名")), check(p, "ignore_case", "忽略大小写", true));
        break;
      case "blacklist_filter":
        fields.push(grid(input(p, "keywords", "关键词（每行一个）", { area: 3, convert: lines }),
          input(p, "regex", "正则表达式"), input(p, "source_var", "来源变量")), check(p, "ignore_case", "忽略大小写"));
        break;
      case "delay":
        fields.push(number(p, p.delay_seconds != null && p.seconds == null ? "delay_seconds" : "seconds", "等待秒数", 0, { step: "any" }));
        break;
      case "schedule_next":
        fields.push(grid(input(p, "trigger_id", "目标定时触发器 ID"), number(p, "delay_seconds", "延迟（秒）"),
          input(p, "from_var", "从变量读取延迟"), number(p, "offset_seconds", "额外偏移（秒）", null)));
        break;
      case "random_pick":
        fields.push(input(p, "choices", "选项（每行一项）", { area: 3, convert: lines, required: true }),
          grid(input(p, "var", "结果变量（可选）"), target(p)));
        break;
      case "store_state": fields.push(input(p, "keys", "变量名（逗号分隔）", { convert: parts })); break;
      case "load_state": fields.push(note("读取保存的变量，供后续动作使用。")); break;
      default: fields.push(input(item, "handler", "自定义 handler 名称", { required: true }),
        json(item, "params", "参数（JSON）"));
    }
    return el("div", { className: "rule-step" },
      dropdown("动作 " + (index + 1), actions, name, (v) => {
        item.handler = v === "custom" ? "" : v;
        item.params = {};
        redraw();
      }), ...fields, moveActions(list, index, "动作"));
  }

  function ruleBody(rule) {
    const filters = rule.filters;
    const messages = rule.triggers.some((item) => item.type === "message");
    const messageOnly = rule.triggers.every((item) => item.type === "message");
    return [
      row(el("h4", {}, "什么时候触发"), check(rule, "enabled", "启用规则", true)),
      ...rule.triggers.map(trigger),
      button("＋ 添加触发器", () => { rule.triggers.push({ type: "message", params: {} }); redraw(); }),
      messages ? row(el("h4", {}, "匹配什么消息"),
        button(filters ? "移除过滤条件" : "＋ 添加过滤条件", () => {
          rule.filters = filters ? null : { text_rule: "contains", ignore_case: true };
          redraw();
        })) : null,
      messages && !filters ? note("收到符合触发条件的消息就执行动作。") : null,
      messages && filters ? matching(filters, "text_rule", "text_value") : null,
      messages && filters ? advanced("进一步限制对话和发送者",
        filters.chat_id || filters.chat_ids?.length || filters.from_user_ids?.length,
        grid(target(filters), input(filters, "chat_ids", "其他对话（逗号分隔）", { convert: toIds }),
          senders(filters, rule.triggers[0]?.params))) : null,
      el("h4", {}, "按顺序执行哪些动作"),
      ...rule.handlers.map((item, index, list) => handler(item, index, list, messageOnly)),
      button("＋ 添加动作", () => { rule.handlers.push({ handler: "send_text", params: {} }); redraw(); }),
      advanced("规则 ID 与初始变量", !rule.id || Object.keys(rule.vars ?? {}).length,
        input(rule, "id", "规则 ID", { required: true }),
        note("同一配置内用不同的 ID 区分规则。修改后将使用新的触发记录和变量。"),
        json(rule, "vars", "初始变量（JSON）")),
    ];
  }

  function ruleCard(rule, index) {
    const label = automation ? "规则" : "监控项";
    const detail = el("details", { className: "rule-card" },
      el("summary"),
      el("div", { className: "rule-stack" }, ...(automation ? ruleBody(rule) : monitor(rule)),
        moveActions(rules, index, label)));
    detail.oninput = () => {
      const name = automation ? rule.id || "未命名规则" : rule.chat_id || "未选择对话";
      $("summary", detail).textContent = label + " " + (index + 1) + " · " + name + (rule.enabled === false ? "（已停用）" : "");
      if (automation) {
        const needsTarget = rule.triggers.some((t) => t.type !== "message" && !t.params?.chat_id);
        detail.querySelectorAll("[data-send-target]").forEach((input) => { input.required = needsTarget; });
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
    const target = $(".chat-id, .rule-chat:required, input[aria-label='监听对话']", card);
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
    root.replaceChildren(row(el("h3", { className: "section-title" }, automation ? "自动化规则" : "消息监控"),
      button(automation ? "＋ 添加规则" : "＋ 添加监控项", add)),
      ...rules.map(ruleCard));
    if (!rules.length) {
      root.prepend(examples(ruleExamples(automation), (name, value) => {
        suggestName(name);
        append(value, true);
      }));
      root.append(note(automation ? "可以组合多个触发条件和动作，也可以导入已有配置。"
        : "每个监控项监听一个对话。可用「模拟消息」检查匹配和回复，不会发送消息。"));
    }
  }
  draw();
}
