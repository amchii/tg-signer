import { $, element as el, field, check, dialog } from "./ui.js";

const hint = (text) => el("small", { className: "hint" }, text);
const row = (...items) => el("div", { className: "control-row" }, ...items);
const input = (id, attrs = {}) => el("input", { id, autocomplete: "off", ...attrs });
const button = (text, onClick, primary = false) => el("button", {
  className: "button " + (primary ? "button-primary" : "button-secondary"),
  type: onClick ? "button" : "submit", onClick,
}, text);

function panel(title, ...content) {
  return el("article", { className: "panel content-panel" },
    el("div", { className: "panel-header" }, el("h2", {}, title)), ...content);
}

export function createSettings({ api, toast, updateToken }) {
  const root = $("#settings-grid");
  const path = "/api/v1/settings";
  let request = 0;

  function bindForm(form, operation) {
    const result = el("span", { role: "status", className: "hint" });
    form.append(result);
    form.onsubmit = async (event) => {
      event.preventDefault();
      form.inert = true;
      try {
        result.textContent = "正在保存…";
        const message = await operation();
        result.textContent = message;
        toast(message);
      } catch (error) {
        result.textContent = error.message;
      } finally {
        form.inert = false;
      }
    };
  }

  function serverPanel(data, accounts) {
    const names = [...new Set([data.default_account, ...accounts.accounts])];
    const account = el("select", { id: "settings-account", disabled: data.account_locked },
      names.map((name) => el("option", { value: name }, name)));
    const level = el("select", { id: "settings-level", disabled: data.log_level_locked },
      ["DEBUG", "INFO", "WARNING", "ERROR"].map((name) => el("option", { value: name }, name)));
    level.value = data.log_level;
    const proxy = input("settings-proxy", { type: "password", placeholder: "例如 socks5://127.0.0.1:1080，留空不变", disabled: data.proxy_locked });
    const clear = input("remove-proxy", { type: "checkbox", disabled: data.proxy_locked });
    clear.onchange = () => { proxy.disabled = clear.checked; };
    const proxyInfo = hint("");
    function showProxy(settings) {
      proxyInfo.textContent = "当前连接 · " + (settings.proxy || "直连") +
        (settings.proxy_pending ? "。重启后 · " + (settings.saved_proxy || "直连") : "") +
        (settings.proxy_locked ? "。由启动参数或 TG_PROXY 指定。" : "。更改代理需重启服务。");
    }
    showProxy(data);
    const form = el("form", { className: "rule-stack" },
      el("div", { className: "field-row" }, field("默认账户", account), field("日志级别", level)),
      field("Telegram 代理", proxy), proxyInfo, check("清除已保存的代理", clear),
      hint("启动参数和环境变量优先，受其控制的选项在这里只读。"),
      row(button("保存服务设置", null, true)));
    bindForm(form, async () => {
      const body = {};
      if (!account.disabled) body.default_account = account.value;
      if (!level.disabled) body.log_level = level.value;
      if (clear.checked || proxy.value) body.proxy = clear.checked ? "" : proxy.value;
      const updated = await api(path, { method: "PUT", body });
      clear.checked = false;
      proxy.disabled = data.proxy_locked;
      proxy.value = "";
      showProxy(updated);
      return updated.proxy_pending ? "设置已保存，代理将在服务重启后生效" : "服务设置已保存";
    });
    return panel("服务设置", form);
  }

  function aiPanel(data) {
    const model = input("ai-model", { placeholder: "留空使用默认模型" });
    const endpoint = input("ai-endpoint", { type: "url", placeholder: "留空使用默认 OpenAI 地址" });
    const key = input("ai-key", { type: "password", autocomplete: "new-password" });
    const remove = button("清除本地配置", async () => {
      if (!confirm("清除本地 AI 配置？依赖 AI 的任务可能无法继续。")) return;
      try {
        await api(path + "/ai", { method: "DELETE" });
        update({ configured: false });
        form.lastElementChild.textContent = "";
        toast("本地 AI 配置已清除");
      } catch (error) {
        toast(error.message, true);
      }
    });
    const source = hint("");
    const save = button("保存 AI 设置", null, true);
    function update(config) {
      key.value = "";
      key.required = !config.configured;
      key.placeholder = config.configured ? "已配置，留空保留" : "请输入 API Key";
      remove.hidden = !config.configured || config.environment;
      model.value = config.model || "";
      endpoint.value = config.base_url || "";
      key.disabled = model.disabled = endpoint.disabled = save.disabled = Boolean(config.environment);
      source.textContent = config.environment ? "正在使用环境变量。请在服务端更改并重启。"
        : config.configured ? "使用工作目录中的本地配置。更换 API 地址时请重新输入密钥。"
          : "尚未配置。AI 签到和自动回复需要兼容 OpenAI 的服务。";
    }
    update(data.ai);
    const form = el("form", { className: "rule-stack", autocomplete: "off" },
      source, field("模型名称", model), field("Base URL", endpoint), field("API Key", key), row(save, remove));
    bindForm(form, async () => {
      const updated = await api(path + "/ai", {
        method: "PUT", body: { model: model.value, base_url: endpoint.value, api_key: key.value || null },
      });
      update(updated);
      return "AI 设置已保存，下次调用时生效";
    });
    return panel("大模型", form);
  }

  function tokenPanel(data) {
    const rotate = button("生成新 Token", async () => {
      if (!confirm("生成新的服务端 Token？旧 Token 会立即失效，其他客户端需要重新连接。")) return;
      rotate.disabled = true;
      try {
        const { token } = await api(path + "/token", { method: "POST" });
        updateToken(token);
        const value = input("fresh-token", { readonly: true, value: token });
        value.onfocus = () => value.select();
        dialog("服务端 Token 已更新", hint("当前标签页已自动切换。请将新 Token 保存到安全位置，关闭后页面不再显示。"),
          field("新 Token", value));
      } catch (error) {
        toast(error.message, true);
      } finally {
        rotate.disabled = false;
      }
    });
    rotate.hidden = !data.token_file;
    return panel("控制台访问", el("div", { className: "rule-stack" },
      hint(data.token_file ? "当前 Token 保存在服务端文件中。生成新 Token 将更新这个文件。" : "服务端 Token 由启动参数或环境变量指定。"),
      row(button("断开并清除本机 Token", () => $("#change-token").click()), rotate)));
  }

  async function refresh() {
    const id = ++request;
    root.replaceChildren();
    const [data, accounts] = await Promise.all([api(path), api("/api/v1/accounts")]);
    if (id !== request) return;
    const info = [
      ["服务端时区", data.timezone], ["会话模式", data.in_memory ? "内存" : "本地文件"],
      ["工作目录", data.workdir], ["会话目录", data.session_dir], ["日志目录", data.log_dir],
    ];
    root.replaceChildren(aiPanel(data), serverPanel(data, accounts),
      panel("运行环境", el("dl", { className: "settings-info" },
        info.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)])),
      hint("目录在启动时指定。更换工作目录会切换配置、任务和记录。")), tokenPanel(data));
  }
  return { refresh, leave() { request++; root.replaceChildren(); } };
}
