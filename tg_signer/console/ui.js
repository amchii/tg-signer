import {
  msg, setText, setAttr, textNode, uiError, errorMessage,
  displayDate, languageSwitch,
} from "./i18n.js";

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

export function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "className") {
      node.className = value;
    } else if (name === "dataset") {
      Object.assign(node.dataset, value);
    } else if (name === "disabled") {
      node.disabled = value;
    } else if (name.startsWith("on") && typeof value === "function") {
      node.addEventListener(name.slice(2).toLowerCase(), value);
    } else if (value !== undefined && value !== null) {
      setAttr(node, name, value);
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : textNode(child));
  }
  return node;
}

export function replaceChildren(target, children) {
  target.replaceChildren(...children);
}

export function formatTime(value) {
  if (!value) return "—";
  return displayDate(value, {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

export function download(name, text, type = "text/plain") {
  const link = element("a", {
    href: URL.createObjectURL(new Blob([text], { type: type + ";charset=utf-8" })),
    download: name,
  });
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function jsonText(value) {
  return JSON.stringify(value, null, 2) + "\n";
}

export function dialog(title, ...content) {
  const view = element("dialog", { className: "task-dialog", "aria-label": title },
    element("div", { className: "dialog-header" }, element("h2", {}, title), languageSwitch(),
      element("button", { type: "button", className: "dialog-close", "aria-label": msg("close"), onClick: () => view.close() }, "×")),
    element("div", { className: "dialog-body" }, ...content));
  view.onclose = () => view.remove();
  document.body.append(view);
  view.showModal();
  return view;
}

export function field(label, control) {
  setAttr(control, "aria-label", label);
  return element("label", { className: "field" },
    element("span", { className: "select-label" }, label), control);
}

export function check(label, control) {
  return element("label", { className: "checkbox" }, control, label);
}

export async function previewSchedule(api, expression, daily = false) {
  const result = element("div", { className: "result-list", role: "status" }, msg("calculating"));
  const view = dialog(msg("nextFive"), result);
  try {
    if (!expression) throw uiError(daily ? msg("needTime") : msg("needCron"));
    const query = new URLSearchParams({ expression, daily });
    const data = await api("/api/v1/actions/preview-schedule?" + query);
    result.replaceChildren(element("p", { className: "hint" }, msg("withoutDelay", data.timezone)),
      ...(daily ? [element("p", { className: "hint" }, msg("initialSign"))] : []),
      ...data.times.map((time) => element("div", { className: "result-row" }, time.replace("T", " "))));
  } catch (error) {
    if (error.status === 401) view.close();
    setText(result, errorMessage(error));
  }
}
