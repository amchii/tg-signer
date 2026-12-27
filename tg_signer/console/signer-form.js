import { $, element as el, field } from "./ui.js";
import { advanced, examples, revealExample, scheduleFields } from "./config-fields.js";

const ACTIONS = ["发送普通文本", "发送 Dice 表情", "按文字点击按钮", "看图选择选项", "回复计算题"];
const DICE = ["🎲", "🎯", "🏀", "⚽", "🎳", "🎰"];
const row = (...children) => el("div", { className: "signer-row" }, ...children);
const button = (text, onClick) => el("button", { type: "button", className: "text-button", onClick }, text);

function newChat(target = {}, actions = [{ action: 1, text: "" }]) {
  return { chat_id: "", ...target, actions, action_interval: 1 };
}

function select(options, value, onChange) {
  const control = el("select", {}, options.map(([id, text]) => el("option", { value: id }, text)));
  control.value = value;
  control.onchange = () => onChange(control.value);
  return control;
}

export function renderSignerForm(root, config, { changed, chooseChat, suggestName, timezone, previewCron }) {
  const edited = () => changed(config);
  function input(model, key, label, attrs = {}) {
    const control = el("input", { ...attrs, value: model[key] ?? "" });
    control.oninput = () => {
      const value = control.value;
      model[key] = control.type === "number" ? (value === "" ? null : Number(value)) : value;
      edited();
    };
    return field(label, control);
  }
  function number(model, key, label, attrs = {}) {
    return input(model, key, label, { type: "number", min: 0, required: true, ...attrs });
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
    let detail;
    if (action.action === 1 || action.action === 3) {
      const send = action.action === 1;
      const text = el("textarea", { rows: 1, required: true,
        placeholder: send ? "按机器人要求填写，如 /checkin" : "填写按钮上的字，如 签到" });
      text.value = action.text ?? "";
      text.oninput = () => { action.text = text.value; edited(); };
      detail = field(send ? "发送内容" : "按钮文字", text);
    } else if (action.action === 2) {
      const dice = [...new Set([...DICE, action.dice])];
      detail = field("Dice 表情", select(dice.map((item) => [item, item]), action.dice, (value) => {
        action.dice = value;
        edited();
      }));
    } else {
      const image = action.action === 4;
      const prompt = el("textarea", { rows: 2, placeholder: "留空使用默认提示词" });
      prompt.value = action.prompt ?? "";
      prompt.oninput = () => { action.prompt = prompt.value || null; edited(); };
      detail = field(image ? "图片题提示词（可选）" : "计算题提示词（可选）", prompt);
      detail.append(el("small", {}, image
        ? "需配置支持图片的 AI。程序会自动附加选项序号的输出格式。"
        : "需在服务端配置 AI。程序会自动提供题目和可选答案。"));
    }
    return el("div", { className: "action-row" },
      field("动作 " + (index + 1), type), detail, row(
        index > 0 ? button("上移", () => move(-1)) : null,
        index < steps.length - 1 ? button("下移", () => move(1)) : null,
        button("移除动作", () => { steps.splice(index, 1); redraw(); }),
      ));
  }

  const chats = el("div", { className: "signer-chats" });

  function pick(chat) {
    chooseChat((target) => {
      if (chat) Object.assign(chat, target);
      else config.chats.push(newChat(target));
      redrawChats(chat || config.chats.at(-1));
    }, {});
  }

  function renderChat(chat, index) {
    const actions = el("div", { className: "action-list" });
    function drawActions() {
      actions.replaceChildren(...chat.actions.map((action, i) => renderAction(chat, action, i, updateActions)));
      if (chat.actions.some((a) => a.action === 3)) {
        actions.append(el("small", { className: "hint" }, "先发指令，再点击机器人回复中包含指定文字的按钮。"));
      }
    }
    function updateActions() {
      drawActions();
      edited();
    }
    drawActions();
    const selectChat = el("button", {
      type: "button", className: "button button-secondary", onClick: () => pick(chat),
    }, chat.chat_id ? "重新选择" : "选择对话");
    return el("section", { className: "signer-chat" },
      row(el("strong", {}, "对话 " + (index + 1)),
        button("移除对话", () => { config.chats.splice(index, 1); redrawChats(); })),
      el("div", { className: "field-row" },
        el("div", { className: "inline-field" },
          input(chat, "chat_id", "对话 ID 或 @用户名", {
            required: true, className: "chat-id", placeholder: "选择对话或输入 @用户名",
          }), selectChat),
        input(chat, "name", "备注名称", { placeholder: "可选，方便自己辨认" })),
      actions,
      el("button", { type: "button", className: "text-button add-action", onClick: () => {
        chat.actions.push({ action: 1, text: "" });
        updateActions();
        $(".action-row:last-of-type textarea", actions).focus();
      } }, "＋ 添加动作"),
      advanced("话题、自动删除与动作间隔",
        chat.message_thread_id != null || chat.delete_after != null || chat.action_interval !== 1,
        el("div", { className: "chat-options" },
          number(chat, "message_thread_id", "话题 ID", { min: 1, required: null, placeholder: "仅论坛群需要" }),
          number(chat, "delete_after", "发送后删除（秒）", { required: null, placeholder: "留空不删，0 立即删除" }),
          number(chat, "action_interval", "动作间隔（秒）", { step: "any" }))));
  }

  function add(actions) {
    const chat = newChat({}, actions);
    config.chats.push(chat);
    redrawChats(actions ? null : chat);
    if (actions) revealExample(chats.lastElementChild);
  }

  function redrawChats(focus, initial = false) {
    const empty = !config.chats.length;
    const manual = button("手动添加", () => add());
    const choose = el("button", {
      type: "button", className: "button button-secondary button-small", id: "add-chat", onClick: () => pick(),
    }, empty ? "选择对话" : "＋ 添加其他对话");
    const title = el("h3", { className: "section-title" }, "对话和签到动作");
    const cards = config.chats.map(renderChat);
    chats.replaceChildren();
    if (empty) {
      chats.append(examples([
        { name: "每日签到", description: "发送 /checkin", value: [{ action: 1, text: "/checkin" }] },
        { name: "按钮签到", description: "发送 /start，再点“签到”", value: [{ action: 1, text: "/start" }, { action: 3, text: "签到" }] },
        { name: "掷骰子", description: "发送 🎲 随机点数", value: [{ action: 2, dice: "🎲" }] },
      ], (name, actions) => { suggestName(name); add(actions); }));
    }
    chats.append(row(title, choose, manual),
      el("small", { className: "hint" }, "请按目标群或机器人的要求填写指令。多个动作从上到下执行。"), ...cards);
    if (!initial) edited();
    if (focus) {
      const card = cards[config.chats.indexOf(focus)];
      const target = focus.chat_id ? $("textarea:invalid", card) : null;
      (target || $(".chat-id", card)).focus();
    }
  }

  redrawChats(null, true);
  root.replaceChildren(chats,
    el("h3", { className: "section-title" }, "定时签到计划"),
    scheduleFields(config, { signer: true, timezone, changed: edited, previewCron }),
    advanced("随机延迟与对话间隔", config.random_seconds || config.sign_interval !== 1,
      el("div", { className: "field-row" },
        number(config, "random_seconds", "随机延迟（秒）"),
        number(config, "sign_interval", "对话间隔（秒）")),
      el("small", { className: "hint" }, "每轮在计划时间后随机等待 0 到指定秒数。对话间隔控制两个签到目标之间的等待时间。")));
}
