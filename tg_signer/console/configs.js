import { $, $$, element, download, jsonText, previewSchedule } from "./ui.js";
import { newChat, renderSignerForm } from "./signer-form.js";
import { renderRules } from "./rule-form.js";
import { pickMember, simulate, showTriggers } from "./rule-dialogs.js";

const templates = {
  signer: { _version: 3, chats: [], sign_at: "0 6 * * *", random_seconds: 0, sign_interval: 1 },
  monitor: { match_cfgs: [] },
  automation: { rules: [] },
};

function pathFor(kind, name) {
  if (!Object.hasOwn(templates, kind) || !name || name === "." || name === ".." || /[\\/]/.test(name)) {
    throw new Error("请检查配置类型和名称");
  }
  return "/api/v1/configs/" + kind + "/" + encodeURIComponent(name);
}

export function createConfigs({ api, toast, pickChat, openTaskDialog, loadConfigNames, loadAllConfigs }) {
  const layout = $(".config-layout");
  const loadError = $("#config-load-error");
  const editor = $("#config-editor");
  const nameField = $("#config-name");
  const form = $("#signer-form");
  const status = $("#config-status");
  const fileInput = $("#config-file");
  let kind, selected, entries = [], discovery;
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
    return !dirty() || confirm("当前配置有未保存修改，确定放弃这些修改吗？");
  }

  function leave() {
    request++;
    layout.inert = editor.readOnly = false;
    nameField.value = editor.value = originalText = "";
    originalYaml = yamlDraft = null;
    mode = null;
    form.replaceChildren();
  }

  function updateDraft() {
    const changed = dirty();
    $("#dirty-indicator").hidden = !changed;
    if (changed) status.textContent = "修改尚未保存";
    const lines = editor.value.split("\n").length;
    $("#editor-gutter").textContent = Array.from({ length: lines }, (_, i) => i + 1).join("\n");
  }

  function writeDraft(data) {
    editor.value = jsonText(data);
    updateDraft();
  }

  function readDraft() {
    if (mode === "yaml") return editor.value;
    if ($(".json-field:invalid", form)) throw new Error("请先修正表单中的 JSON 格式");
    const payload = JSON.parse(editor.value);
    if (!payload || Array.isArray(payload) || typeof payload !== "object") {
      throw new Error("配置顶层必须是 JSON 对象");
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
    if (!buttons.length) buttons.push(element("p", { className: "toolbar-note" }, "暂无配置，填写右侧内容后保存。"));
    $("#config-list").replaceChildren(...buttons);
  }

  const previewCron = (expression, daily) => previewSchedule(api, expression, daily);

  async function chooseChat(callback) {
    const id = request;
    try {
      const accounts = await api("/api/v1/accounts");
      if (id !== request) return;
      await pickChat(accounts, discovery?.account, (chat, source) => {
        discovery = source;
        callback(chat);
      }, { title: "选择对话", topics: false });
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function chooseMembers(chat, callback) {
    const id = request;
    try {
      const accounts = await api("/api/v1/accounts");
      if (id !== request) return;
      if (!accounts.accounts.length) throw new Error("请先添加 Telegram 账户");
      pickMember(api, accounts, discovery?.account, chat, callback);
    } catch (error) {
      toast(error.message, true);
    }
  }

  function display(next) {
    if (next === "form") {
      const config = JSON.parse(editor.value);
      if (kind !== "signer") {
        renderRules(form, kind, config, { changed: writeDraft, chooseChat, chooseMembers, previewCron });
      } else if (!Array.isArray(config.chats) || config.chats.some((chat) => !Array.isArray(chat?.actions))) {
        throw new Error("请检查 JSON 中的 chats 和 actions 列表");
      } else renderSignerForm(form, config, { element, changed: writeDraft, pick: addChat, previewCron });
    } else {
      form.replaceChildren();
    }
    mode = next;
    loadError.hidden = true;
    $(".editor-panel").hidden = false;
    $("#delete-config").disabled = $("#rename-config").disabled = !selected;
    $("#run-config").hidden = kind !== "signer";
    $("#preview-config").hidden = kind === "signer";
    $("#trigger-status").hidden = kind !== "automation" || !selected;
    $("#yaml-mode").hidden = kind !== "automation";
    for (const type of ["form", "json", "yaml"]) {
      $("#" + type + "-mode").classList.toggle("is-active", mode === type);
    }
    form.hidden = mode !== "form";
    $(".editor-wrap").hidden = !form.hidden;
    editor.setAttribute("aria-label", mode === "yaml" ? "YAML 配置内容" : "JSON 配置内容");
    $("#config-note").textContent = kind === "automation"
      ? "新配置按提交格式保存，已有配置沿用原文件格式。编辑 YAML 原文可保留注释。"
      : "复制和备份只包含任务配置，不含账户、记录和运行状态。";
    updateDraft();
  }

  function setDraft(entry = null) {
    selected = entry?.name || null;
    nameField.value = selected || "";
    nameField.readOnly = Boolean(selected);
    originalText = jsonText(entry?.payload || templates[kind]);
    originalYaml = entry?.yaml_source ?? null;
    yamlDraft = originalYaml !== null ? { text: originalText, source: originalYaml } : null;
    editor.value = originalYaml ?? originalText;
    display(originalYaml !== null ? "yaml" : preferred[kind]);
    status.textContent = !selected ? "新配置尚未保存"
      : entry.updated_from_old ? "已迁移为当前配置格式" : "配置已加载";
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
        const list = await loadConfigNames(kind);
        if (id !== request) return;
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
      $("strong", loadError).textContent = name ? "无法加载配置「" + name + "」" : "无法加载配置列表";
      $("span", loadError).textContent = error.message;
      loadError.hidden = false;
    } finally {
      if (id === request) layout.inert = editor.readOnly = false;
    }
  }

  async function changeMode(next) {
    if (next === mode) return;
    if ($(".json-field:invalid", form)) throw new Error("请先修正表单中的 JSON 格式");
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

  async function addChat(index) {
    const id = request;
    try {
      const accounts = await api("/api/v1/accounts");
      if (id !== request) return;
      await pickChat(accounts, discovery?.account, (target, source) => {
        discovery = source;
        const config = readDraft();
        if (index === undefined) config.chats.push(newChat(target));
        else Object.assign(config.chats[index], target);
        writeDraft(config);
        display(mode);
        const cards = $$(".signer-chat");
        cards[index ?? cards.length - 1].scrollIntoView({ block: "nearest" });
      });
    } catch (error) {
      if (id === request) toast(error.message, true);
    }
  }

  function validatedDraft() {
    const name = nameField.value.trim();
    if (!name) throw new Error("请输入配置名称");
    const body = readDraft();
    if (mode === "form" && kind === "signer") {
      if (!body.chats.length) throw new Error("请至少添加一个签到对话");
      if (body.chats.some((chat) => !chat.actions.length)) throw new Error("请为每个对话添加签到动作");
    }
    if (mode === "form") {
      const invalid = $(":invalid", form);
      if (invalid) {
        layout.inert = false;
        const details = invalid.closest("details");
        if (details) details.open = true;
        invalid.reportValidity();
        throw new Error("请检查" + invalid.getAttribute("aria-label"));
      }
    }
    return { name, body, path: pathFor(kind, name) };
  }

  async function save() {
    const id = request;
    const { name, body, path } = validatedDraft();
    if (!selected && entries.some((entry) => entry.name === name)
        && !confirm("已存在配置 " + name + "，确定覆盖吗？")) return;
    const tasks = await api("/api/v1/tasks");
    if (id !== request) return;
    const active = tasks.filter((task) => task.kind === kind && task.task_name === name
      && ["running", "starting", "stopping"].includes(task.status));
    if (active.some((task) => task.mode === "one_shot" || task.status === "stopping")) {
      throw new Error("请等待一次性任务或停止中的任务结束后再保存");
    }
    if (active.length) {
      const warning = kind === "automation" ? "启动触发器将再次执行。" : "";
      if (!confirm("配置正在使用。保存并重启 " + active.length + " 个运行中持久任务？已暂停的任务将保持暂停。" + warning)) return;
    }
    const content = selected && yamlDraft?.text === editor.value ? yamlDraft.source : body;
    const entry = await api(path + (active.length ? "?restart=true" : ""), { method: "PUT", body: content });
    if (id !== request) return;
    const list = await loadConfigNames(kind);
    if (id !== request) return;
    entries = list;
    setDraft(entry);
    status.textContent = "配置已保存";
    toast("配置 " + name + " 已保存");
    return name;
  }

  async function launch(oneShot) {
    let name = selected;
    if (!name || dirty()) {
      if (!confirm("启动前需要保存当前配置，保存并继续吗？")) return;
      name = await save();
    }
    if (name) await openTaskDialog(oneShot, name, { kind, ...discovery });
  }

  async function rename() {
    if (!selected || !confirmDiscard()) return;
    const name = prompt("输入新名称，关联的签到记录或自动化状态将一起移动。", selected)?.trim();
    if (!name || name === selected) return;
    const id = request;
    await api(pathFor(kind, selected) + "/rename", { method: "POST", body: { name } });
    if (id !== request) return;
    selected = name;
    await refresh(kind);
    toast("已重命名为 " + name);
  }

  async function remove() {
    if (!selected || !confirm("确定删除配置「" + selected + "」？此操作不可撤销。")) return;
    const id = request;
    await api(pathFor(kind, selected), { method: "DELETE" });
    if (id !== request) return;
    toast("已删除配置 " + selected);
    selected = null;
    await refresh(kind);
  }

  function copy() {
    const name = prompt("为当前草稿的副本命名", nameField.value + "-copy")?.trim();
    if (!name) return;
    selected = null;
    nameField.readOnly = false;
    nameField.value = name;
    $("#delete-config").disabled = $("#rename-config").disabled = true;
    $("#trigger-status").hidden = true;
    renderList();
    updateDraft();
    nameField.focus();
  }

  async function backup() {
    if (!confirm("将下载全部已保存的任务配置，可能包含推送密钥或请求头。请妥善保管备份文件。")) return;
    const configs = [];
    for (const { kind: type, name } of (await loadAllConfigs()).flat()) {
      const entry = await api(pathFor(type, name));
      configs.push({ kind: type, name, content: entry.yaml_source ?? entry.payload });
    }
    if (!configs.length) throw new Error("暂无可备份的配置");
    download("tg-signer-configs.json", jsonText({ version: 1, configs }), "application/json");
  }

  async function restore(text) {
    const data = JSON.parse(text);
    if (data.version !== 1 || !Array.isArray(data.configs) || !data.configs.length) {
      throw new Error("请选择由「全部备份」生成的 JSON 文件");
    }
    const drafts = data.configs.map(({ kind, name, content }) => ({
      path: pathFor(kind, name.trim()), body: content, label: kind + "/" + name,
    }));
    if (new Set(drafts.map((item) => item.path)).size !== drafts.length) throw new Error("备份中存在同名配置，请先检查文件");
    const existing = new Set((await loadAllConfigs()).flat().map((item) => pathFor(item.kind, item.name)));
    const conflicts = drafts.filter(({ path }) => existing.has(path));
    const overwrite = conflicts.length && confirm("有 " + conflicts.length + " 个同名配置。确定覆盖？取消将跳过同名配置。");
    const chosen = drafts.filter(({ path }) => overwrite || !existing.has(path));
    if (!chosen.length) return toast("没有需要恢复的配置");
    if (!confirm("将恢复 " + chosen.length + " 个配置，不会启动任务。确定继续？")) return;
    // 整份备份先校验，再逐份恢复。遇到在用配置时给出具体名称。
    for (const { path, body, label } of chosen) {
      try {
        await api(path + "/validate", { method: "POST", body });
      } catch (error) {
        throw new Error(label + " 校验未通过，未写入任何配置。" + error.message);
      }
    }
    const failed = [];
    for (const { path, body, label } of chosen) {
      try {
        await api(path, { method: "PUT", body });
      } catch (error) {
        failed.push(label + " · " + error.message);
        if (error.status === 401) break;
      }
    }
    if (failed.length) alert("以下配置未能恢复\n" + failed.join("\n"));
    else toast("已恢复 " + chosen.length + " 个配置");
    await refresh(kind);
  }

  async function importFile(file) {
    const id = request;
    const text = await file.text();
    if (id !== request) return;
    if (fileInput.dataset.action === "restore") return restore(text);
    const isYaml = /\.ya?ml$/i.test(file.name);
    if (isYaml && kind !== "automation") throw new Error("请在自动化页导入 YAML 文件");
    const body = isYaml ? text : JSON.parse(text);
    const result = await api(pathFor(kind, "draft") + "/validate", { method: "POST", body });
    if (id !== request) return;
    newConfig();
    nameField.value = file.name.replace(/\.[^.]+$/, "");
    editor.value = isYaml ? text : jsonText(result.payload);
    display(isYaml ? "yaml" : mode);
    status.textContent = "已导入草稿，确认名称和内容后保存";
  }

  function action(run) {
    return async () => {
      const id = request;
      try {
        layout.inert = editor.readOnly = true;
        await run();
      } catch (error) {
        if (id === request) {
          status.textContent = error.message;
          toast(error.message, true);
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
    const { payload } = await api(pathFor(kind, "draft") + "/validate", { method: "POST", body: readDraft() });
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
    const { path, body } = validatedDraft();
    await api(path + "/validate", { method: "POST", body });
    status.textContent = "配置校验通过";
    toast(status.textContent);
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
