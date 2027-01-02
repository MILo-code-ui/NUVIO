"use strict";

/* NUVIO frontend: plain JavaScript, organized by responsibility. */
const API_BASE = (document.querySelector('meta[name="nuvio-api-url"]')?.content || "").replace(/\/$/, "");
const state = {
  user: null,
  conversations: [],
  activeConversationId: null,
  guestMessages: [],
  busy: false,
  authMode: "login",
  backendReady: false,
  modelReady: false
};

const elements = {};
document.addEventListener("DOMContentLoaded", initializeApp);

function cacheElements() {
  const ids = [
    "sidebar", "new-chat", "conversation-list", "backend-status", "account-button",
    "top-account-button", "toggle-sidebar", "model-select", "chat-scroll", "welcome",
    "messages", "typing-indicator", "message-end", "composer-form", "message-input",
    "send-button", "notice", "guest-note", "guest-signin", "auth-dialog", "auth-form",
    "close-auth", "auth-title", "auth-description", "username", "password", "auth-error",
    "auth-submit", "auth-switch", "auth-switch-copy", "practice-open", "practice-dialog",
    "practice-form", "practice-close", "practice-progress", "practice-topic",
    "practice-question", "practice-options", "practice-feedback", "practice-submit", "practice-next"
  ];
  ids.forEach(id => { elements[id] = document.getElementById(id); });
}

async function initializeApp() {
  cacheElements();
  bindEvents();
  renderMessages();
  await checkBackend();
  if (state.backendReady) await loadModelCatalog();
  await restoreSession();
  resizeComposer();
}

function bindEvents() {
  elements["composer-form"].addEventListener("submit", handleMessageSubmit);
  elements["message-input"].addEventListener("input", resizeComposer);
  elements["message-input"].addEventListener("keydown", handleComposerKeys);
  elements["new-chat"].addEventListener("click", startNewChat);
  elements["top-account-button"].addEventListener("click", handleAccountButton);
  elements["guest-signin"].addEventListener("click", openAuthDialog);
  elements["toggle-sidebar"].addEventListener("click", toggleSidebar);
  elements["close-auth"].addEventListener("click", closeAuthDialog);
  elements["auth-form"].addEventListener("submit", handleAuthSubmit);
  elements["auth-switch"].addEventListener("click", toggleAuthMode);
  elements["conversation-list"].addEventListener("click", handleConversationClick);
  elements["practice-open"].addEventListener("click", openPractice);
  elements["practice-close"].addEventListener("click", () => elements["practice-dialog"].close());
  elements["practice-next"].addEventListener("click", loadPracticeQuestion);
  elements["practice-form"].addEventListener("submit", submitPracticeAnswer);
  document.querySelectorAll("[data-prompt]").forEach(button => {
    button.addEventListener("click", () => {
      elements["message-input"].value = button.dataset.prompt;
      resizeComposer();
      elements["message-input"].focus();
    });
  });
}

async function apiRequest(path, options = {}) {
  const response = await fetch(`${API_BASE}/api${path}`, {
    ...options,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) }
  });
  const contentType = response.headers.get("content-type") || "";
  let data = {};
  if (contentType.includes("application/json")) {
    try { data = await response.json(); } catch { data = {}; }
  }
  if (!response.ok) {
    if (response.status === 405) throw new Error("The server does not recognize this API route. Check that the backend URL points to the current FastAPI deployment.");
    if (response.status === 404 && !data.detail) throw new Error("The API route was not found. Check the backend URL in index.html.");
    throw new Error(data.detail || `NUVIO request failed (${response.status}).`);
  }
  if (!contentType.includes("application/json")) throw new Error("The backend returned an unexpected response. Check the API URL.");
  return data;
}

/** Connect the browser frontend to the Python FastAPI backend. */
async function connectPython() {
  if (!API_BASE) {
    throw new Error("Python backend URL is not configured. Set the nuvio-api-url meta tag in index.html.");
  }
  return apiRequest("/health");
}

