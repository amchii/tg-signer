import { msg, join, localized, setText, setAttr, uiError, errorMessage } from "./i18n.js";
import { $, $$, element, download, jsonText, previewSchedule } from "./ui.js";
import { renderSignerForm } from "./signer-form.js";
import { renderRules } from "./rule-form.js";
import { renderReview } from "./config-review.js";
import { pickMember, simulate, showTriggers } from "./rule-dialogs.js";

const templates = {
  signer: { _version: 3, chats: [], sign_at: "0 6 * * *", random_seconds: 0, sign_interval: 1 },
  monitor: { match_cfgs: [] },
  automation: { rules: [] },
};

const nameExamples = { signer: msg("dailyName"), monitor: msg("groupHelp"), automation: msg("weekdayName") };

function parseJson(text) {
  try {
    return JSON.parse(text);
  } catch (error) {
    throw uiError(msg("invalidJson", error.message));
  }
}

function fieldProblem(control) {
  const label = localized(() => control.getAttribute("aria-label"));
  const { validity } = control;
  if (control.classList.contains("json-field")) return msg("fieldJson", label);
  if (validity.rangeUnderflow) return msg("minValue", label, control.min);
  if (validity.stepMismatch) return msg("integerField", label);
  if (validity.typeMismatch && control.type === "url") return msg("urlInvalid");
  if (control.matches(".chat-id, .rule-chat")) return msg("chatInvalid");
  if (control.name === "sign-message") return msg("commandRequired");
  if (control.name === "sign-button") return msg("buttonRequired");
  if (control.name === "match-value") return msg("matchRequired");
  return msg(validity.valueMissing ? "fillField" : "checkField", label);
}

export function pathFor(kind, name) {
  if (!Object.hasOwn(templates, kind) || !name || name === "." || name === ".." || /[\\/]/.test(name)) {
    throw uiError(msg("configInvalid"));
  }
  return "/api/v1/configs/" + kind + "/" + encodeURIComponent(name);
}

