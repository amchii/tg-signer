import { element as el, dialog, field, check, formatTime } from "./ui.js";
import { actions } from "./rule-form.js";

const row = (...children) => el("div", { className: "control-row" }, ...children);
const hint = (text) => el("small", { className: "hint" }, text);
const results = () => el("div", { className: "result-list", role: "status" });
const submit = (text) => el("button", { type: "submit", className: "button button-primary" }, text);

export function pickMember(api, accounts, previous, chatId, onPick) {
  const account = el("select", { required: true }, accounts.accounts.map((name) => el("option", { value: name }, name)));
  if (accounts.accounts.includes(previous)) account.value = previous;
  else if (accounts.accounts.includes(accounts.default_account)) account.value = accounts.default_account;
  const chat = el("input", { required: true, value: chatId || "", placeholder: "ID 或 @用户名" });
  const query = el("input", { type: "search" });
  const admin = el("input", { type: "checkbox" });
  admin.onchange = () => { query.disabled = admin.checked; };
  const button = submit("查询成员");
  const list = results();
  const form = el("form", { className: "rule-stack" },
    el("div", { className: "field-row" }, field("账户", account), field("群组或频道", chat)),
    field("成员关键词（可选）", query), row(check("仅管理员", admin), button));
  const view = dialog("选择发送者", form, list);
  form.oninput = () => list.replaceChildren();
  form.onsubmit = async (event) => {
    event.preventDefault();
    const params = new URLSearchParams({ account: account.value, chat_id: chat.value, query: query.value, admin: admin.checked, limit: 50 });
    form.inert = true;
    list.textContent = "正在查询…";
    try {
      const { members } = await api("/api/v1/actions/members?" + params);
      list.replaceChildren(...members.map((user) =>
        el("button", { type: "button", className: "result-row", onClick: () => {
          onPick(user);
          view.close();
        } }, [user.first_name, user.last_name, user.username && "@" + user.username, user.id].filter(Boolean).join(" · "))));
      if (!members.length) list.textContent = "没有找到成员，请检查查询条件或访问权限。";
    } catch (error) {
      if (error.status === 401) view.close();
      list.textContent = error.message;
    } finally {
      form.inert = false;
    }
  };
}

export function simulate(api, kind, config) {
  const rule = config.rules?.find((item) => item.enabled && item.triggers.some((t) => t.type === "message"));
  const first = config.match_cfgs?.[0] ?? rule?.triggers.find((t) => t.type === "message").params;
  if (!first) {
    return dialog("模拟消息", hint(kind === "monitor" ? "请先添加一个监控项。"
      : "没有启用的消息触发器。定时触发器请在表单中预览时间。"));
  }
  const scope = rule?.filters;
  const source = first.chat_id || first.chat_ids?.[0] || scope?.chat_id || scope?.chat_ids?.[0];
  const from = first.from_user_ids?.[0] ?? scope?.from_user_ids?.[0];
  const chat = el("input", { required: true, value: source || "", placeholder: "ID 或 @用户名" });
  const sender = el("input", { value: from || "", placeholder: "ID 或 @用户名" });
  const replyId = el("input", { type: "number", min: 1, value: first.reply_to_message_id });
  const self = el("input", { type: "checkbox" });
  const reply = el("input", { type: "checkbox" });
  const content = el("textarea", { required: true, rows: 3, autofocus: true });
  self.checked = from === "me" || from === "self";
  reply.checked = Boolean(first.reply_to_me);
  if (["exact", "contains"].includes(first.rule || scope?.text_rule)) {
    content.value = first.rule_value ?? scope?.text_value ?? "";
  }
  const list = results();
  const button = submit("测试匹配");
  const form = el("form", { className: "rule-stack" },
    el("div", { className: "field-row" }, field("来源对话", chat), field("发送者（可选）", sender)),
    field("消息文本", content),
    row(check("我发送的", self), kind === "automation" ? check("回复我的消息", reply) : null),
    kind === "automation" ? field("被回复的消息 ID（可选）", replyId) : null,
    button);
  const view = dialog("模拟消息", hint("可以改写下面的示例，测试当前草稿。不会发送消息、调用 AI 或执行动作。"), form, list);
  form.oninput = () => list.replaceChildren();
  form.onsubmit = async (event) => {
    event.preventDefault();
    const body = {
      config, chat_id: chat.value, sender: sender.value.trim() || null, text: content.value,
      is_self: self.checked, reply_to_me: reply.checked, reply_to_message_id: Number(replyId.value) || null,
    };
    button.disabled = true;
    try {
      const data = await api("/api/v1/rules/" + kind + "/preview", { method: "POST", body });
      list.replaceChildren(...data.map((item) => {
        if (kind === "automation") return el("div", { className: "result-row" },
          el("strong", {}, "命中规则 " + item.rule + " · " + item.trigger),
          hint(item.handlers.map((key) => actions[key] || key).join(" → ") || "无动作"));
        const extra = [...item.external, item.server_chan && "Server 酱"].filter(Boolean);
        return el("div", { className: "result-row" }, el("strong", {}, "监控项 " + item.rule + " · " + item.target),
          el("span", {}, item.ai ? "AI 生成回复" : item.reply || "不回复文本"),
          extra.length ? hint("转发或推送至 " + extra.join("、")) : null);
      }));
      if (!data.length) list.textContent = "没有命中，检查对话、发送者和消息条件。";
    } catch (error) {
      if (error.status === 401) view.close();
      list.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
}

export function showTriggers(api, path) {
  const list = results();
  const reload = el("button", { className: "button button-secondary", type: "button" }, "刷新");
  const view = dialog("自动化触发记录", hint("显示已保存配置的上次触发及计划时间。详细执行过程见任务日志。"), list, reload);
  const outcomes = { completed: "动作链完成", failed: "动作出错", stop: "提前结束", defer: "延后执行" };
  const types = { message: "消息", timer: "定时", startup: "启动" };
  reload.onclick = async () => {
    reload.disabled = true;
    try {
      const data = await api(path + "/triggers");
      list.replaceChildren(...data.map((item) =>
        el("div", { className: "result-row" },
          el("strong", {}, item.rule + " · " + item.trigger + " · " + types[item.type] + (item.enabled ? "" : "（已停用）")),
          hint([item.user_id && "用户 " + item.user_id, item.count + " 次", "上次 " + formatTime(item.last_run_at), outcomes[item.outcome],
            item.enabled && item.next_run_at && "计划 " + formatTime(item.next_run_at)].filter(Boolean).join(" · ")))));
      if (!data.length) list.textContent = "暂无触发器";
    } catch (error) {
      if (error.status === 401) view.close();
      list.textContent = error.message;
    } finally {
      reload.disabled = false;
    }
  };
  reload.click();
}
