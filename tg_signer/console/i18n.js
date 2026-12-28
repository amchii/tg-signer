import zh from "./zh-CN.js";
import en from "./en.js";

const catalogs = { "zh-CN": zh, en };
const storageKey = "tg-signer-language";
const preferred = localStorage.getItem(storageKey);
let language = Object.hasOwn(catalogs, preferred) ? preferred
  : navigator.language.toLowerCase().startsWith("zh") ? "zh-CN" : "en";

// 文案和普通字符串分开。用户输入、对话名、日志等原始数据不参与翻译。
class Message {
  constructor(format) {
    this.format = format;
  }

  toString() {
    return this.format(language);
  }
}

export const localized = (format) => new Message(format);

export function msg(key, ...values) {
  return localized((lang) => catalogs[lang][key].replace(/\{(\d+)\}/g, (_, i) => String(values[i])));
}

// t 立即取当前语言的字符串，用于示例数据和 localized 内部的文本拼接。
export const t = (key, ...values) => String(msg(key, ...values));

export function join(parts, separator = "") {
  return localized(() => parts.join(separator));
}

// 在文本节点和属性上记录更新操作。切换语言不重建表单，移除的节点可随时回收。
const bindings = new WeakMap();

export function textNode(value) {
  const node = document.createTextNode(String(value));
  if (value instanceof Message) bindings.set(node, value);
  return node;
}

export function setText(node, value) {
  if (value instanceof Message) node.replaceChildren(textNode(value));
  else node.textContent = value;
}

function bindField(node, key, value, apply) {
  apply(value);
  if (!(value instanceof Message)) {
    bindings.get(node)?.delete(key);
    return;
  }
  if (!bindings.has(node)) bindings.set(node, new Map());
  bindings.get(node).set(key, () => apply(String(value)));
}

export function setAttr(node, name, value) {
  bindField(node, name, value, (text) => node.setAttribute(name, text));
}

export function setValidity(node, value) {
  bindField(node, "validity", value, (text) => node.setCustomValidity(text));
}

function translate(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const binding = bindings.get(node);
    if (!binding) continue;
    if (node.nodeType === Node.TEXT_NODE) node.data = String(binding);
    else binding.forEach((update) => update());
  }
}

export function languageSwitch() {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "language-switch";
  setText(button, localized((lang) => lang === "en" ? "中文" : "English"));
  setAttr(button, "lang", localized((lang) => lang === "en" ? "zh-CN" : "en"));
  button.onclick = () => {
    language = button.lang;
    localStorage.setItem(storageKey, language);
    document.documentElement.lang = language;
    translate(document);
    translate(document.querySelector("#auth-template").content);
  };
  return button;
}

export function initLanguage(authLayer) {
  document.documentElement.lang = language;
  for (const root of [document, authLayer]) {
    for (const el of root.querySelectorAll("[data-i18n]")) setText(el, msg(el.dataset.i18n));
    for (const name of ["aria-label", "placeholder"]) {
      const attr = "data-i18n-" + name;
      for (const el of root.querySelectorAll("[" + attr + "]")) setAttr(el, name, msg(el.getAttribute(attr)));
    }
  }
  document.querySelector("#refresh-page").before(languageSwitch());
  authLayer.querySelector(".auth-mark").before(languageSwitch());
  for (const close of document.querySelectorAll(".dialog-close")) close.before(languageSwitch());
}

export function displayDate(value, options = {}) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return localized((lang) => date.toLocaleString(lang, { hour12: false, ...options }));
}

export function uiError(label) {
  return Object.assign(new Error(String(label)), { label });
}

export function errorMessage(error) {
  return error.label ?? error.message ?? String(error);
}

// 一些 API 错误共用错误码，历史任务的 error / warning 只有文本。
// 仅在这些字段匹配已知格式，保留原始参数和未识别的诊断信息。
const serverLabels = new Map();
const details = [];
for (const [key, text] of Object.entries(zh)) {
  if (!key.startsWith("detail_") && !key.startsWith("api_")) continue;
  if (!text.includes("{0}")) {
    serverLabels.set(text, key);
    continue;
  }
  const pattern = text.split(/\{\d+\}/).map((part) =>
    part.replace(/[.*+?^{}()|[\]\\]/g, "\\$&")).join("(.*?)");
  details.push([key, new RegExp("^" + pattern + "$")]);
}

export function serverMessage(message, code) {
  const exact = serverLabels.get(message);
  if (exact) return msg(exact);
  for (const [key, pattern] of details) {
    const match = pattern.exec(message);
    if (match) return msg(key, ...match.slice(1));
  }
  const key = "api_" + code;
  if (!Object.hasOwn(en, key)) return message;
  return localized((lang) => lang === "en" ? en[key] : message);
}
