const ACTIONS = ["发送普通文本", "发送 Dice 表情", "按文字点击按钮", "看图选择选项", "回复计算题"];
const DICE = ["🎲", "🎯", "🏀", "⚽", "🎳", "🎰"];

function dailyTime(expression) {
  const cron = /^(\d+) (\d+) \* \* \*$/.exec(expression);
  if (cron) return [cron[2], cron[1]].map((n) => n.padStart(2, "0")).join(":");
  return /^\d\d:\d\d(:00)?$/.test(expression) ? expression.slice(0, 5) : "";
}

export function newChat(target = {}) {
  return { chat_id: "", ...target, actions: [{ action: 1, text: "" }], action_interval: 1 };
}

export function renderSignerForm(root, config, { element, changed, pick, previewCron }) {
  const row = (...children) => element("div", { className: "signer-row" }, ...children);
  const button = (text, onClick, disabled = false) => element("button", {
    type: "button", className: "text-button", onClick, disabled,
  }, text);
  function field(label, control) {
    control.setAttribute("aria-label", label);
    return element("label", { className: "field" }, element("span", { className: "select-label" }, label), control);
  }
  function input(model, key, label, attrs = {}) {
    const control = element("input", { ...attrs, value: model[key] ?? "" });
    control.oninput = () => {
      const value = control.value;
      model[key] = control.type === "number" ? (value === "" ? null : Number(value)) : value;
      changed(config);
    };
    return field(label, control);
  }
  function number(model, key, label, attrs = {}) {
    return input(model, key, label, { type: "number", min: 0, required: true, ...attrs });
  }
  function select(options, value, onChange) {
    const control = element("select", {}, options.map(([id, text]) => element("option", { value: id }, text)));
    control.value = value;
    control.onchange = () => onChange(control.value);
    return control;
  }

  function schedule() {
    const time = dailyTime(config.sign_at);
    const value = element("input", { required: true });
    const mode = select([["daily", "每天"], ["cron", "Cron 表达式"]], time ? "daily" : "cron", () => {
      const daily = mode.value === "daily";
      const current = dailyTime(config.sign_at) || "06:00";
      const [hour, minute] = current.split(":");
      value.type = daily ? "time" : "text";
      value.value = daily ? current : `${Number(minute)} ${Number(hour)} * * *`;
      value.oninput();
    });
    value.type = time ? "time" : "text";
    value.placeholder = "0 6 * * *";
    value.value = time || config.sign_at;
    value.oninput = () => {
      config.sign_at = value.value;
      changed(config);
    };
    return element("div", { className: "schedule-fields" },
      field("执行周期", mode), field("签到时间（服务端时区）", value),
      number(config, "random_seconds", "随机延迟（秒）"),
      number(config, "sign_interval", "对话间隔（秒）"));
  }

  function renderAction(chat, action, index, redraw) {
    const steps = chat.actions;
    function move(offset) {
      steps.splice(index, 1);
      steps.splice(index + offset, 0, action);
      redraw();
    }
    const type = select(ACTIONS.map((name, i) => [i + 1, name]), action.action, (value) => {
      const kind = Number(value);
      const next = { action: kind };
      if (kind === 1 || kind === 3) next.text = action.text ?? "";
      if (kind === 2) next.dice = DICE[0];
      if (kind === 4 || kind === 5) next.prompt = action.prompt ?? null;
      steps[index] = next;
      redraw();
    });
    type.setAttribute("aria-label", `动作 ${index + 1}`);
    let detail;
    if (action.action === 1 || action.action === 3) {
      const label = action.action === 1 ? "发送内容" : "按钮文字";
      detail = element("textarea", { rows: 1, placeholder: label, "aria-label": label, required: true });
      detail.value = action.text ?? "";
      detail.oninput = () => { action.text = detail.value; changed(config); };
    } else if (action.action === 2) {
      const dice = [...new Set([...DICE, action.dice])];
      detail = select(dice.map((item) => [item, item]), action.dice, (value) => {
        action.dice = value;
        changed(config);
      });
      detail.setAttribute("aria-label", "Dice 表情");
    } else {
      const image = action.action === 4;
      const prompt = element("textarea", { rows: 2, placeholder: "留空使用默认提示词" });
      prompt.value = action.prompt ?? "";
      prompt.oninput = () => { action.prompt = prompt.value || null; changed(config); };
      detail = field(image ? "图片题提示词（可选）" : "计算题提示词（可选）", prompt);
      detail.append(element("small", {}, image
        ? "需配置支持图片的 AI。程序会自动附加选项序号的输出格式。"
        : "需在服务端配置 AI。程序会自动提供题目和可选答案。"));
    }
    return element("div", { className: "action-row field" },
      type, detail, row(
        button("上移", () => move(-1), index === 0),
        button("下移", () => move(1), index === steps.length - 1),
        button("删除", () => { steps.splice(index, 1); redraw(); }),
      ));
  }

  function renderChat(chat, index) {
    const actions = element("div", { className: "action-list" });
    function drawActions() {
      actions.replaceChildren(...chat.actions.map((action, i) => renderAction(chat, action, i, updateActions)));
    }
    function updateActions() {
      drawActions();
      changed(config);
    }
    drawActions();
    return element("section", { className: "signer-chat" },
      row(element("strong", {}, `对话 ${index + 1}`),
        button("重新选择", () => pick(index)),
        button("移除对话", () => { config.chats.splice(index, 1); redrawChats(); })),
      element("div", { className: "field-row" },
        input(chat, "chat_id", "对话 ID 或 @用户名", { required: true }),
        input(chat, "name", "备注名称")),
      element("div", { className: "chat-options" },
        number(chat, "message_thread_id", "话题 ID", { min: 1, required: null, placeholder: "可选" }),
        number(chat, "delete_after", "发送后删除（秒）", { required: null, placeholder: "留空不删，0 立即删除" }),
        number(chat, "action_interval", "动作间隔（秒）", { step: "any" })),
      actions,
      button("＋ 添加动作", () => {
        chat.actions.push({ action: 1, text: "" });
        updateActions();
      }));
  }

  const chats = element("div", { className: "signer-chats" });
  function redrawChats(dirty = true) {
    chats.replaceChildren(...config.chats.map(renderChat));
    if (!config.chats.length) chats.append(element("p", { className: "toolbar-note" },
      "选择 Telegram 对话或手动添加对话，再为每个对话设置签到动作。"));
    if (dirty) changed(config);
  }
  const header = row(element("strong", {}, "签到目标"),
    element("button", { type: "button", className: "button button-secondary button-small", id: "add-chat", onClick: () => pick() }, "选择对话"),
    button("手动添加", () => { config.chats.push(newChat()); redrawChats(); }));
  redrawChats(false);
  root.replaceChildren(schedule(), row(button("预览未来 5 次签到时间", () => previewCron(config.sign_at, true))), header, chats);
}
