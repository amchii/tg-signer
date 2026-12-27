function chatTitle(chat) {
  return chat.title || [chat.first_name, chat.last_name].filter(Boolean).join(" ");
}

function chatLabel(chat) {
  return [chatTitle(chat), chat.username && "@" + chat.username, chat.id].filter(Boolean).join(" · ");
}

const CHAT_TYPES = {
  PRIVATE: "私聊", BOT: "机器人", GROUP: "群组", SUPERGROUP: "超级群组",
  FORUM: "论坛群", CHANNEL: "频道", DIRECT: "私信",
};

function cachedChats(api, account) {
  return api("/api/v1/chats?" + new URLSearchParams({ account }));
}

export function createRecentChatsDialog({ $, api, element }) {
  const dialog = $("#recent-chats-dialog");
  const search = $("#recent-chats-search");
  const refresh = $("#recent-chats-refresh");
  const status = $("#recent-chats-status");
  const list = $("#recent-chats-list");
  let current;

  function filter() {
    const { chats, updated_at } = current;
    const query = search.value.trim().toLowerCase();
    const matches = chats.filter((chat) => chatLabel(chat).toLowerCase().includes(query));
    list.replaceChildren(...matches.map((chat) => {
      const type = chat.is_forum ? "FORUM" : String(chat.type).split(".").pop().toUpperCase();
      return element("li", {},
        element("div", {},
          element("strong", {}, chatTitle(chat) || "未命名对话"),
          element("small", {}, [chat.username && "@" + chat.username, "ID " + chat.id].filter(Boolean).join(" · "))),
        element("span", {}, CHAT_TYPES[type] || "对话"));
    }));
    const summary = matches.length ? `共 ${matches.length} 个对话`
      : chats.length ? "没有匹配的对话" : "暂无最近对话";
    status.textContent = updated_at
      ? `${summary} · 上次更新 ${new Date(updated_at).toLocaleString("zh-CN", { hour12: false })}`
      : summary;
  }

  search.oninput = filter;
  $(".dialog-close", dialog).onclick = () => dialog.close();
  dialog.onclose = () => {
    current = null;
    list.replaceChildren();
    search.value = "";
  };
  return (account) => {
    let pending;

    async function read(force) {
      if (!force) {
        const cached = await cachedChats(api, account);
        if (cached.updated_at) return cached;
      }
      const chats = await api("/api/v1/chats/refresh", { method: "POST", body: { account } });
      const saved = await cachedChats(api, account);
      return saved.updated_at ? saved : { chats };
    }

    async function load(force) {
      const view = current;
      refresh.disabled = search.readOnly = true;
      status.textContent = force ? "正在从 Telegram 获取最近对话…" : "正在加载最近对话…";
      try {
        pending ??= read(force).finally(() => { pending = null; });
        const snapshot = await pending;
        if (current !== view) return;
        Object.assign(view, snapshot);
        filter();
      } catch (error) {
        if (current !== view) return;
        if (error.status === 401) dialog.close();
        status.textContent = "获取失败，" + error.message;
      } finally {
        if (current === view) {
          refresh.disabled = false;
          search.readOnly = !view.chats.length;
        }
      }
    }

    return () => {
      current = { chats: [] };
      $("#recent-chats-title").textContent = account + " · 最近对话";
      refresh.onclick = () => load(true);
      dialog.showModal();
      load(false);
    };
  };
}

