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

export function dialog(title, ...content) {
  const view = element("dialog", { className: "task-dialog", "aria-label": title },
    element("div", { className: "dialog-header" }, element("h2", {}, title),
      element("button", { type: "button", className: "dialog-close", "aria-label": "关闭", onClick: () => view.close() }, "×")),
    element("div", { className: "dialog-body" }, ...content));
  view.onclose = () => view.remove();
  document.body.append(view);
  view.showModal();
  return view;
}

export function field(label, control) {
  control.setAttribute("aria-label", label);
  return element("label", { className: "field" },
    element("span", { className: "select-label" }, label), control);
}

export function check(label, control) {
  return element("label", { className: "checkbox" }, control, label);
}

export async function previewSchedule(api, expression, daily = false) {
  const result = element("div", { className: "result-list", role: "status" }, "正在计算…");
  const view = dialog("未来 5 次执行时间", result);
  try {
    if (!expression) throw new Error("请先填写" + (daily ? "时间或 " : "") + "Cron 表达式");
    const query = new URLSearchParams({ expression, daily });
    const data = await api("/api/v1/actions/preview-schedule?" + query);
    result.replaceChildren(element("p", { className: "hint" }, data.timezone + " · 不含随机延迟"),
      ...(daily ? [element("p", { className: "hint" }, "这是计划时间。启动签到任务时，没有成功记录会先执行一次。")] : []),
      ...data.times.map((time) => element("div", { className: "result-row" }, time.replace("T", " "))));
  } catch (error) {
    if (error.status === 401) view.close();
    result.textContent = error.message;
  }
}
