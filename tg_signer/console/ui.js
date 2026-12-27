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
      node.setAttribute(name, String(value));
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function replaceChildren(target, children) {
  target.replaceChildren(...children);
}

export function errorMessage(error) {
  return error instanceof Error ? error.message : String(error);
}

export function formatTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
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