export function createConfigs({ api, toast, pickChat, openLogin, openTaskDialog, loadConfigNames, loadAllConfigs }) {
  const layout = $(".config-layout");
  const loadError = $("#config-load-error");
  const editor = $("#config-editor");
  const nameField = $("#config-name");
  const form = $("#signer-form");
  const review = $("#config-review");
  const status = $("#config-status");
  const problem = element("small", { id: "config-error", role: "alert" });
  const fileInput = $("#config-file");
  let kind, selected, entries = [], discovery, settings = {};
  let request = 0;
  let mode, originalText = "", originalYaml = null;
  // 只切换视图时保留 YAML 原文和注释，实际修改表单后才重新序列化。
  let yamlDraft = null;
  const preferred = { signer: "form", monitor: "form", automation: "form" };

  function dirty() {
    if (!selected && nameField.value) return true;
    if (mode === "yaml") return editor.value !== originalYaml;
    return editor.value !== originalText ||
      Boolean(originalYaml && yamlDraft?.text === editor.value && yamlDraft.source !== originalYaml);
  }

  function confirmDiscard() {
    return !dirty() || confirm(msg("discardChanges"));
  }

  function leave() {
    request++;
    layout.inert = editor.readOnly = false;
    nameField.value = editor.value = originalText = "";
    originalYaml = yamlDraft = null;
    mode = null;
    form.replaceChildren();
    review.hidden = true;
    review.replaceChildren();
    clearProblem();
  }

  function clearProblem() {
    if (!problem.parentNode) return;
    problem.remove();
    const control = $('[aria-describedby="config-error"]', layout);
    control?.removeAttribute("aria-describedby");
    control?.removeAttribute("aria-invalid");
  }

  function markProblem(control, message) {
    clearProblem();
    layout.inert = editor.readOnly = false;
    for (let details = control.closest("details"); details; details = details.parentElement.closest("details")) {
      details.open = true;
    }
    control.setAttribute("aria-describedby", problem.id);
    control.setAttribute("aria-invalid", "true");
    setText(problem, message);
    control.after(problem);
    control.focus({ preventScroll: true });
    control.scrollIntoView({ block: "center" });
  }

  function failAt(control, message) {
    markProblem(control, message);
    throw uiError(message);
  }

  function updateDraft() {
    clearProblem();
    const changed = dirty();
    $("#dirty-indicator").hidden = !changed;
    const saved = Boolean(selected && !changed);
    $("#save-config").className = saved ? "button button-secondary" : "button button-primary";
    $("#start-config").className = saved ? "button button-primary" : "button button-secondary";
    if (!selected) setText(status, msg("saveFirst"));
    else setText(status, changed ? msg("pendingChanges") : msg("saved"));
    const lines = editor.value.split("\n").length;
    $("#editor-gutter").textContent = Array.from({ length: lines }, (_, i) => i + 1).join("\n");
  }

  function writeDraft(data) {
    editor.value = jsonText(data);
    updateDraft();
    reviewDraft(data);
  }

  function reviewDraft(data) {
    renderReview(review, kind, data, settings);
    $("#preview-config").hidden = kind === "signer"
      || (kind === "automation" && !data.rules.some((rule) =>
        rule.enabled !== false && rule.triggers.some((trigger) => trigger.type === "message")))
      || (kind === "monitor" && !data.match_cfgs.length);
  }

  function readDraft() {
    if (mode === "yaml") return editor.value;
    const invalid = $(".json-field:invalid", form);
    if (invalid) failAt(invalid, fieldProblem(invalid));
    const payload = parseJson(editor.value);
    if (!payload || Array.isArray(payload) || typeof payload !== "object") {
      throw uiError(msg("objectRequired"));
    }
    return payload;
  }

  function renderList() {
    const buttons = entries.map(({ name }) =>
      element("button", {
        className: "config-item" + (selected === name ? " is-active" : ""),
        type: "button",
        onClick: () => { if (confirmDiscard()) refresh(kind, name); },
      }, element("span", {}, name), element("span", {}, kind.toUpperCase())));
    if (!buttons.length) buttons.push(element("p", { className: "toolbar-note" }, msg("noConfigs")));
    $("#config-list").replaceChildren(...buttons);
  }

  const previewCron = (expression, daily) => previewSchedule(api, expression, daily);

  async function withAccount(open) {
    const id = request;
    try {
      let accounts = await api("/api/v1/accounts");
      if (id !== request) return;
      if (!accounts.accounts.length) {
        if (!await openLogin(accounts)) return;
        accounts = await api("/api/v1/accounts");
      }
      if (id === request) await open(accounts);
    } catch (error) {
      if (id === request) toast(errorMessage(error), true);
    }
  }

  function chooseChat(callback, options = { title: msg("selectChat"), topics: false }) {
    return withAccount((accounts) => pickChat(accounts, discovery?.account, (chat, source) => {
      discovery = source;
      callback(chat);
    }, options));
  }

  function chooseMembers(chat, callback) {
    return withAccount((accounts) => pickMember(api, accounts, discovery?.account, chat, callback));
  }

  function suggestName(base) {
    if (nameField.value.trim()) return;
    let name = base;
    let i = 2;
    while (entries.some((item) => item.name === name)) name = base + " " + i++;
    nameField.value = name;
  }

  function display(next) {
    if (next === "form") {
      const config = parseJson(editor.value);
      const controls = { changed: writeDraft, chooseChat, chooseMembers, suggestName, previewCron, timezone: settings.timezone };
      if (kind !== "signer") {
        renderRules(form, kind, config, controls);
      } else if (!Array.isArray(config.chats) || config.chats.some((chat) => !Array.isArray(chat?.actions))) {
        throw uiError(msg("chatArray"));
      } else renderSignerForm(form, config, controls);
      reviewDraft(config);
    } else {
      form.replaceChildren();
      review.hidden = true;
      $("#preview-config").hidden = kind === "signer";
    }
    mode = next;
    loadError.hidden = true;
    $(".editor-panel").hidden = false;
    savedActions();
    $("#yaml-mode").hidden = kind !== "automation";
    for (const type of ["form", "json", "yaml"]) {
      $("#" + type + "-mode").classList.toggle("is-active", mode === type);
    }
    form.hidden = mode !== "form";
    $(".editor-wrap").hidden = !form.hidden;
    setAttr(editor, "aria-label", mode === "yaml" ? msg("yamlConfig") : msg("jsonConfig"));
    setText($("#config-note"), kind === "automation"
      ? msg("yamlFormatHint")
      : msg("backupScope"));
    updateDraft();
  }

  function savedActions() {
    $("#delete-config").hidden = $("#rename-config").hidden = $("#copy-config").hidden = !selected;
    $("#run-config").hidden = !selected || kind !== "signer";
    $("#start-config").hidden = !selected;
    $("#trigger-status").hidden = kind !== "automation" || !selected;
  }

  function setDraft(entry = null) {
    selected = entry?.name || null;
    nameField.value = selected || "";
    setAttr(nameField, "placeholder", msg("exampleName", nameExamples[kind]));
    nameField.readOnly = Boolean(selected);
    originalText = jsonText(entry?.payload || templates[kind]);
    originalYaml = entry?.yaml_source ?? null;
    yamlDraft = originalYaml !== null ? { text: originalText, source: originalYaml } : null;
    editor.value = originalYaml ?? originalText;
    display(originalYaml !== null ? "yaml" : preferred[kind]);
    if (selected) setText(status, entry.updated_from_old ? msg("migrated") : msg("configLoaded"));
    renderList();
  }

  function newConfig() {
    discovery = null;
    setDraft();
    nameField.focus();
  }

  async function refresh(nextKind, name) {
    const id = ++request;
    if (kind !== nextKind) selected = null;
    kind = nextKind;
    discovery = null;
    layout.inert = true;
    loadError.hidden = $(".editor-panel").hidden = true;
    try {
      if (!name) {
        $("#config-list").replaceChildren();
        const [list, current] = await Promise.all([
          loadConfigNames(kind), api("/api/v1/settings").catch(() => ({})),
        ]);
        if (id !== request) return;
        settings = current;
        entries = list;
        if (!entries.length) return newConfig();
        name = entries.find((entry) => entry.name === selected)?.name ?? entries[0].name;
      }
      const entry = await api(pathFor(kind, name));
      if (id === request) setDraft(entry);
    } catch (error) {
      if (id !== request) return;
      selected = null;
      leave();
      if (name) renderList();
      setText($("strong", loadError), name ? msg("cannotLoad", name) : msg("cannotList"));
      setText($("span", loadError), errorMessage(error));
      loadError.hidden = false;
    } finally {
      if (id === request) layout.inert = editor.readOnly = false;
    }
  }

  async function changeMode(next) {
    if (next === mode) return;
    const invalid = $(".json-field:invalid", form);
    if (invalid) failAt(invalid, fieldProblem(invalid));
    if (mode === "yaml" || next === "yaml") {
      const id = request;
      const wasDirty = dirty();
      const converting = next === "yaml";
      if (converting && editor.value === yamlDraft?.text) {
        editor.value = yamlDraft.source;
      } else if (!converting && editor.value === yamlDraft?.source) {
        editor.value = yamlDraft.text;
      } else {
        const result = await api(pathFor(kind, "draft") + "/validate?yaml=" + converting, {
          method: "POST", body: readDraft(),
        });
        if (id !== request) return;
        yamlDraft = converting
          ? { text: editor.value, source: result.yaml_source }
          : { text: jsonText(result.payload), source: editor.value };
        editor.value = converting ? yamlDraft.source : yamlDraft.text;
        if (!wasDirty && converting) originalYaml = editor.value;
      }
    }
    display(next);
    if (next !== "yaml") preferred[kind] = next;
  }

  function validatedDraft(requireName = true) {
    const name = nameField.value.trim();
    if (requireName && !name) failAt(nameField, msg("needName", nameExamples[kind]));
    if (requireName && (name === "." || name === ".." || /[\\/]/.test(name))) {
      failAt(nameField, msg("badName"));
    }
    if (mode === "form") {
      if (kind === "signer" && !$(".signer-chat", form)) {
        failAt($("#add-chat"), msg("needSignChat"));
      }
      const empty = $(".action-list:empty + .add-action", form);
      if (empty) failAt(empty, msg("needAction"));
      for (const control of $$("input, select, textarea", form)) {
        if (!control.validity.valid) failAt(control, fieldProblem(control));
        if (control.matches(".rule-chat:required") && !control.value.trim()) failAt(control, fieldProblem(control));
        if (control.classList.contains("chat-id") && control.value && !/^([+-]?\d+|@.+)$/.test(control.value.trim())) {
          failAt(control, fieldProblem(control));
        }
      }
    }
    return { name, body: readDraft(), path: pathFor(kind, requireName ? name : "draft") };
  }

  async function save() {
    const id = request;
    const { name, body, path } = validatedDraft();
    if (!selected && entries.some((entry) => entry.name === name)
        && !confirm(msg("overwriteConfig", name))) return;
    const tasks = await api("/api/v1/tasks");
    if (id !== request) return;
    const active = tasks.filter((task) => task.kind === kind && task.task_name === name
      && ["running", "starting", "stopping"].includes(task.status));
    if (active.some((task) => task.mode === "one_shot" || task.status === "stopping")) {
      throw uiError(msg("waitTasks"));
    }
    if (active.length) {
      const warning = kind === "automation" ? msg("startupWarning") : "";
      if (!confirm(msg("restartOnSave", active.length, warning))) return;
    }
    const content = selected && yamlDraft?.text === editor.value ? yamlDraft.source : body;
    const entry = await api(path + (active.length ? "?restart=true" : ""), { method: "PUT", body: content });
    if (id !== request) return;
    const list = await loadConfigNames(kind);
    if (id !== request) return;
    entries = list;
    setDraft(entry);
    setText(status, active.length ? msg("savedRestarted") : msg("readyToRun"));
    toast(msg("configSaved", name));
    return name;
  }

  async function launch(oneShot) {
    let name = selected;
    if (!name || dirty()) {
      if (!confirm(msg("saveContinue"))) return;
      name = await save();
    }
    if (name) await openTaskDialog(oneShot, name, { kind, ...discovery });
  }

  async function rename() {
    if (!selected || !confirmDiscard()) return;
    const name = prompt(msg("renamePrompt"), selected)?.trim();
    if (!name || name === selected) return;
    const id = request;
    await api(pathFor(kind, selected) + "/rename", { method: "POST", body: { name } });
    if (id !== request) return;
    selected = name;
    await refresh(kind);
    toast(msg("renamed", name));
  }

  async function remove() {
    if (!selected || !confirm(msg("deleteConfirm", selected))) return;
    const id = request;
    await api(pathFor(kind, selected), { method: "DELETE" });
    if (id !== request) return;
    toast(msg("deleted", selected));
    selected = null;
    await refresh(kind);
  }

  function copy() {
    const name = prompt(msg("copyName"), nameField.value + "-copy")?.trim();
    if (!name) return;
    selected = null;
    nameField.readOnly = false;
    nameField.value = name;
    savedActions();
    renderList();
    updateDraft();
    nameField.focus();
  }

  async function backup() {
    if (!confirm(msg("confirmBackup"))) return;
    const configs = [];
    for (const { kind: type, name } of (await loadAllConfigs()).flat()) {
      const entry = await api(pathFor(type, name));
      configs.push({ kind: type, name, content: entry.yaml_source ?? entry.payload });
    }
    if (!configs.length) throw uiError(msg("emptyBackup"));
    download("tg-signer-configs.json", jsonText({ version: 1, configs }), "application/json");
  }

  async function restore(text) {
    const data = parseJson(text);
    if (data.version !== 1 || !Array.isArray(data.configs) || !data.configs.length) {
      throw uiError(msg("backupInvalid"));
    }
    const drafts = data.configs.map(({ kind, name, content }) => ({
      path: pathFor(kind, name.trim()), body: content, label: kind + "/" + name,
    }));
    if (new Set(drafts.map((item) => item.path)).size !== drafts.length) throw uiError(msg("backupDuplicates"));
    const existing = new Set((await loadAllConfigs()).flat().map((item) => pathFor(item.kind, item.name)));
    const conflicts = drafts.filter(({ path }) => existing.has(path));
    const overwrite = conflicts.length && confirm(msg("overwriteConflicts", conflicts.length));
    const chosen = drafts.filter(({ path }) => overwrite || !existing.has(path));
    if (!chosen.length) return toast(msg("nothingToRestore"));
    if (!confirm(msg("confirmRestore", chosen.length))) return;
    // 整份备份先校验，再逐份恢复。遇到在用配置时给出具体名称。
    for (const { path, body, label } of chosen) {
      try {
        await api(path + "/validate", { method: "POST", body });
      } catch (error) {
        throw uiError(msg("restoreInvalid", label, errorMessage(error)));
      }
    }
    const failed = [];
    for (const { path, body, label } of chosen) {
      try {
        await api(path, { method: "PUT", body });
      } catch (error) {
        failed.push(join([label, errorMessage(error)], " · "));
        if (error.status === 401) break;
      }
    }
    if (failed.length) alert([msg("restoreFailed"), ...failed].join("\n"));
    else toast(msg("restored", chosen.length));
    await refresh(kind);
  }

  async function importFile(file) {
    const id = request;
    const text = await file.text();
    if (id !== request) return;
    if (fileInput.dataset.action === "restore") return restore(text);
    const isYaml = /\.ya?ml$/i.test(file.name);
    if (isYaml && kind !== "automation") throw uiError(msg("yamlImport"));
    const body = isYaml ? text : parseJson(text);
    const result = await api(pathFor(kind, "draft") + "/validate", { method: "POST", body });
    if (id !== request) return;
    newConfig();
    nameField.value = file.name.replace(/\.[^.]+$/, "");
    editor.value = isYaml ? text : jsonText(result.payload);
    display(isYaml ? "yaml" : mode);
    setText(status, msg("imported"));
  }

  function action(run) {
    return async () => {
      const id = request;
      try {
        clearProblem();
        layout.inert = editor.readOnly = true;
        await run();
      } catch (error) {
        if (id === request) {
          const cronFields = $$('.schedule-editor input[type="text"]', form);
          if (error.code === "invalid_schedule" && cronFields.length === 1) {
            markProblem(cronFields[0], msg("invalidCron"));
          }
          setText(status, errorMessage(error));
          if (!problem.isConnected) toast(errorMessage(error), true);
        }
      } finally {
        if (id === request) layout.inert = editor.readOnly = false;
      }
    };
  }

  for (const type of ["form", "json", "yaml"]) {
    $("#" + type + "-mode").onclick = action(() => changeMode(type));
  }
  $("#preview-config").onclick = action(async () => {
    const id = request;
    const { path, body } = validatedDraft(false);
    const { payload } = await api(path + "/validate", { method: "POST", body });
    if (request === id) simulate(api, kind, payload);
  });
  $("#trigger-status").onclick = () => showTriggers(api, pathFor(kind, selected));
  $("#run-config").onclick = action(() => launch(true));
  $("#start-config").onclick = action(() => launch(false));
  $("#new-config").onclick = () => { if (confirmDiscard()) newConfig(); };
  $("#save-config").onclick = action(save);
  $("#delete-config").onclick = action(remove);
  $("#rename-config").onclick = action(rename);
  $("#copy-config").onclick = copy;
  $("#validate-config").onclick = action(async () => {
    const { path, body } = validatedDraft(false);
    await api(path + "/validate", { method: "POST", body });
    setText(status, msg("validDraft"));
    toast(msg("validDraft"));
  });
  $("#export-config").onclick = action(() => {
    const { name, body } = validatedDraft();
    download(name + (mode === "yaml" ? ".yaml" : ".json"), typeof body === "string" ? body : jsonText(body));
  });
  $("#backup-configs").onclick = action(backup);
  for (const [selector, operation] of [["#import-config", "import"], ["#restore-configs", "restore"]]) {
    $(selector).onclick = () => {
      if (!confirmDiscard()) return;
      fileInput.dataset.action = operation;
      fileInput.value = "";
      fileInput.click();
    };
  }
  fileInput.onchange = action(() => fileInput.files.length && importFile(fileInput.files[0]));
  nameField.oninput = editor.oninput = updateDraft;
  editor.onscroll = () => { $("#editor-gutter").scrollTop = editor.scrollTop; };
  return { refresh, leave, confirmDiscard, dirty };
}
