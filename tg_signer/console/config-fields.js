import { element as el, field } from "./ui.js";

export function advanced(label, active, ...children) {
  const details = el("details", { className: "extra-fields" },
    el("summary", {}, label), el("div", { className: "rule-stack" }, ...children));
  details.open = Boolean(active);
  return details;
}

export function examples(items, onPick) {
  return el("div", { className: "config-examples" },
    el("div", { className: "control-row" },
      el("strong", {}, "从示例开始"), el("small", { className: "hint" }, "只填入草稿，不会发送消息")),
    el("div", { className: "example-grid" }, items.map(({ name, description, value }) =>
      el("button", { type: "button", "aria-label": "使用示例「" + name + "」" + description, onClick: () => onPick(name, value) },
        el("strong", {}, name), el("small", {}, description)))));
}

// 选示例后先展示整组内容，避免手机弹出键盘挡住刚填好的字段。
export function revealExample(card) {
  const first = card.querySelector(":scope > summary, .inline-field button");
  first.focus({ preventScroll: true });
  const { top } = card.getBoundingClientRect();
  if (top < 64 || top > window.innerHeight / 2) card.scrollIntoView({ block: "start" });
}

const periods = [
  ["*", "每天"], ["1-5", "周一至周五"], ["0,6", "周六和周日"],
  ...[..."一二三四五六日"].map((day, i) => [String((i + 1) % 7), "每周" + day]),
];

function parseSchedule(value, signer) {
  if (signer && /^\d\d:\d\d(:00)?$/.test(value)) return { days: "*", time: value.slice(0, 5) };
  const match = /^(\d{1,2})\s+(\d{1,2})\s+\*\s+\*\s+(\*|1-5|0,6|6,0|[0-7])$/.exec(value);
  if (!match || +match[1] > 59 || +match[2] > 23) return null;
  const days = { "7": "0", "6,0": "0,6" }[match[3]] || match[3];
  return { days, time: match[2].padStart(2, "0") + ":" + match[1].padStart(2, "0") };
}

function cron(time, days) {
  if (!time) return "";
  const [hour, minute] = time.split(":");
  return [Number(minute), Number(hour), "*", "*", days].join(" ");
}

export function scheduleLabel(value, signer = false) {
  const parsed = parseSchedule(value, signer);
  if (!parsed) return value ? "Cron " + value : "未设置时间";
  return periods.find(([id]) => id === parsed.days)[1] + " " + parsed.time;
}

// 识别常见的周计划。打开表单时不改写原始时间或自定义表达式。
export function scheduleFields(model, { signer = false, timezone, changed, previewCron }) {
  const key = signer ? "sign_at" : "cron";
  const initial = parseSchedule(model[key], signer);
  const choices = [...periods, ["cron", "自定义 Cron"]];
  if (!signer) choices.push(["interval", "固定间隔"], ["manual", "由动作安排"]);
  const mode = el("select", {}, choices.map(([id, label]) => el("option", { value: id }, label)));
  mode.value = initial?.days ?? (signer || model[key] ? "cron" : model.interval_seconds ? "interval" : "manual");
  const input = el("div");
  const preview = el("button", {
    type: "button", className: "text-button", onClick: () => previewCron(model[key], signer),
  }, signer ? "预览未来 5 次签到时间" : "预览时间");
  const help = el("small", { className: "hint" });
  let time = initial?.time || (signer ? "06:00" : "09:00");
  let interval = model.interval_seconds ?? 3600;
  let expression = initial ? cron(time, initial.days) : model[key];

  function draw() {
    const period = mode.value;
    const manual = period === "manual";
    const fixed = period === "interval";
    const custom = period === "cron";
    preview.hidden = manual || fixed;
    help.textContent = manual ? "由「安排下次触发」动作指定时间，没有安排时不执行。"
      : custom ? "例如 0 9 * * 1-5 表示周一至周五 09:00。按服务端时区计算。" : "";
    help.hidden = !help.textContent;
    input.hidden = manual;
    if (manual) {
      input.replaceChildren();
      return;
    }
    const control = el("input", { type: fixed ? "number" : custom ? "text" : "time",
      required: true, min: fixed ? 1 : null, placeholder: custom ? "0 9 * * 1-5" : null });
    control.value = fixed ? interval : custom ? expression ?? "" : time;
    const label = (signer ? "签到时间" : "执行时间") + " · 服务端 " + (timezone || "时区");
    input.replaceChildren(field(fixed ? "固定间隔（秒）" : custom ? "Cron 表达式" : label, control));
    control.oninput = () => {
      if (fixed) {
        interval = control.value;
        model.interval_seconds = interval ? Number(interval) : null;
      } else if (custom) {
        expression = model[key] = control.value;
        time = parseSchedule(expression, signer)?.time || time;
      } else {
        time = control.value;
        expression = cron(time, period);
        model[key] = signer && period === "*" ? time : expression;
      }
      changed();
    };
    return control;
  }
  draw();
  mode.onchange = () => {
    if (mode.value === "cron" && !expression) expression = cron(time, "*");
    if (mode.value === "interval" || mode.value === "manual") delete model[key];
    if (!signer) delete model.interval_seconds;
    const control = draw();
    if (mode.value === "manual") changed();
    else control.oninput();
  };
  return el("div", { className: "schedule-editor" },
    el("div", { className: "schedule-fields" }, field("执行周期", mode), input, preview), help);
}