async function checkBackend() {
  setBackendStatus("Checking connection…", "checking");
  try {
    const health = await connectPython();
    state.backendReady = true;
    if (health.model_ready) {
      setBackendStatus("AI service ready", "online");
      showNotice("NUVIO is connected and ready.", "success");
    } else {
      setBackendStatus("Backend online · AI not configured", "checking");
      showNotice("The backend is online, but an AI provider has not been configured yet.", "warning");
    }
  } catch (error) {
    state.backendReady = false;
    setBackendStatus(API_BASE ? "Backend unavailable" : "Backend URL not set", "offline");
    showNotice(API_BASE ? error.message : "Chat is ready to use when the backend is connected. Set the API URL in the meta tag in index.html.", "warning");
  }
}

async function loadModelCatalog() {
  const select = elements["model-select"];
  try {
    const data = await apiRequest("/models");
    const available = (data.models || []).filter(model => model.available);
    select.replaceChildren();
    if (!available.length) {
      const option = document.createElement("option");
      option.value = "nuvio-core";
      option.textContent = "No AI provider connected";
      select.append(option);
      select.disabled = true;
      state.modelReady = false;
      elements["send-button"].disabled = true;
      showNotice("The backend is online, but no AI provider is configured. NUVIO cannot generate replies until a provider is connected securely on the backend.", "warning");
      return;
    }
    available.forEach(model => {
      const option = document.createElement("option");
      option.value = model.id;
      option.textContent = model.name;
      select.append(option);
    });
    select.disabled = false;
    state.modelReady = true;
    elements["send-button"].disabled = false;
    if (available.length > 1) select.value = available.some(model => model.id === "nuvio-core") ? "nuvio-core" : available[0].id;
  } catch (error) {
    state.modelReady = false;
    select.disabled = true;
    elements["send-button"].disabled = true;
    showNotice("Could not load the model list: " + error.message, "error");
  }
}
function setBackendStatus(label, status) {
  const dot = elements["backend-status"].querySelector(".status-dot");
  dot.className = `status-dot ${status === "online" ? "online" : status === "offline" ? "offline" : ""}`;
  elements["backend-status"].lastElementChild.textContent = label;
}

async function restoreSession() {
  if (!state.backendReady) {
    renderAccountControls();
    return;
  }
  try {
    const data = await apiRequest("/auth/me");
    state.user = data.user || null;
    renderAccountControls();
    if (state.user) await loadConversations();
  } catch {
    state.user = null;
    renderAccountControls();
  }
}

function renderAccountControls() {
  const label = state.user ? state.user.username : "Sign in / Create account";
  elements["account-button"].textContent = state.user ? "Sign out" : label;
  elements["top-account-button"].textContent = state.user ? state.user.username : "Sign in";
  elements["guest-note"].classList.toggle("hidden", Boolean(state.user));
  elements["account-button"].onclick = state.user ? signOut : openAuthDialog;
}

async function loadConversations() {
  try {
    const data = await apiRequest("/conversations");
    state.conversations = data.conversations || [];
    if (!state.activeConversationId && state.conversations.length) {
      state.activeConversationId = state.conversations[0].id;
    }
    renderConversationList();
    renderMessages();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

function renderConversationList() {
  const list = elements["conversation-list"];
  list.replaceChildren();
  if (!state.conversations.length) {
    list.innerHTML = '<p class="conversation-empty">No saved chats yet.</p>';
    return;
  }
  state.conversations.forEach(conversation => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `conversation-item ${conversation.id === state.activeConversationId ? "active" : ""}`;
    button.textContent = conversation.title || "New conversation";
    button.dataset.conversationId = conversation.id;
    list.append(button);
  });
}

function handleConversationClick(event) {
  const button = event.target.closest("[data-conversation-id]");
  if (!button) return;
  state.activeConversationId = button.dataset.conversationId;
  renderConversationList();
  renderMessages();
  closeSidebarOnMobile();
}

function getActiveConversation() {
  return state.conversations.find(item => item.id === state.activeConversationId) || null;
}

function renderMessages() {
  const messages = state.user ? (getActiveConversation()?.messages || []) : state.guestMessages;
  elements["welcome"].classList.toggle("hidden", messages.length > 0);
  elements["messages"].replaceChildren();
  messages.forEach(message => elements["messages"].append(createMessageElement(message)));
  elements["message-end"].scrollIntoView({ block: "end" });
}

function createMessageElement(message) {
  const article = document.createElement("article");
  article.className = `message ${message.role}`;
  const avatar = document.createElement("div");
  avatar.className = "message-avatar";
  avatar.textContent = message.role === "assistant" ? "N" : "Y";
  const body = document.createElement("div");
  body.className = "message-body";
  const name = document.createElement("div");
  name.className = "message-name";
  name.textContent = message.role === "assistant" ? "NUVIO" : "You";
  const content = document.createElement("div");
  content.className = "message-content";
  renderRichText(content, message.content);
  body.append(name, content);
  if (message.role === "assistant") {
    const actions = document.createElement("div");
    actions.className = "message-actions";
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "message-action";
    copy.textContent = "Copy";
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(String(message.content || ""));
        copy.textContent = "Copied";
        window.setTimeout(() => { copy.textContent = "Copy"; }, 1400);
      } catch { copy.textContent = "Copy unavailable"; }
    });
    actions.append(copy);
    body.append(actions);
  }
  article.append(avatar, body);
  return article;
}

