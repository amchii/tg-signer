import { $, element as el, field } from "./ui.js";

const matches = { contains: "包含", exact: "完全相同", regex: "正则表达式", all: "全部消息" };
const triggers = { message: "收到或编辑消息", timer: "定时", startup: "任务启动" };
const actions = {
  send_text: "发送文本", reply_text: "回复消息", ai_reply: "AI 回复", forward: "转发原消息",
  external_forward: "转发到 HTTP / UDP", server_chan: "Server 酱推送", extract_regex: "正则提取",
  blacklist_filter: "黑名单拦截", delay: "等待", schedule_next: "安排下次触发",
  random_pick: "随机选择", store_state: "保存变量", load_state: "读取变量", custom: "自定义 handler",
};

const row = (...children) => el("div", { className: "control-row" }, ...children);
const grid = (...children) => el("div", { className: "rule-grid" }, ...children);
const note = (text) => el("small", { className: "hint" }, text);
const button = (text, onClick, disabled = false) =>
  el("button", { type: "button", className: "text-button", onClick, disabled }, text);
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

export function renderRules(root, kind, config, { changed, chooseChat, chooseMembers, previewCron }) {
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
    const { area, convert, placeholder, type = "text", required, min, step, initial } = options;
    const value = model[key] ?? initial ?? "";
    const control = el(area ? "textarea" : "input", {
      type: area ? null : type, rows: area, placeholder, required: required || null,
      min, step, autocomplete: "off",
    });
    control.value = Array.isArray(value) ? value.join(area ? "\n" : ", ") : value;
    control.oninput = () => {
      const raw = control.value;
      if (!raw && !required) delete model[key];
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
    const control = input(model, key, label, { required, convert: idValue });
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
    return row(button("上移", () => move(-1), index === 0),
      button("下移", () => move(1), index === list.length - 1),
      button("移除" + label, () => { list.splice(index, 1); redraw(); }));
  }

  function matching(model, key, valueKey) {
    const rule = model[key] || (automation ? "all" : "exact");
    return grid(dropdown("匹配方式", matches, rule, (v) => { model[key] = v; redraw(); }),
      rule === "all" ? null : input(model, valueKey, "匹配内容", { required: true }),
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
      grid(target(rule, "chat_id", "监听对话", true), senders(rule)),
      matching(rule, "rule", "rule_value"),
      check(rule, "always_ignore_me", "忽略自己发送的消息"),
      el("h4", {}, "自动回复"),
      grid(input(rule, "default_send_text", "默认回复（留空不发）", { area: 2 }),
        target(rule, "forward_to_chat_id", "回复到其他对话（可选）"),
        number(rule, "delete_after", "发送后删除（秒）")),
      grid(input(rule, "send_text_search_regex", "正则提取（可选）", { placeholder: "例如 编号 (\\d+)" }),
        input(rule, "send_text_template", "回复模板（可选）", { placeholder: "例如 收到 {group1}，原文 {text}" })),
      check(rule, "ai_reply", "使用 AI 回复", false, true),
      rule.ai_reply ? input(rule, "ai_prompt", "AI 提示词", { area: 3, required: true }) : null,
      el("h4", {}, "转发和通知"),
      forwards(rule, "external_forwards"),
      check(rule, "push_via_server_chan", "通过 Server 酱推送", false, true),
      rule.push_via_server_chan ? input(rule, "server_chan_send_key", "SendKey（留空使用环境变量）", { type: "password" }) : null,
    ];
  }

  function trigger(item, index, list) {
    const p = item.params ??= {};
    const type = item.type;
    const fields = [target(p)];
    if (type === "message") {
      fields.push(input(p, "chat_ids", "其他对话（逗号分隔）", { convert: toIds }), senders(p),
        number(p, "reply_to_message_id", "指定被回复的消息 ID", 1), check(p, "reply_to_me", "仅当回复我时"));
    } else if (type === "timer") {
      fields.push(input(p, "cron", "Cron 表达式", { placeholder: "0 9 * * *" }),
        number(p, "interval_seconds", "固定间隔（秒）", 1),
        number(p, "random_seconds", "随机延迟（秒）", 0, { initial: 0 }));
    }
    return el("div", { className: "rule-step" },
      grid(dropdown("触发方式", triggers, type, (v) => {
        item.type = v;
        item.params = { chat_id: p.chat_id };
        redraw();
      }), input(item, "id", "触发器 ID（可选）")),
      grid(...fields),
      type === "timer" ? row(note("优先使用 Cron。两项留空时可由“安排下次触发”设置。"),
        button("预览时间", () => previewCron(p.cron))) : null,
      type === "message" ? note("对话留空将监听所有对话，建议限定对话或发送者。") : null,
      moveActions(list, index, "触发器"));
  }

  function handler(item, index, list) {
    const p = item.params ??= {};
    const name = Object.hasOwn(actions, item.handler) ? item.handler : "custom";
    const fields = [];
    switch (name) {
      case "send_text": case "reply_text": case "ai_reply":
        if (name === "ai_reply") {
          fields.push(input(p, "prompt", "提示词", { area: 2, required: true }),
            grid(input(p, "input", "自定义输入"), number(p, "recent_limit", "最近消息数"),
              input(p, "store_var", "结果变量（设置后不发送）")));
        } else {
          fields.push(input(p, "text", "文本或模板", { area: 2, required: true, placeholder: "可引用 {message.text} 或 {变量名}" }));
        }
        fields.push(grid(target(p, "chat_id", "目标对话（默认当前）"), number(p, "delete_after", "发送后删除（秒）"),
          number(p, "reply_to_message_id", "回复消息 ID", 1)));
        break;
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
    return [
      grid(input(rule, "id", "规则 ID", { required: true }), check(rule, "enabled", "启用规则", true)),
      el("h4", {}, "触发器"),
      ...rule.triggers.map(trigger),
      button("＋ 添加触发器", () => { rule.triggers.push({ type: "message", params: {} }); redraw(); }),
      row(el("h4", {}, "消息过滤"),
        button(filters ? "移除过滤条件" : "＋ 添加过滤条件", () => {
          rule.filters = filters ? null : { text_rule: "contains", ignore_case: true };
          redraw();
        })),
      filters ? matching(filters, "text_rule", "text_value") : note("消息命中触发器后直接执行动作。"),
      filters ? grid(target(filters), input(filters, "chat_ids", "其他对话（逗号分隔）", { convert: toIds }),
        senders(filters, rule.triggers[0]?.params)) : null,
      el("h4", {}, "按顺序执行"),
      ...rule.handlers.map(handler),
      button("＋ 添加动作", () => { rule.handlers.push({ handler: "send_text", params: {} }); redraw(); }),
      json(rule, "vars", "初始变量（JSON）"),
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
    };
    detail.oninput();
    detail.onchange = detail.oninput;
    detail.open = opened.has(rule);
    detail.ontoggle = () => { if (detail.open) opened.add(rule); else opened.delete(rule); };
    return detail;
  }

  function add() {
    let serial = rules.length + 1;
    while (rules.some((item) => item.id === "rule_" + serial)) serial++;
    const rule = automation ? {
      id: "rule_" + serial, enabled: true,
      triggers: [{ type: "message", params: {} }],
      filters: { text_rule: "contains", text_value: "", ignore_case: true },
      handlers: [{ handler: "send_text", params: { text: "" } }],
    } : { chat_id: "", rule: "contains", rule_value: "", ignore_case: true, always_ignore_me: true };
    rules.push(rule);
    opened.add(rule);
    redraw();
    $(".rule-card:last-of-type", root)?.scrollIntoView({ block: "nearest" });
  }

  function draw() {
    root.replaceChildren(row(el("strong", {}, automation ? "自动化规则" : "消息监控"),
      button(automation ? "＋ 添加规则" : "＋ 添加监控项", add)),
      ...rules.map(ruleCard));
    if (!rules.length) root.append(note(automation ? "添加一条规则，设置触发条件和动作。也可导入已有配置。" : "添加监控项，选择监听对话和消息匹配方式。"));
  }
  draw();
}
