import { msg, join, setText } from "./i18n.js";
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
      el("strong", {}, msg("startExample")), el("small", { className: "hint" }, msg("exampleHint"))),
    el("div", { className: "example-grid" }, items.map(({ name, description, value }) =>
      el("button", { type: "button", "aria-label": msg("useExample", name, description),
        onClick: () => onPick(String(name), value()) },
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
  ["*", msg("everyDay")], ["1-5", msg("weekdays")], ["0,6", msg("weekends")],
  ...["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map((day, i) => [String((i + 1) % 7), msg(day)]),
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
  if (!parsed) return value ? "Cron " + value : msg("timeUnset");
  return join([periods.find(([id]) => id === parsed.days)[1], parsed.time], " ");
}

// 识别常见的周计划。打开表单时不改写原始时间或自定义表达式。
export function scheduleFields(model, { signer = false, timezone, changed, previewCron }) {
  const key = signer ? "sign_at" : "cron";
  const initial = parseSchedule(model[key], signer);
  const choices = [...periods, ["cron", msg("customCron")]];
  if (!signer) choices.push(["interval", msg("fixedInterval")], ["manual", msg("byAction")]);
  const mode = el("select", {}, choices.map(([id, label]) => el("option", { value: id }, label)));
  mode.value = initial?.days ?? (signer || model[key] ? "cron" : model.interval_seconds ? "interval" : "manual");
  const input = el("div");
  const preview = el("button", {
    type: "button", className: "text-button", onClick: () => previewCron(model[key], signer),
  }, signer ? msg("previewNext") : msg("previewTimes"));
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
    setText(help, manual ? msg("manualHint")
      : custom ? msg("cronHint") : "");
    help.hidden = !help.textContent;
    input.hidden = manual;
    if (manual) {
      input.replaceChildren();
      return;
    }
    const control = el("input", { type: fixed ? "number" : custom ? "text" : "time",
      required: true, min: fixed ? 1 : null, placeholder: custom ? "0 9 * * 1-5" : null });
    control.value = fixed ? interval : custom ? expression ?? "" : time;
    const label = msg("withServer", signer ? msg("checkInTime") : msg("runTime"), timezone || msg("timeZone"));
    input.replaceChildren(field(fixed ? msg("intervalSeconds") : custom ? msg("cronExpression") : label, control));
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
    el("div", { className: "schedule-fields" }, field(msg("frequency"), mode), input, preview), help);
}