/** Render safe Markdown using DOM nodes; never inject model HTML. */
function renderRichText(container, source) {
  const lines = String(source || "").replace(/\r\n?/g, "\n").split("\n");
  let paragraph = [];
  let list = null;
  let code = null;
  let language = "";
  const flushParagraph = () => {
    if (!paragraph.length) return;
    const p = document.createElement("p");
    appendInlineText(p, paragraph.join(" "));
    container.append(p);
    paragraph = [];
  };
  const flushList = () => { if (list) container.append(list); list = null; };
  const flushCode = () => {
    const block = document.createElement("div");
    block.className = "code-block";
    const header = document.createElement("div");
    header.className = "code-block-header";
    const label = document.createElement("span");
    label.textContent = language || "Code";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "message-action";
    button.textContent = "Copy code";
    const pre = document.createElement("pre");
    const codeNode = document.createElement("code");
    codeNode.textContent = code.join("\n");
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(codeNode.textContent);
        button.textContent = "Copied";
        window.setTimeout(() => { button.textContent = "Copy code"; }, 1400);
      } catch { button.textContent = "Copy unavailable"; }
    });
    header.append(label, button);
    pre.append(codeNode);
    block.append(header, pre);
    container.append(block);
    code = null;
    language = "";
  };
  for (const line of lines) {
    if (line.trimStart().slice(0, 3) === String.fromCharCode(96, 96, 96)) {
      flushParagraph();
      flushList();
      if (code === null) { code = []; language = line.trim().slice(3).trim(); }
      else flushCode();
      continue;
    }
    if (code !== null) { code.push(line); continue; }
    if (!line.trim()) { flushParagraph(); flushList(); continue; }
    const heading = line.match(/^(#{1,3})\s+(.+)$/);
    if (heading) {
      flushParagraph(); flushList();
      const node = document.createElement("h" + heading[1].length);
      appendInlineText(node, heading[2]);
      container.append(node);
      continue;
    }
    const unordered = line.match(/^\s*[-*]\s+(.+)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (unordered || ordered) {
      flushParagraph();
      const tag = ordered ? "ol" : "ul";
      if (!list || list.tagName.toLowerCase() !== tag) { flushList(); list = document.createElement(tag); }
      const item = document.createElement("li");
      appendInlineText(item, (unordered || ordered)[1]);
      list.append(item);
      continue;
    }
    flushList();
    paragraph.push(line.trim());
  }
  flushParagraph();
  flushList();
  if (code !== null) flushCode();
}

function appendInlineText(parent, text) {
  const pattern = /(\*\*[^*]+\*\*|\x60[^\x60]+\x60|\*[^*\n]+\*|https?:\/\/[^\s<]+)/g;
  let cursor = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > cursor) parent.append(document.createTextNode(text.slice(cursor, match.index)));
    const token = match[0];
    let node;
    if (token.startsWith("**")) { node = document.createElement("strong"); node.textContent = token.slice(2, -2); }
    else if (token.charCodeAt(0) === 96) { node = document.createElement("code"); node.textContent = token.slice(1, -1); }
    else if (token.startsWith("*")) { node = document.createElement("em"); node.textContent = token.slice(1, -1); }
    else {
      node = document.createElement("a");
      node.href = token;
      node.target = "_blank";
      node.rel = "noopener noreferrer";
      node.textContent = token;
    }
    parent.append(node);
    cursor = pattern.lastIndex;
  }
  if (cursor < text.length) parent.append(document.createTextNode(text.slice(cursor)));
}

