import { msg, join, setText, setAttr, errorMessage } from "./i18n.js";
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
        setText(result, msg("saving"));
        const message = await operation();
        setText(result, message);
        toast(message);
      } catch (error) {
        setText(result, errorMessage(error));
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
    const proxy = input("settings-proxy", { type: "password", placeholder: msg("proxyHint"), disabled: data.proxy_locked });
    const clear = input("remove-proxy", { type: "checkbox", disabled: data.proxy_locked });
    clear.onchange = () => { proxy.disabled = clear.checked; };
    const proxyInfo = hint("");
    function showProxy(settings) {
      setText(proxyInfo, join([
        msg("currentConnection", settings.proxy || msg("directConnection")),
        settings.proxy_pending ? msg("afterRestart", settings.saved_proxy || msg("directConnection")) : "",
        msg(settings.proxy_locked ? "proxyLocked" : "proxyRestart"),
      ]));
    }
    showProxy(data);
    const form = el("form", { className: "rule-stack" },
      el("div", { className: "field-row" }, field(msg("defaultAccount"), account), field(msg("logLevel"), level)),
      field(msg("telegramProxy"), proxy), proxyInfo, check(msg("removeProxy"), clear),
      hint(msg("startupOverrides")),
      row(button(msg("saveServer"), null, true)));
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
      return updated.proxy_pending ? msg("proxySaved") : msg("settingsSaved");
    });
    return panel(msg("serverSettings"), form);
  }

  function aiPanel(data) {
    const model = input("ai-model", { placeholder: msg("modelHint") });
    const endpoint = input("ai-endpoint", { type: "url", placeholder: msg("endpointHint") });
    const key = input("ai-key", { type: "password", autocomplete: "new-password" });
    const remove = button(msg("removeAI"), async () => {
      if (!confirm(msg("confirmClearAI"))) return;
      try {
        await api(path + "/ai", { method: "DELETE" });
        update({ configured: false });
        form.lastElementChild.textContent = "";
        toast(msg("clearedAI"));
      } catch (error) {
        toast(errorMessage(error), true);
      }
    });
    const source = hint("");
    const save = button(msg("saveAI"), null, true);
    function update(config) {
      key.value = "";
      key.required = !config.configured;
      setAttr(key, "placeholder", config.configured ? msg("keySet") : msg("keyPlaceholder"));
      remove.hidden = !config.configured || config.environment;
      model.value = config.model || "";
      endpoint.value = config.base_url || "";
      key.disabled = model.disabled = endpoint.disabled = save.disabled = Boolean(config.environment);
      setText(source, config.environment ? msg("aiEnv")
        : config.configured ? msg("aiLocal")
          : msg("aiMissing"));
    }
    update(data.ai);
    const form = el("form", { className: "rule-stack", autocomplete: "off" },
      source, field(msg("model"), model), field("Base URL", endpoint), field("API Key", key), row(save, remove));
    bindForm(form, async () => {
      const updated = await api(path + "/ai", {
        method: "PUT", body: { model: model.value, base_url: endpoint.value, api_key: key.value || null },
      });
      update(updated);
      return msg("aiSaved");
    });
    return panel(msg("ai"), form);
  }

  function tokenPanel(data) {
    const rotate = button(msg("newToken"), async () => {
      if (!confirm(msg("confirmToken"))) return;
      rotate.disabled = true;
      try {
        const { token } = await api(path + "/token", { method: "POST" });
        updateToken(token);
        const value = input("fresh-token", { readonly: true, value: token });
        value.onfocus = () => value.select();
        dialog(msg("tokenUpdated"), hint(msg("tokenUpdatedHint")),
          field(msg("tokenValue"), value));
      } catch (error) {
        toast(errorMessage(error), true);
      } finally {
        rotate.disabled = false;
      }
    });
    rotate.hidden = !data.token_file;
    return panel(msg("access"), el("div", { className: "rule-stack" },
      hint(data.token_file ? msg("tokenInFile") : msg("tokenLocked")),
      row(button(msg("disconnect"), () => $("#change-token").click()), rotate)));
  }

  async function refresh() {
    const id = ++request;
    root.replaceChildren();
    const [data, accounts] = await Promise.all([api(path), api("/api/v1/accounts")]);
    if (id !== request) return;
    const info = [
      [msg("serverZone"), data.timezone], [msg("sessionMode"), data.in_memory ? msg("memory") : msg("fileMode")],
      [msg("workdir"), data.workdir], [msg("sessionDir"), data.session_dir], [msg("logDir"), data.log_dir],
    ];
    root.replaceChildren(aiPanel(data), serverPanel(data, accounts),
      panel(msg("runtimeInfo"), el("dl", { className: "settings-info" },
        info.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)])),
      hint(msg("directoryHint"))), tokenPanel(data));
  }
  return { refresh, leave() { request++; root.replaceChildren(); } };
}
