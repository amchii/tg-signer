import { msg, t } from "./i18n.js";
import { $, element as el, field } from "./ui.js";
import { advanced, examples, revealExample, scheduleFields } from "./config-fields.js";

const ACTIONS = [msg("plainText"), msg("sendDice"), msg("clickButton"), msg("imageAnswer"), msg("mathAnswer")];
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
      const text = el("textarea", { rows: 1, required: true, name: send ? "sign-message" : "sign-button",
        placeholder: send ? msg("commandHint") : msg("buttonHint") });
      text.value = action.text ?? "";
      text.oninput = () => { action.text = text.value; edited(); };
      detail = field(send ? msg("sendContent") : msg("buttonText"), text);
    } else if (action.action === 2) {
      const dice = [...new Set([...DICE, action.dice])];
      detail = field(msg("dice"), select(dice.map((item) => [item, item]), action.dice, (value) => {
        action.dice = value;
        edited();
      }));
    } else {
      const image = action.action === 4;
      const prompt = el("textarea", { rows: 2, placeholder: msg("promptHint") });
      prompt.value = action.prompt ?? "";
      prompt.oninput = () => { action.prompt = prompt.value || null; edited(); };
      detail = field(image ? msg("imagePrompt") : msg("mathPrompt"), prompt);
      detail.append(el("small", {}, image
        ? msg("imageHelp")
        : msg("mathHelp")));
    }
    return el("div", { className: "action-row" },
      field(msg("actionNumber", index + 1), type), detail, row(
        index > 0 ? button(msg("up"), () => move(-1)) : null,
        index < steps.length - 1 ? button(msg("down"), () => move(1)) : null,
        button(msg("removeAction"), () => { steps.splice(index, 1); redraw(); }),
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
        actions.append(el("small", { className: "hint" }, msg("buttonHelp")));
      }
    }
    function updateActions() {
      drawActions();
      edited();
    }
    drawActions();
    const selectChat = el("button", {
      type: "button", className: "button button-secondary", onClick: () => pick(chat),
    }, chat.chat_id ? msg("reselect") : msg("selectChat"));
    return el("section", { className: "signer-chat" },
      row(el("strong", {}, msg("chatById", index + 1)),
        button(msg("removeChat"), () => { config.chats.splice(index, 1); redrawChats(); })),
      el("div", { className: "field-row" },
        el("div", { className: "inline-field" },
          input(chat, "chat_id", msg("chatId"), {
            required: true, className: "chat-id", placeholder: msg("pickOrEnter"),
          }), selectChat),
        input(chat, "name", msg("chatNote"), { placeholder: msg("chatNoteHint") })),
      actions,
      el("button", { type: "button", className: "text-button add-action", onClick: () => {
        chat.actions.push({ action: 1, text: "" });
        updateActions();
        $(".action-row:last-of-type textarea", actions).focus();
      } }, msg("addAction")),
      advanced(msg("chatAdvanced"),
        chat.message_thread_id != null || chat.delete_after != null || chat.action_interval !== 1,
        el("div", { className: "chat-options" },
          number(chat, "message_thread_id", msg("topicId"), { min: 1, required: null, placeholder: msg("forumOnly") }),
          number(chat, "delete_after", msg("deleteAfter"), { required: null, placeholder: msg("deleteHint") }),
          number(chat, "action_interval", msg("actionInterval"), { step: "any" }))));
  }

  function add(actions) {
    const chat = newChat({}, actions);
    config.chats.push(chat);
    redrawChats(actions ? null : chat);
    if (actions) revealExample(chats.lastElementChild);
  }

  function redrawChats(focus, initial = false) {
    const empty = !config.chats.length;
    const manual = button(msg("manualAdd"), () => add());
    const choose = el("button", {
      type: "button", className: "button button-secondary button-small", id: "add-chat", onClick: () => pick(),
    }, empty ? msg("selectChat") : msg("otherChat"));
    const title = el("h3", { className: "section-title" }, msg("chatsActions"));
    const cards = config.chats.map(renderChat);
    chats.replaceChildren();
    if (empty) {
      chats.append(examples([
        { name: msg("dailyName"), description: msg("exampleCommand"), value: () => [{ action: 1, text: "/checkin" }] },
        { name: msg("buttonName"), description: msg("exampleButton"), value: () => [{ action: 1, text: "/start" }, { action: 3, text: t("sampleButton") }] },
        { name: msg("diceName"), description: msg("exampleDice"), value: () => [{ action: 2, dice: "🎲" }] },
      ], (name, actions) => { suggestName(name); add(actions); }));
    }
    chats.append(row(title, choose, manual),
      el("small", { className: "hint" }, msg("commandsHelp")), ...cards);
    if (!initial) edited();
    if (focus) {
      const card = cards[config.chats.indexOf(focus)];
      const target = focus.chat_id ? $("textarea:invalid", card) : null;
      (target || $(".chat-id", card)).focus();
    }
  }

  redrawChats(null, true);
  root.replaceChildren(chats,
    el("h3", { className: "section-title" }, msg("checkInSchedule")),
    scheduleFields(config, { signer: true, timezone, changed: edited, previewCron }),
    advanced(msg("delayAndInterval"), config.random_seconds || config.sign_interval !== 1,
      el("div", { className: "field-row" },
        number(config, "random_seconds", msg("randomDelay")),
        number(config, "sign_interval", msg("chatInterval"))),
      el("small", { className: "hint" }, msg("delayHelp"))));
}