async function handleMessageSubmit(event) {
  event.preventDefault();
  const text = elements["message-input"].value.trim();
  if (!text || state.busy) return;
  if (!state.modelReady) {
    showNotice("NUVIO is connected, but an AI provider is not configured yet.", "warning");
    return;
  }
  elements["message-input"].value = "";
  resizeComposer();
  await sendMessage(text);
}

async function sendMessage(text) {
  if (state.busy) return;
  setBusy(true);
  clearNotice();
  try {
    if (state.user) await sendAccountMessage(text);
    else await sendGuestMessage(text);
  } catch (error) {
    showNotice(error.message || "NUVIO could not respond. Please try again.", "error");
  } finally {
    setBusy(false);
    renderMessages();
  }
}

async function sendGuestMessage(text) {
  const history = [...state.guestMessages, { role: "user", content: text, createdAt: Date.now() }].slice(-24);
  state.guestMessages = history;
  renderMessages();
  const data = await apiRequest("/guest/chat", {
    method: "POST",
    body: JSON.stringify({
      messages: history.map(({ role, content }) => ({ role, content })),
      model_id: elements["model-select"].value
    })
  });
  state.guestMessages.push({ role: "assistant", content: data.answer, createdAt: Date.now() });
}

async function sendAccountMessage(text) {
  let conversation = getActiveConversation();
  if (!conversation) {
    const created = await apiRequest("/conversations", {
      method: "POST",
      body: JSON.stringify({ title: text.slice(0, 55) })
    });
    conversation = created.conversation;
    state.conversations.unshift(conversation);
    state.activeConversationId = conversation.id;
  }
  const data = await apiRequest("/chat", {
    method: "POST",
    body: JSON.stringify({
      conversation_id: conversation.id,
      message: text,
      model_id: elements["model-select"].value
    })
  });
  await loadConversations();
  const updated = getActiveConversation();
  if (updated && !updated.messages.some(item => item.role === "assistant" && item.content === data.answer)) {
    updated.messages.push({ role: "user", content: text }, { role: "assistant", content: data.answer });
  }
}

async function startNewChat() {
  clearNotice();
  if (!state.user) {
    state.guestMessages = [];
    renderMessages();
    elements["message-input"].focus();
    closeSidebarOnMobile();
    return;
  }
  try {
    const data = await apiRequest("/conversations", {
      method: "POST",
      body: JSON.stringify({ title: "New conversation" })
    });
    state.conversations.unshift(data.conversation);
    state.activeConversationId = data.conversation.id;
    renderConversationList();
    renderMessages();
  } catch (error) {
    showNotice(error.message, "error");
  }
  closeSidebarOnMobile();
}

function setBusy(isBusy) {
  state.busy = isBusy;
  elements["send-button"].disabled = isBusy || !state.modelReady;
  elements["message-input"].disabled = isBusy;
  elements["typing-indicator"].classList.toggle("hidden", !isBusy);
}

function resizeComposer() {
  const input = elements["message-input"];
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
}

function handleComposerKeys(event) {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    elements["composer-form"].requestSubmit();
  }
}

function showNotice(message, type = "warning") {
  elements["notice"].textContent = message;
  elements["notice"].className = `notice ${type === "error" ? "error" : ""}`;
}

function clearNotice() {
  elements["notice"].textContent = "";
  elements["notice"].classList.add("hidden");
}

function openAuthDialog() {
  if (!state.backendReady) {
    showNotice("Accounts are unavailable until the backend is connected.", "warning");
    return;
  }
  setAuthMode("login");
  elements["auth-dialog"].showModal();
}

function closeAuthDialog() {
  elements["auth-dialog"].close();
  elements["auth-error"].textContent = "";
}

function setAuthMode(mode) {
  state.authMode = mode;
  const registering = mode === "register";
  elements["auth-title"].textContent = registering ? "Create your account" : "Welcome back";
  elements["auth-description"].textContent = registering ? "Create an account to keep your conversations." : "Sign in to access your saved conversations.";
  elements["auth-submit"].textContent = registering ? "Create account" : "Sign in";
  elements["auth-switch-copy"].textContent = registering ? "Already have an account?" : "New to NUVIO?";
  elements["auth-switch"].textContent = registering ? "Sign in" : "Create an account";
  elements["password"].autocomplete = registering ? "new-password" : "current-password";
}

