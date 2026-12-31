(() => {
  "use strict";

  const STORAGE_KEY = "local_agent_settings_v4";
  const PERMISSION_MODES = ["auto_except_delete", "auto_reads", "ask_all"];

  const state = {
    conversations: [],
    activeChatId: null,
    activeMessages: [],
    models: [],
    defaultModel: "gemma4:12b",
    defaultSystemPrompt: "",
    tools: [],
    streaming: false,
    abortController: null,
    pendingApprovalIds: new Set(),
    settings: {
      model: "",
      systemPrompt: "",
      temperature: 0.3,
      numCtx: 8192,
      enabledTools: null,
      permissionMode: "auto_except_delete",
      theme: "dark",
    },
  };

  // DOM refs
  const el = {
    sidebar: document.getElementById("sidebar"),
    sidebarBackdrop: document.getElementById("sidebarBackdrop"),
    openSidebarBtn: document.getElementById("openSidebarBtn"),
    closeSidebarBtn: document.getElementById("closeSidebarBtn"),
    newChatBtn: document.getElementById("newChatBtn"),
    chatSearch: document.getElementById("chatSearch"),
    chatList: document.getElementById("chatList"),
    chatTitle: document.getElementById("chatTitle"),
    modelSelect: document.getElementById("modelSelect"),
    refreshModelsBtn: document.getElementById("refreshModelsBtn"),
    ollamaStatusDot: document.getElementById("ollamaStatusDot"),
    ollamaBanner: document.getElementById("ollamaBanner"),
    ollamaBannerText: document.getElementById("ollamaBannerText"),
    retryConnectBtn: document.getElementById("retryConnectBtn"),
    themeToggleBtn: document.getElementById("themeToggleBtn"),
    permModeBtn: document.getElementById("permModeBtn"),
    permModeLabel: document.getElementById("permModeLabel"),
    permModeSelect: document.getElementById("permModeSelect"),
    toolsPill: document.getElementById("toolsPill"),
    toolsCountLabel: document.getElementById("toolsCountLabel"),
    messages: document.getElementById("messages"),
    emptyState: document.getElementById("emptyState"),
    promptInput: document.getElementById("promptInput"),
    sendBtn: document.getElementById("sendBtn"),
    stopBtn: document.getElementById("stopBtn"),
    composerModelHint: document.getElementById("composerModelHint"),
    openSettingsBtn: document.getElementById("openSettingsBtn"),
    closeSettingsBtn: document.getElementById("closeSettingsBtn"),
    saveSettingsBtn: document.getElementById("saveSettingsBtn"),
    settingsModal: document.getElementById("settingsModal"),
    systemPromptInput: document.getElementById("systemPromptInput"),
    resetPromptBtn: document.getElementById("resetPromptBtn"),
    tempInput: document.getElementById("tempInput"),
    tempVal: document.getElementById("tempVal"),
    ctxInput: document.getElementById("ctxInput"),
    toolsToggleList: document.getElementById("toolsToggleList"),
    openNotesBtn: document.getElementById("openNotesBtn"),
    closeNotesBtn: document.getElementById("closeNotesBtn"),
    notesDrawer: document.getElementById("notesDrawer"),
    notesList: document.getElementById("notesList"),
    openAuditBtn: document.getElementById("openAuditBtn"),
    closeAuditBtn: document.getElementById("closeAuditBtn"),
    auditDrawer: document.getElementById("auditDrawer"),
    auditList: document.getElementById("auditList"),
  };

  function loadSettings() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
      Object.assign(state.settings, saved);
    } catch {
      // ignore invalid storage
    }
    document.documentElement.setAttribute("data-theme", state.settings.theme || "dark");
  }

  function saveSettings() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state.settings));
    } catch {
      // ignore storage quota errors
    }
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    const trimmed = String(url || "").trim();
    if (/^https?:\/\//i.test(trimmed)) return trimmed;
    return "";
  }

  // Lightweight, XSS-safe offline Markdown renderer
  function renderInline(raw) {
    let text = escapeHtml(raw);
    const codeTokens = [];

    text = text.replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = codeTokens.push(`<code>${code}</code>`) - 1;
      return `\u0000C${idx}\u0000`;
    });

    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      const href = safeUrl(url);
      return href ? `<a href="${href}" target="_blank" rel="noopener noreferrer">${label}</a>` : label;
    });

    // Bare URLs
    text = text.replace(/(^|[\s(>])(https?:\/\/[^\s<)]+)/g, (_, prefix, url) => {
      const clean = url.replace(/[.,;:!?]+$/, "");
      const trail = url.slice(clean.length);
      return `${prefix}<a href="${clean}" target="_blank" rel="noopener noreferrer">${clean}</a>${trail}`;
    });

    text = text.replace(/\*\*\*([^*]+)\*\*\*/g, "<strong><em>$1</em></strong>");
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
    text = text.replace(/~~([^~]+)~~/g, "<del>$1</del>");

    text = text.replace(/\u0000C(\d+)\u0000/g, (_, idx) => codeTokens[Number(idx)] || "");
    return text;
  }

  function renderMarkdown(md) {
    if (!md) return "";
    const src = String(md).replace(/\r\n/g, "\n");
    const codeBlocks = [];

    const tokenized = src.replace(/```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
      const safeLang = escapeHtml(lang || "text");
      const safeCode = escapeHtml(code.replace(/\n$/, ""));
      const html = `<div class="code-block"><div class="code-header"><span>${safeLang}</span><button type="button" class="copy-code-btn">Copy</button></div><pre><code>${safeCode}</code></pre></div>`;
      const idx = codeBlocks.push(html) - 1;
      return `\n\u0000B${idx}\u0000\n`;
    });

    const lines = tokenized.split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (/^\s*$/.test(line)) {
        i++;
        continue;
      }

      const blockMatch = line.match(/^\u0000B(\d+)\u0000$/);
      if (blockMatch) {
        out.push(codeBlocks[Number(blockMatch[1])] || "");
        i++;
        continue;
      }

      // Headings
      const heading = line.match(/^(#{1,4})\s+(.+)$/);
      if (heading) {
        const level = heading[1].length;
        out.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
        i++;
        continue;
      }

      // Horizontal rule
      if (/^(\*{3,}|-{3,}|_{3,})\s*$/.test(line)) {
        out.push("<hr />");
        i++;
        continue;
      }

      // Table
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[i + 1])) {
        const splitRow = (r) => r.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
        const headers = splitRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim() !== "") {
          rows.push(splitRow(lines[i]));
          i++;
        }
        const thead = `<thead><tr>${headers.map((h) => `<th>${renderInline(h)}</th>`).join("")}</tr></thead>`;
        const tbody = `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${renderInline(c)}</td>`).join("")}</tr>`).join("")}</tbody>`;
        out.push(`<table>${thead}${tbody}</table>`);
        continue;
      }

      // Blockquote
      if (/^\s*>\s?/.test(line)) {
        const qLines = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          qLines.push(lines[i].replace(/^\s*>\s?/, ""));
          i++;
        }
        out.push(`<blockquote>${qLines.map((l) => renderInline(l)).join("<br />")}</blockquote>`);
        continue;
      }

      // Unordered list
      if (/^\s*[-*+]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(`<li>${renderInline(lines[i].replace(/^\s*[-*+]\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ul>${items.join("")}</ul>`);
        continue;
      }

      // Ordered list
      if (/^\s*\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(`<li>${renderInline(lines[i].replace(/^\s*\d+\.\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ol>${items.join("")}</ol>`);
        continue;
      }

      // Paragraph
      const pLines = [];
      while (
        i < lines.length &&
        !/^\s*$/.test(lines[i]) &&
        !/^\u0000B(\d+)\u0000$/.test(lines[i]) &&
        !/^(#{1,4})\s+/.test(lines[i]) &&
        !/^\s*[-*+]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i]) &&
        !/^\s*>\s?/.test(lines[i])
      ) {
        pLines.push(renderInline(lines[i]));
        i++;
      }
      out.push(`<p>${pLines.join("<br />")}</p>`);
    }

    return out.join("\n");
  }

  function updateToolsCount() {
    const enabled = getEnabledTools();
    const n = enabled.length;
    el.toolsCountLabel.textContent = `${n} tool${n === 1 ? "" : "s"}`;
  }

  function normalizePermissionMode(mode) {
    return PERMISSION_MODES.includes(mode) ? mode : "auto_except_delete";
  }

  function updatePermissionUI() {
    const mode = normalizePermissionMode(state.settings.permissionMode);
    state.settings.permissionMode = mode;
    el.permModeBtn.className = `pill-btn perm-pill ${mode}`;
    if (mode === "auto_except_delete") {
      el.permModeLabel.textContent = "Auto (no deletes)";
      el.permModeBtn.title = "Full PC, cursor & keyboard control. Still protects against deleting personal files and obeys 'ask my permission' in chat (click to switch)";
    } else if (mode === "auto_reads") {
      el.permModeLabel.textContent = "Auto reads";
      el.permModeBtn.title = "Auto-allowing read-only PC tools; asks before edits, clicks, keys & commands (click to switch)";
    } else {
      el.permModeLabel.textContent = "Ask all PC";
      el.permModeBtn.title = "Asking permission before every PC action (click to switch)";
    }
  }

  function getEnabledTools() {
    if (Array.isArray(state.settings.enabledTools)) {
      return state.settings.enabledTools.filter((name) => state.tools.some((t) => t.name === name));
    }
    return state.tools.filter((t) => t.default_enabled).map((t) => t.name);
  }

  function updateComposerHint() {
    const model = state.settings.model || state.defaultModel || "No model";
    el.composerModelHint.textContent = model;
  }

  function setSidebarOpen(open) {
    el.sidebar.classList.toggle("open", open);
    el.sidebarBackdrop.classList.toggle("open", open);
  }

  function scrollToBottom(force = false) {
    const threshold = 140;
    const dist = el.messages.scrollHeight - el.messages.scrollTop - el.messages.clientHeight;
    if (force || dist < threshold) {
      el.messages.scrollTop = el.messages.scrollHeight;
    }
  }

  function autoResizeTextarea() {
    el.promptInput.style.height = "auto";
    el.promptInput.style.height = `${Math.min(el.promptInput.scrollHeight, 180)}px`;
  }

  async function fetchModels() {
    el.ollamaStatusDot.className = "status-dot";
    try {
      const res = await fetch("/api/models");
      const data = await res.json();
      state.models = data.models || [];
      state.defaultModel = data.default_model || "gemma4:12b";
      state.defaultSystemPrompt = data.default_system_prompt || "";

      if (!state.settings.systemPrompt) {
        state.settings.systemPrompt = state.defaultSystemPrompt;
      }

      if (data.connected) {
        el.ollamaStatusDot.className = "status-dot ok";
        el.ollamaStatusDot.title = "Connected to Ollama";
        el.ollamaBanner.classList.add("hidden");
      } else {
        el.ollamaStatusDot.className = "status-dot err";
        el.ollamaStatusDot.title = "Ollama not reachable";
        el.ollamaBannerText.textContent = "Cannot reach Ollama. Make sure Ollama is running on your computer.";
        el.ollamaBanner.classList.remove("hidden");
      }

      const names = state.models.map((m) => m.name);
      if (!state.settings.model || (names.length && !names.includes(state.settings.model))) {
        state.settings.model = state.defaultModel;
      }

      el.modelSelect.innerHTML = "";
      if (names.length === 0) {
        const opt = document.createElement("option");
        opt.value = state.defaultModel;
        opt.textContent = state.defaultModel;
        el.modelSelect.appendChild(opt);
      } else {
        for (const m of state.models) {
          const opt = document.createElement("option");
          opt.value = m.name;
          const gb = m.size ? ` (${(m.size / 1e9).toFixed(1)} GB)` : "";
          opt.textContent = `${m.name}${gb}`;
          el.modelSelect.appendChild(opt);
        }
      }
      el.modelSelect.value = state.settings.model;
      updateComposerHint();
    } catch {
      el.ollamaStatusDot.className = "status-dot err";
      el.ollamaBannerText.textContent = "Local server unreachable. Check if server.py is running.";
      el.ollamaBanner.classList.remove("hidden");
    }
  }

  async function fetchTools() {
    const res = await fetch("/api/tools");
    const data = await res.json();
    state.tools = data.tools || [];
    if (!Array.isArray(state.settings.enabledTools)) {
      state.settings.enabledTools = state.tools.filter((t) => t.default_enabled).map((t) => t.name);
    }
    updateToolsCount();
  }

  async function fetchConversations() {
    const res = await fetch("/api/conversations");
    const data = await res.json();
    state.conversations = data.conversations || [];
    renderConversationList();
  }

  function renderConversationList() {
    const q = el.chatSearch.value.trim().toLowerCase();
    const filtered = q
      ? state.conversations.filter((c) => (c.title || "").toLowerCase().includes(q))
      : state.conversations;

    el.chatList.innerHTML = "";
    if (filtered.length === 0) {
      el.chatList.innerHTML = `<div class="chat-empty">${q ? "No matching chats" : "No chats yet"}</div>`;
      return;
    }

    for (const chat of filtered) {
      const item = document.createElement("div");
      item.className = `chat-item${chat.id === state.activeChatId ? " active" : ""}`;
      item.innerHTML = `
        <span class="chat-item-title">${escapeHtml(chat.title || "New chat")}</span>
        <div class="chat-item-actions">
          <button type="button" class="mini-btn rename-btn" title="Rename">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 20h9M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5z"/></svg>
          </button>
          <button type="button" class="mini-btn danger delete-btn" title="Delete">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/></svg>
          </button>
        </div>
      `;

      item.addEventListener("click", (e) => {
        if (e.target.closest(".mini-btn")) return;
        loadConversation(chat.id);
        setSidebarOpen(false);
      });

      item.querySelector(".rename-btn").addEventListener("click", async (e) => {
        e.stopPropagation();
        const next = prompt("Rename conversation:", chat.title || "");
        if (!next || !next.trim()) return;
        await fetch(`/api/conversations/${encodeURIComponent(chat.id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: next.trim() }),
        });
        if (state.activeChatId === chat.id) {
          el.chatTitle.textContent = next.trim();
        }
        await fetchConversations();
      });

      item.querySelector(".delete-btn").addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!confirm(`Delete "${chat.title}"?`)) return;
        await fetch(`/api/conversations/${encodeURIComponent(chat.id)}`, { method: "DELETE" });
        if (state.activeChatId === chat.id) {
          startNewChat();
        }
        await fetchConversations();
      });

      el.chatList.appendChild(item);
    }
  }

  async function loadConversation(chatId) {
    if (state.streaming) stopStreaming();
    const res = await fetch(`/api/conversations/${encodeURIComponent(chatId)}`);
    if (!res.ok) return;
    const chat = await res.json();
    state.activeChatId = chat.id;
    state.activeMessages = chat.messages || [];
    el.chatTitle.textContent = chat.title || "New chat";
    renderConversationList();
    renderAllMessages();
    scrollToBottom(true);
  }

  function startNewChat() {
    if (state.streaming) stopStreaming();
    state.activeChatId = null;
    state.activeMessages = [];
    el.chatTitle.textContent = "New chat";
    renderConversationList();
    renderAllMessages();
    el.promptInput.focus();
  }

  function createToolCard(tool, isRunning = false) {
    const details = document.createElement("details");
    details.className = `tool-card${tool.error ? " error" : ""}`;
    details.dataset.toolId = tool.id || "";
    const argsStr = JSON.stringify(tool.arguments || {});
    const approvalTag = tool.approval ? `<span>${escapeHtml(tool.approval.replace("_", " "))}</span>·` : "";
    const meta = isRunning
      ? `<span class="spinner"></span><span>running</span>`
      : `${approvalTag}<span>${tool.duration_ms != null ? `${tool.duration_ms} ms` : "done"}</span>`;
    const screenshotHtml = tool.screenshot
      ? `<a class="tool-screenshot" href="/api/screenshots/${encodeURIComponent(tool.screenshot)}" target="_blank" rel="noopener noreferrer"><img src="/api/screenshots/${encodeURIComponent(tool.screenshot)}" alt="Captured screenshot" loading="lazy" /></a>`
      : "";
    details.innerHTML = `
      <summary>
        <span class="tool-badge">${escapeHtml(tool.name)}</span>
        <span class="tool-args-preview">${escapeHtml(argsStr)}</span>
        <span class="tool-meta">${meta}</span>
      </summary>
      <div class="tool-details">
        <div class="tool-details-label">Arguments</div>
        <div>${escapeHtml(JSON.stringify(tool.arguments || {}, null, 2))}</div>
        ${isRunning ? "" : `<div class="tool-details-label" style="margin-top:8px">Result</div><div>${escapeHtml(tool.result || "")}</div>${screenshotHtml}`}
      </div>
    `;
    if (tool.screenshot) {
      details.open = true;
    }
    return details;
  }

  async function sendApprovalDecision(approvalId, decision, reason = "") {
    state.pendingApprovalIds.delete(approvalId);
    await fetch("/api/approve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approval_id: approvalId, decision, reason }),
    });
  }

  function createApprovalCard(req) {
    const risk = req.risk || "high";
    const card = document.createElement("div");
    card.className = `approval-card risk-${escapeHtml(risk)}`;
    card.dataset.approvalId = req.approval_id;

    const riskText = risk === "low" ? "LOW · READ" : risk === "medium" ? "MEDIUM · MODIFY" : "HIGH RISK";
    const warningsHtml =
      req.warnings && req.warnings.length
        ? `<div class="approval-warnings">${escapeHtml(req.warnings.join(" · "))}</div>`
        : "";

    const previewHtml = (req.preview || [])
      .map(
        (item) => `
        <div class="approval-preview-item">
          <div class="approval-preview-label">${escapeHtml(item.label)}</div>
          <div class="approval-preview-value${item.mono ? " mono" : ""}">${escapeHtml(item.value)}</div>
        </div>
      `
      )
      .join("");

    const previewImgHtml = req.preview_image
      ? `<a class="approval-target-preview" href="${escapeHtml(req.preview_image)}" target="_blank" rel="noopener noreferrer" title="Open full preview"><img src="${escapeHtml(req.preview_image)}" alt="Click target preview with red crosshair" /></a>`
      : "";

    const allowSessionBtn = req.allow_session
      ? `<button type="button" class="btn-allow-session">Allow for this chat</button>`
      : "";

    card.innerHTML = `
      <div class="approval-header">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
        <span class="approval-title">Permission required: ${escapeHtml(req.label || req.name)}</span>
        <span class="risk-badge ${escapeHtml(risk)}">${riskText}</span>
      </div>
      <div class="approval-body">
        <div class="approval-summary">${escapeHtml(req.summary || "")}</div>
        ${warningsHtml}
        ${previewImgHtml}
        ${previewHtml}
        <input type="text" class="approval-reason" placeholder="Optional note if denying (e.g., use a different folder)" />
        <div class="approval-actions">
          <button type="button" class="btn-allow">Allow</button>
          ${allowSessionBtn}
          <button type="button" class="btn-deny">Deny</button>
        </div>
      </div>
    `;

    const resolveCard = (labelText) => {
      card.classList.add("resolved");
      card.innerHTML = `
        <div class="approval-header">
          <span class="approval-title">${escapeHtml(req.label || req.name)} — ${escapeHtml(labelText)}</span>
          <span class="risk-badge ${escapeHtml(risk)}">${riskText}</span>
        </div>
      `;
    };

    const reasonInput = card.querySelector(".approval-reason");
    const disableBtns = () => card.querySelectorAll("button").forEach((b) => { b.disabled = true; });

    card.querySelector(".btn-allow")?.addEventListener("click", async () => {
      disableBtns();
      await sendApprovalDecision(req.approval_id, "allow", "");
      resolveCard("Allowed");
    });

    card.querySelector(".btn-allow-session")?.addEventListener("click", async () => {
      disableBtns();
      await sendApprovalDecision(req.approval_id, "allow_session", "");
      resolveCard("Allowed for this chat");
    });

    card.querySelector(".btn-deny")?.addEventListener("click", async () => {
      disableBtns();
      const reason = reasonInput?.value.trim() || "";
      await sendApprovalDecision(req.approval_id, "deny", reason);
      resolveCard(reason ? `Denied (${reason})` : "Denied");
    });

    return card;
  }

  function createAssistantElement(msg, isLast = false, isLive = false) {
    const row = document.createElement("div");
    row.className = "msg assistant";

    const avatar = document.createElement("div");
    avatar.className = "assistant-avatar";
    avatar.innerHTML = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L14.8 9.2L22 12L14.8 14.8L12 22L9.2 14.8L2 12L9.2 9.2L12 2Z"/></svg>`;

    const body = document.createElement("div");
    body.className = "assistant-body";

    const thinkingBox = document.createElement("details");
    thinkingBox.className = `thinking-box${msg.thinking ? "" : " hidden"}`;
    thinkingBox.innerHTML = `<summary>Thinking</summary><div class="thinking-content">${escapeHtml(msg.thinking || "")}</div>`;
    body.appendChild(thinkingBox);

    const toolList = document.createElement("div");
    toolList.className = `tool-list${msg.tool_calls && msg.tool_calls.length ? "" : " hidden"}`;
    for (const tc of msg.tool_calls || []) {
      toolList.appendChild(createToolCard(tc, false));
    }
    body.appendChild(toolList);

    const contentDiv = document.createElement("div");
    contentDiv.className = "markdown";
    contentDiv.innerHTML = renderMarkdown(msg.content || "") + (isLive ? `<span class="typing-cursor"></span>` : "");
    body.appendChild(contentDiv);

    const footer = document.createElement("div");
    footer.className = `msg-footer${isLive ? " hidden" : ""}`;
    const statsParts = [];
    if (msg.stats?.elapsed_s != null) statsParts.push(`${msg.stats.elapsed_s}s`);
    if (msg.stats?.tok_per_s != null) statsParts.push(`${msg.stats.tok_per_s} tok/s`);
    if (msg.stopped) statsParts.push("stopped");

    footer.innerHTML = `
      <button type="button" class="msg-action-btn copy-msg-btn">Copy</button>
      ${isLast ? `<button type="button" class="msg-action-btn regen-btn">Regenerate</button>` : ""}
      ${statsParts.length ? `<span>${escapeHtml(statsParts.join(" · "))}</span>` : ""}
    `;
    footer.querySelector(".copy-msg-btn")?.addEventListener("click", async (e) => {
      await navigator.clipboard.writeText(msg.content || "");
      e.currentTarget.textContent = "Copied";
      setTimeout(() => { e.currentTarget.textContent = "Copy"; }, 1200);
    });
    footer.querySelector(".regen-btn")?.addEventListener("click", () => regenerateLast());
    body.appendChild(footer);

    row.appendChild(avatar);
    row.appendChild(body);

    return { row, thinkingBox, thinkingContent: thinkingBox.querySelector(".thinking-content"), toolList, contentDiv, footer };
  }

  function renderAllMessages() {
    el.messages.innerHTML = "";
    if (!state.activeMessages.length) {
      el.messages.appendChild(el.emptyState);
      el.emptyState.classList.remove("hidden");
      return;
    }

    el.emptyState.classList.add("hidden");
    const lastIdx = state.activeMessages.length - 1;
    state.activeMessages.forEach((msg, idx) => {
      if (msg.role === "user") {
        const row = document.createElement("div");
        row.className = "msg user";
        row.innerHTML = `<div class="user-bubble">${escapeHtml(msg.content || "")}</div>`;
        el.messages.appendChild(row);
      } else {
        const parts = createAssistantElement(msg, idx === lastIdx, false);
        el.messages.appendChild(parts.row);
      }
    });
  }

  function setStreamingUI(active) {
    state.streaming = active;
    el.sendBtn.classList.toggle("hidden", active);
    el.stopBtn.classList.toggle("hidden", !active);
    el.promptInput.disabled = false;
  }

  function stopStreaming() {
    for (const id of state.pendingApprovalIds) {
      fetch("/api/approve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approval_id: id, decision: "deny", reason: "Stopped by user" }),
      }).catch(() => {});
    }
    state.pendingApprovalIds.clear();
    if (state.abortController) {
      state.abortController.abort();
      state.abortController = null;
    }
    setStreamingUI(false);
  }

  async function regenerateLast() {
    if (state.streaming) return;
    const lastUser = [...state.activeMessages].reverse().find((m) => m.role === "user");
    if (!lastUser) return;
    await sendMessage(lastUser.content, true);
  }

  async function sendMessage(rawText, regenerate = false) {
    const text = (rawText ?? el.promptInput.value).trim();
    if (!text || state.streaming) return;

    if (!regenerate) {
      el.promptInput.value = "";
      autoResizeTextarea();
      state.activeMessages.push({ role: "user", content: text });
    } else if (state.activeMessages.length && state.activeMessages[state.activeMessages.length - 1].role === "assistant") {
      state.activeMessages.pop();
    }

    renderAllMessages();

    // Create live assistant message DOM
    const liveMsg = { role: "assistant", content: "", thinking: "", tool_calls: [] };
    const live = createAssistantElement(liveMsg, true, true);
    el.messages.appendChild(live.row);
    scrollToBottom(true);

    setStreamingUI(true);
    const controller = new AbortController();
    state.abortController = controller;

    let fullContent = "";
    let fullThinking = "";
    let finalMsg = null;

    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          conversation_id: state.activeChatId,
          message: text,
          model: state.settings.model || state.defaultModel,
          system_prompt: state.settings.systemPrompt || state.defaultSystemPrompt,
          enabled_tools: getEnabledTools(),
          permission_mode: normalizePermissionMode(state.settings.permissionMode),
          temperature: Number(state.settings.temperature),
          num_ctx: Number(state.settings.numCtx),
          regenerate,
        }),
      });

      if (!response.ok) {
        let errText = `Server error (${response.status})`;
        try {
          const data = await response.json();
          errText = data.error || errText;
        } catch {}
        throw new Error(errText);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let boundary;
        while ((boundary = buffer.indexOf("\n\n")) !== -1) {
          const rawEvent = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          if (!rawEvent.trim()) continue;

          let eventName = "message";
          const dataLines = [];
          for (const line of rawEvent.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (!dataLines.length) continue;

          let payload;
          try {
            payload = JSON.parse(dataLines.join("\n"));
          } catch {
            continue;
          }

          if (eventName === "meta") {
            state.activeChatId = payload.conversation_id;
            el.chatTitle.textContent = payload.title || "New chat";
          } else if (eventName === "thinking") {
            fullThinking += payload.delta || "";
            live.thinkingBox.classList.remove("hidden");
            live.thinkingContent.textContent = fullThinking;
            scrollToBottom();
          } else if (eventName === "tool_call") {
            live.toolList.classList.remove("hidden");
            live.toolList.appendChild(createToolCard(payload, true));
            scrollToBottom();
          } else if (eventName === "approval_request") {
            state.pendingApprovalIds.add(payload.approval_id);
            live.toolList.classList.remove("hidden");
            live.toolList.appendChild(createApprovalCard(payload));
            scrollToBottom(true);
          } else if (eventName === "tool_result") {
            liveMsg.tool_calls.push(payload);
            const existing = live.toolList.querySelector(`[data-tool-id="${payload.id}"]`);
            const updatedCard = createToolCard(payload, false);
            if (existing) existing.replaceWith(updatedCard);
            else live.toolList.appendChild(updatedCard);
            scrollToBottom();
          } else if (eventName === "token") {
            fullContent += payload.delta || "";
            live.contentDiv.innerHTML = renderMarkdown(fullContent) + `<span class="typing-cursor"></span>`;
            scrollToBottom();
          } else if (eventName === "done") {
            finalMsg = payload.message;
          } else if (eventName === "error") {
            throw new Error(payload.error || "Unknown error");
          }
        }
      }

      if (finalMsg) {
        state.activeMessages.push(finalMsg);
      } else {
        state.activeMessages.push({
          role: "assistant",
          content: fullContent,
          thinking: fullThinking,
          tool_calls: liveMsg.tool_calls,
        });
      }
      renderAllMessages();
      scrollToBottom();
      await fetchConversations();
    } catch (err) {
      if (err.name === "AbortError") {
        state.activeMessages.push({
          role: "assistant",
          content: fullContent,
          thinking: fullThinking,
          tool_calls: liveMsg.tool_calls,
          stopped: true,
        });
        renderAllMessages();
        await fetchConversations();
      } else {
        const cursor = live.contentDiv.querySelector(".typing-cursor");
        if (cursor) cursor.remove();
        const errDiv = document.createElement("div");
        errDiv.className = "msg-error";
        errDiv.textContent = err.message || "Something went wrong.";
        live.contentDiv.parentElement.appendChild(errDiv);
        scrollToBottom(true);
      }
    } finally {
      state.abortController = null;
      setStreamingUI(false);
    }
  }

  function openSettings() {
    el.systemPromptInput.value = state.settings.systemPrompt || state.defaultSystemPrompt;
    el.tempInput.value = String(state.settings.temperature);
    el.tempVal.textContent = String(state.settings.temperature);
    el.ctxInput.value = String(state.settings.numCtx);
    el.permModeSelect.value = normalizePermissionMode(state.settings.permissionMode);

    const enabled = new Set(getEnabledTools());
    el.toolsToggleList.innerHTML = "";

    const renderGroup = (heading, items) => {
      if (!items.length) return;
      const h = document.createElement("div");
      h.className = "tools-group-heading";
      h.textContent = heading;
      el.toolsToggleList.appendChild(h);
      for (const tool of items) {
        const label = document.createElement("label");
        label.className = "tool-toggle";
        const riskBadge =
          (tool.category === "pc" || tool.category === "gui") && tool.risk && tool.risk !== "none"
            ? `<span class="risk-badge ${escapeHtml(tool.risk)}" style="margin-left:6px">${escapeHtml(tool.risk)}</span>`
            : "";
        label.innerHTML = `
          <div>
            <div class="tool-toggle-title">${escapeHtml(tool.label)}${riskBadge}</div>
            <div class="tool-toggle-desc">${escapeHtml(tool.description)}</div>
          </div>
          <input type="checkbox" value="${escapeHtml(tool.name)}" ${enabled.has(tool.name) ? "checked" : ""} />
        `;
        el.toolsToggleList.appendChild(label);
      }
    };

    renderGroup("Cursor, Keyboard & Vision (Permission-Gated)", state.tools.filter((t) => t.category === "gui"));
    renderGroup("PC Files & System (Permission-Gated)", state.tools.filter((t) => t.category === "pc"));
    renderGroup("Web & Personal Tools", state.tools.filter((t) => t.category === "general"));

    el.settingsModal.classList.remove("hidden");
  }

  function closeSettings() {
    state.settings.systemPrompt = el.systemPromptInput.value.trim() || state.defaultSystemPrompt;
    state.settings.temperature = Number(el.tempInput.value);
    state.settings.numCtx = Number(el.ctxInput.value);
    state.settings.permissionMode = normalizePermissionMode(el.permModeSelect.value);
    const checked = Array.from(el.toolsToggleList.querySelectorAll("input[type='checkbox']:checked")).map((c) => c.value);
    state.settings.enabledTools = checked;
    saveSettings();
    updateToolsCount();
    updatePermissionUI();
    el.settingsModal.classList.add("hidden");
  }

  async function openAuditLog() {
    el.auditDrawer.classList.remove("hidden");
    el.auditList.innerHTML = `<div class="chat-empty">Loading activity log...</div>`;
    const res = await fetch("/api/audit");
    const data = await res.json();
    const entries = data.entries || [];
    if (!entries.length) {
      el.auditList.innerHTML = `<div class="chat-empty">No PC actions recorded yet.</div>`;
      return;
    }
    el.auditList.innerHTML = "";
    for (const item of entries) {
      const card = document.createElement("div");
      card.className = "audit-item";
      card.innerHTML = `
        <div class="audit-top">
          <strong>${escapeHtml(item.tool)}</strong>
          <span class="audit-decision ${escapeHtml(item.decision || "")}">${escapeHtml((item.decision || "").replace("_", " "))}</span>
        </div>
        <div class="note-meta">${escapeHtml(item.timestamp || "")}</div>
        <div class="audit-args">${escapeHtml(JSON.stringify(item.arguments || {}))}</div>
      `;
      el.auditList.appendChild(card);
    }
  }

  async function openNotes() {
    el.notesDrawer.classList.remove("hidden");
    el.notesList.innerHTML = `<div class="chat-empty">Loading notes...</div>`;
    const res = await fetch("/api/notes");
    const data = await res.json();
    const notes = data.notes || [];
    if (!notes.length) {
      el.notesList.innerHTML = `<div class="chat-empty">No saved notes yet.<br/>Ask the agent to save a note and it will appear here.</div>`;
      return;
    }
    el.notesList.innerHTML = "";
    for (const note of notes) {
      const card = document.createElement("div");
      card.className = "note-card";
      card.innerHTML = `
        <div class="note-header">
          <div class="note-title">${escapeHtml(note.title)}</div>
          <div style="display:flex;gap:4px">
            <button type="button" class="mini-btn copy-note-btn" title="Copy">Copy</button>
            <button type="button" class="mini-btn danger del-note-btn" title="Delete">Delete</button>
          </div>
        </div>
        <div class="note-content">${escapeHtml(note.content)}</div>
        <div class="note-meta">${escapeHtml(note.filename)}</div>
      `;
      card.querySelector(".copy-note-btn").addEventListener("click", async (e) => {
        await navigator.clipboard.writeText(note.content);
        e.currentTarget.textContent = "Copied";
        setTimeout(() => { e.currentTarget.textContent = "Copy"; }, 1200);
      });
      card.querySelector(".del-note-btn").addEventListener("click", async () => {
        if (!confirm(`Delete note "${note.title}"?`)) return;
        await fetch(`/api/notes/${encodeURIComponent(note.filename)}`, { method: "DELETE" });
        openNotes();
      });
      el.notesList.appendChild(card);
    }
  }

  // Event bindings
  el.newChatBtn.addEventListener("click", () => {
    startNewChat();
    setSidebarOpen(false);
  });
  el.chatSearch.addEventListener("input", renderConversationList);
  el.openSidebarBtn.addEventListener("click", () => setSidebarOpen(true));
  el.closeSidebarBtn.addEventListener("click", () => setSidebarOpen(false));
  el.sidebarBackdrop.addEventListener("click", () => setSidebarOpen(false));

  el.modelSelect.addEventListener("change", () => {
    state.settings.model = el.modelSelect.value;
    saveSettings();
    updateComposerHint();
  });
  el.refreshModelsBtn.addEventListener("click", fetchModels);
  el.retryConnectBtn.addEventListener("click", fetchModels);

  el.themeToggleBtn.addEventListener("click", () => {
    const next = state.settings.theme === "dark" ? "light" : "dark";
    state.settings.theme = next;
    document.documentElement.setAttribute("data-theme", next);
    saveSettings();
  });

  el.permModeBtn.addEventListener("click", () => {
    const cur = normalizePermissionMode(state.settings.permissionMode);
    const next = PERMISSION_MODES[(PERMISSION_MODES.indexOf(cur) + 1) % PERMISSION_MODES.length];
    state.settings.permissionMode = next;
    saveSettings();
    updatePermissionUI();
  });

  el.toolsPill.addEventListener("click", openSettings);
  el.openSettingsBtn.addEventListener("click", openSettings);
  el.closeSettingsBtn.addEventListener("click", () => el.settingsModal.classList.add("hidden"));
  el.saveSettingsBtn.addEventListener("click", closeSettings);
  el.settingsModal.addEventListener("click", (e) => {
    if (e.target === el.settingsModal) el.settingsModal.classList.add("hidden");
  });
  el.resetPromptBtn.addEventListener("click", () => {
    el.systemPromptInput.value = state.defaultSystemPrompt;
  });
  el.tempInput.addEventListener("input", () => {
    el.tempVal.textContent = el.tempInput.value;
  });

  el.openNotesBtn.addEventListener("click", openNotes);
  el.closeNotesBtn.addEventListener("click", () => el.notesDrawer.classList.add("hidden"));
  el.notesDrawer.addEventListener("click", (e) => {
    if (e.target === el.notesDrawer) el.notesDrawer.classList.add("hidden");
  });

  el.openAuditBtn.addEventListener("click", openAuditLog);
  el.closeAuditBtn.addEventListener("click", () => el.auditDrawer.classList.add("hidden"));
  el.auditDrawer.addEventListener("click", (e) => {
    if (e.target === el.auditDrawer) el.auditDrawer.classList.add("hidden");
  });

  el.sendBtn.addEventListener("click", () => sendMessage());
  el.stopBtn.addEventListener("click", stopStreaming);

  el.promptInput.addEventListener("input", autoResizeTextarea);
  el.promptInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (state.streaming) stopStreaming();
      el.settingsModal.classList.add("hidden");
      el.notesDrawer.classList.add("hidden");
      el.auditDrawer.classList.add("hidden");
    }
  });

  // Delegate code block copy button clicks
  el.messages.addEventListener("click", async (e) => {
    const btn = e.target.closest(".copy-code-btn");
    if (!btn) return;
    const code = btn.closest(".code-block")?.querySelector("pre code")?.textContent || "";
    await navigator.clipboard.writeText(code);
    btn.textContent = "Copied";
    setTimeout(() => { btn.textContent = "Copy"; }, 1200);
  });

  // Starter suggestion cards
  document.querySelectorAll(".suggestion-card").forEach((card) => {
    card.addEventListener("click", () => {
      sendMessage(card.dataset.prompt || "");
    });
  });

  // Init
  loadSettings();
  updatePermissionUI();
  Promise.all([fetchTools(), fetchModels(), fetchConversations()]).then(() => {
    updateComposerHint();
    el.promptInput.focus();
  });
})();