export function createChatPicker({ $, api, element, populateAccounts, folderOptions }) {
  const dialog = $("#chat-dialog");
  const account = $("#chat-account");
  const source = $("#chat-source");
  const search = $("#chat-search");
  const list = $("#chat-list");
  const topics = $("#chat-topic");
  const status = $("#chat-status");
  const submit = $("#choose-chat");
  const refresh = $("#refresh-chats");
  const folders = $("#refresh-chat-folders");
  let chats, selected, onPick, withTopics;
  let request = 0;

  function resetSelection() {
    selected = null;
    submit.disabled = true;
    topics.replaceChildren(element("option", { value: "" }, "不指定话题"));
    $("#topic-field").hidden = true;
  }

  function filter() {
    resetSelection();
    const query = search.value.toLowerCase().trim();
    const items = chats.map((chat, index) => {
      const text = chatLabel(chat);
      if (text.toLowerCase().includes(query)) return element("option", { value: index }, text);
    }).filter(Boolean);
    list.replaceChildren(...items);
    list.selectedIndex = -1;
    status.textContent = items.length ? `共 ${items.length} 个对话，选中一项后确认。`
      : chats.length ? "没找到？试试用户名、刷新对话或切换文件夹。"
        : "没有找到对话。可先在 Telegram 打开目标对话，再点「刷新对话」。";
  }

  async function load({ loadFolders = false, refreshFolders = false } = {}) {
    const id = ++request;
    const name = account.value;
    const origin = source.value;
    resetSelection();
    search.value = "";
    list.replaceChildren();
    chats = [];
    refresh.disabled = folders.disabled = source.disabled = search.disabled = true;
    if (loadFolders) source.replaceChildren();
    if (!name) {
      status.textContent = account.options.length > 1 ? "请选择账户" : "请先前往「账户」登录 Telegram。";
      return;
    }
    status.textContent = "正在加载…";
    try {
      if (loadFolders || refreshFolders) {
        const snapshot = refreshFolders
          ? await api("/api/v1/folders/refresh", { method: "POST", body: { account: name } })
          : await api("/api/v1/folders?" + new URLSearchParams({ account: name }));
        if (id !== request) return;
        source.replaceChildren(element("option", { value: "cache" }, "最近对话（本地缓存）"),
          element("option", { value: "" }, "最近 50 个对话"), ...folderOptions(snapshot.folders));
        if (refreshFolders && [...source.options].some((o) => o.value === origin && !o.disabled)) {
          source.value = origin;
        }
      }
      if (source.value === "cache") {
        const cached = await cachedChats(api, name);
        if (id !== request) return;
        chats = cached.chats;
        if (loadFolders && !cached.updated_at) source.value = "";
      }
      if (source.value !== "cache") {
        status.textContent = "正在从 Telegram 读取对话…";
        const result = await api("/api/v1/chats/refresh", {
          method: "POST", body: { account: name, folder: source.value || null },
        });
        if (id !== request) return;
        chats = result;
      }
      filter();
    } catch (error) {
      if (id === request) status.textContent = error.message;
    } finally {
      if (id === request) refresh.disabled = folders.disabled = source.disabled = search.disabled = false;
    }
  }

  account.onchange = () => load({ loadFolders: true });
  source.onchange = () => load();
  folders.onclick = () => load({ refreshFolders: true });
  refresh.onclick = () => {
    if (source.value === "cache") source.value = "";
    load();
  };
  search.oninput = filter;
  list.onchange = async () => {
    resetSelection();
    const chat = chats[list.value];
    if (!chat) return;
    selected = chat;
    submit.disabled = false;
    status.textContent = "";
    if (!withTopics || (!chat.is_forum && !String(chat.type).toLowerCase().includes("forum"))) return;
    $("#topic-field").hidden = false;
    status.textContent = "正在获取话题…";
    try {
      const query = new URLSearchParams({ account: account.value, chat_id: chat.id, limit: 200 });
      const data = await api("/api/v1/actions/topics?" + query);
      if (selected !== chat) return;
      for (const topic of data.topics) {
        topics.append(element("option", { value: topic.id }, `${topic.name} · ${topic.id}`));
      }
      status.textContent = data.topics.length ? "" : "未获取到可用话题。";
    } catch (error) {
      if (selected === chat) status.textContent = error.message;
    }
  };
  submit.onclick = () => {
    const target = {
      chat_id: selected.id,
      name: chatTitle(selected),
      message_thread_id: Number(topics.value) || null,
    };
    onPick(target, { account: account.value, folder: source.value === "cache" ? "" : source.value });
    dialog.close();
  };
  $(".dialog-close", dialog).onclick = $("#cancel-chat").onclick = () => dialog.close();
  dialog.onclose = () => { request++; resetSelection(); };

  return async (accounts, previous, callback, options = {}) => {
    withTopics = options.topics ?? true;
    $("#chat-title").textContent = options.title || "选择签到对话";
    submit.textContent = options.title ? "选用对话" : "添加对话";
    populateAccounts(account, accounts);
    if (accounts.accounts.length === 1) account.value = accounts.accounts[0];
    if (accounts.accounts.includes(previous)) account.value = previous;
    onPick = callback;
    dialog.showModal();
    await load({ loadFolders: true });
  };
}