function toggleAuthMode() {
  setAuthMode(state.authMode === "login" ? "register" : "login");
  elements["auth-error"].textContent = "";
}

async function handleAuthSubmit(event) {
  event.preventDefault();
  const username = elements["username"].value.trim();
  const password = elements["password"].value;
  elements["auth-error"].textContent = "";
  elements["auth-submit"].disabled = true;
  try {
    const data = await apiRequest(`/auth/${state.authMode}`, {
      method: "POST",
      body: JSON.stringify({ username, password })
    });
    state.user = data.user;
    elements["password"].value = "";
    closeAuthDialog();
    renderAccountControls();
    state.guestMessages = [];
    state.activeConversationId = null;
    await loadConversations();
  } catch (error) {
    elements["auth-error"].textContent = error.message;
  } finally {
    elements["auth-submit"].disabled = false;
  }
}

async function signOut() {
  try { await apiRequest("/auth/logout", { method: "POST" }); }
  catch (error) { showNotice(error.message, "error"); return; }
  state.user = null;
  state.conversations = [];
  state.activeConversationId = null;
  state.guestMessages = [];
  renderConversationList();
  renderMessages();
  renderAccountControls();
}

function handleAccountButton() {
  if (state.user) signOut();
  else openAuthDialog();
}

let activePracticeTask = null;
let practiceAnswered = false;

async function openPractice() {
  if (!state.user) {
    showNotice("Sign in to save practice progress and XP.", "warning");
    openAuthDialog();
    return;
  }
  elements["practice-dialog"].showModal();
  await loadPracticeQuestion();
}

async function loadPracticeQuestion() {
  if (!state.user) return;
  elements["practice-feedback"].textContent = "";
  elements["practice-options"].replaceChildren();
  elements["practice-submit"].disabled = false;
  practiceAnswered = false;
  try {
    const data = await apiRequest("/practice/next");
    activePracticeTask = data.task;
    elements["practice-topic"].textContent = data.task.topic;
    elements["practice-question"].textContent = data.task.question;
    elements["practice-progress"].textContent =
      `XP ${data.progress.xp} · Correct ${data.progress.correct} · Incorrect ${data.progress.incorrect} · Streak ${data.progress.streak}`;
    data.task.options.forEach((option, index) => {
      const label = document.createElement("label");
      label.className = "field-label";
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "practice-answer";
      radio.value = option;
      radio.required = true;
      label.append(radio, document.createTextNode(" " + option));
      elements["practice-options"].append(label);
    });
  } catch (error) {
    elements["practice-feedback"].textContent = error.message;
  }
}

async function submitPracticeAnswer(event) {
  event.preventDefault();
  if (!activePracticeTask || practiceAnswered) return;
  const selected = elements["practice-options"].querySelector('input[name="practice-answer"]:checked');
  if (!selected) {
    elements["practice-feedback"].textContent = "Choose an answer first.";
    return;
  }
  elements["practice-submit"].disabled = true;
  try {
    const result = await apiRequest("/practice/answer", {
      method: "POST",
      body: JSON.stringify({ task_id: activePracticeTask.id, answer: selected.value })
    });
    practiceAnswered = true;
    elements["practice-feedback"].textContent =
      `${result.correct ? "Correct" : "Not quite"} · ${result.xp_delta > 0 ? "+" : ""}${result.xp_delta} XP. ${result.explanation} Correct answer: ${result.correct_answer}.`;
    elements["practice-progress"].textContent =
      `XP ${result.progress.xp} · Correct ${result.progress.correct} · Incorrect ${result.progress.incorrect} · Streak ${result.progress.streak}`;
    elements["practice-options"].querySelectorAll("input").forEach(input => { input.disabled = true; });
  } catch (error) {
    elements["practice-feedback"].textContent = error.message;
    elements["practice-submit"].disabled = false;
  }
}

function toggleSidebar() {
  elements["sidebar"].classList.toggle("open");
}

function closeSidebarOnMobile() {
  if (window.matchMedia("(max-width: 720px)").matches) {
    elements["sidebar"].classList.remove("open");
  }
}
