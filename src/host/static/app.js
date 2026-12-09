// HR Records Assistant: page logic. Plain JavaScript, no build step.
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child == null) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
};
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const pretty = (value) => {
  if (typeof value === "string") {
    try { return JSON.stringify(JSON.parse(value), null, 2); } catch { return value; }
  }
  return JSON.stringify(value, null, 2);
};

const EXAMPLES = [
  "How many current employees does each department have?",
  "Who was employee 10010's manager on 1997-01-01?",
  "What is the average current salary by title?",
  "Show the department and title history of employee 10001.",
  "Transfer employee 10001 to Marketing from 2002-08-01.",
];

// ---------------------------------------------------------------- API

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : response.statusText);
  return data;
}

// ---------------------------------------------------------------- catalogue

async function loadCatalogue() {
  try {
    const [server, health] = await Promise.all([api("/api/server"), api("/api/health")]);
    renderChips(server, health);
    renderTools(server.tools);
    renderResources(server.resources, server.resource_templates);
    renderPrompts(server.prompts);
  } catch (error) {
    setStatus(false, `Host unavailable: ${error.message}`);
  }
}

function setStatus(ok, text) {
  $("#status-dot").className = `dot ${ok ? "ok" : "bad"}`;
  $("#status-text").textContent = text;
}

function renderChips(server, health) {
  setStatus(health.mcp_server_running, health.mcp_server_running ? "MCP server running" : "MCP server stopped");
  const chips = $("#server-chips");
  chips.append(
    el("span", { class: "chip" }, "Server ", el("b", { text: `${server.server_info.name} ${server.server_info.version}` })),
    el("span", { class: "chip" }, "Protocol ", el("b", { text: server.protocol_version })),
    el("span", { class: "chip" }, "Transport ", el("b", { text: "stdio" })),
    el("span", { class: "chip" }, "Model ", el("b", { text: health.llm_key_set ? server.model : "no API key set" })),
  );
}

function paramList(schema) {
  const props = schema?.properties || {};
  const required = new Set(schema?.required || []);
  const names = Object.keys(props);
  if (!names.length) return el("p", { class: "item-desc", text: "No arguments." });
  return el("ul", { class: "params" }, names.map((name) => {
    const p = props[name];
    const type = p.type || (p.anyOf || []).map((x) => x.type || x.format).filter(Boolean).join(" | ") || (p.enum ? "enum" : "");
    return el("li", {},
      el("code", { text: name }), " ",
      el("span", { class: "type", text: type }), " ",
      required.has(name) ? el("span", { class: "req", text: "required" }) : null,
      p.description ? el("div", { class: "item-desc", text: p.description }) : null,
    );
  }));
}

function renderTools(tools) {
  $("#count-tools").textContent = tools.length;
  const body = $("#tab-tools");
  body.replaceChildren(...tools.map((tool, i) => {
    const readOnly = tool.annotations?.readOnlyHint;
    const firstLine = (tool.description || "").split("\n")[0];
    const item = el("div", { class: "item", style: `animation-delay:${i * 35}ms` },
      el("div", { class: "item-head" },
        el("span", { class: "item-name", text: tool.name }),
        el("span", { class: `badge ${readOnly ? "read" : "write"}`, text: readOnly ? "read-only" : "changes data" }),
      ),
      el("p", { class: "item-desc", text: firstLine }),
      el("details", {}, el("summary", { text: "Arguments and full description" }),
        el("p", { class: "item-desc", text: tool.description }), paramList(tool.inputSchema)),
    );
    return item;
  }));
}

function renderResources(resources, templates) {
  $("#count-resources").textContent = resources.length + templates.length;
  const items = resources.map((r, i) => el("div", { class: "item", style: `animation-delay:${i * 35}ms` },
    el("div", { class: "item-head" }, el("span", { class: "item-name", text: r.uri }), el("span", { class: "badge read", text: r.mimeType || "" })),
    el("p", { class: "item-desc", text: r.description || r.title || "" }),
    el("div", { class: "item-actions" }, el("button", { class: "btn small", type: "button", onclick: () => readResource(r.uri) }, "Read")),
  ));
  for (const t of templates) {
    const input = el("input", { placeholder: "dept_no, e.g. d005", "aria-label": "dept_no" });
    items.push(el("div", { class: "item" },
      el("div", { class: "item-head" }, el("span", { class: "item-name", text: t.uriTemplate }), el("span", { class: "badge read", text: "template" })),
      el("p", { class: "item-desc", text: t.description || t.title || "" }),
      el("form", { class: "mini-form", onsubmit: (e) => { e.preventDefault(); readResource(t.uriTemplate.replace(/\{[^}]+\}/, input.value.trim())); } },
        input, el("button", { class: "btn small", type: "submit" }, "Read")),
    ));
  }
  $("#tab-resources").replaceChildren(...items);
}

function renderPrompts(prompts) {
  $("#count-prompts").textContent = prompts.length;
  $("#tab-prompts").replaceChildren(...prompts.map((p, i) => {
    const inputs = (p.arguments || []).map((a) => el("input", { name: a.name, placeholder: `${a.name}${a.required ? "" : " (optional)"}`, "aria-label": a.name }));
    return el("div", { class: "item", style: `animation-delay:${i * 35}ms` },
      el("div", { class: "item-head" }, el("span", { class: "item-name", text: p.name }), el("span", { class: "badge read", text: "prompt" })),
      el("p", { class: "item-desc", text: p.description || "" }),
      el("form", { class: "mini-form", onsubmit: (e) => { e.preventDefault(); usePrompt(p.name, inputs); } },
        ...inputs, el("button", { class: "btn small", type: "submit" }, "Use")),
    );
  }));
}

async function readResource(uri) {
  showViewer(uri, "Loading…");
  try {
    const result = await api(`/api/resource?uri=${encodeURIComponent(uri)}`);
    showViewer(uri, result.contents.map((c) => pretty(c.text ?? c)).join("\n\n"));
  } catch (error) {
    showViewer(uri, `Error: ${error.message}`);
  }
}

async function usePrompt(name, inputs) {
  const args = {};
  for (const input of inputs) if (input.value.trim()) args[input.name] = input.value.trim();
  try {
    const result = await api("/api/prompt", { method: "POST", body: { name, arguments: args } });
    const text = result.messages.map((m) => m.content?.text || "").join("\n\n");
    $("#question").value = text;
    $("#question").focus();
    showViewer(`Prompt: ${name}`, "The prompt text is now in the question box. Edit it if needed, then press Ask.");
  } catch (error) {
    showViewer(`Prompt: ${name}`, `Error: ${error.message}`);
  }
}

function showViewer(title, text) {
  $("#viewer").classList.remove("hidden");
  $("#viewer-title").textContent = title;
  $("#viewer-body").textContent = text;
}

// ---------------------------------------------------------------- asking

function setBusy(busy) {
  $("#ask-button").disabled = busy;
  $("#ask-button").textContent = busy ? "Working…" : "Ask";
  document.querySelectorAll(".approval button").forEach((b) => { b.disabled = busy; });
}

function showThinking(text) {
  const result = $("#result");
  result.className = "result";
  result.replaceChildren(el("div", { class: "thinking" },
    el("span", { class: "dots" }, el("span"), el("span"), el("span")), text));
}

async function ask(question) {
  setBusy(true);
  showThinking("The model is choosing tools. Watch the protocol log on the right.");
  try {
    renderResult(await api("/api/ask", { method: "POST", body: { question } }));
  } catch (error) {
    renderResult({ status: "failed", error: error.message, steps: [], model_calls: 0 });
  } finally {
    setBusy(false);
  }
}

async function decide(approvalId, approve) {
  setBusy(true);
  showThinking(approve ? "Applying the change…" : "Telling the model the change was rejected…");
  try {
    renderResult(await api("/api/approve", { method: "POST", body: { approval_id: approvalId, approve } }));
  } catch (error) {
    renderResult({ status: "failed", error: error.message, steps: [], model_calls: 0 });
  } finally {
    setBusy(false);
  }
}

function renderResult(result) {
  const box = $("#result");
  box.className = "result";
  const parts = [];
  parts.push(el("div", { class: "meta" },
    el("span", { text: `Status: ${result.status.replace("_", " ")}` }),
    el("span", { text: `Model calls: ${result.model_calls}` }),
    el("span", { text: `Tool calls: ${result.steps.filter((s) => s.result !== "Waiting for approval").length}` }),
  ));
  if (result.status === "needs_approval") parts.push(approvalCard(result.approval));
  if (result.error) parts.push(el("div", { class: "error-box", text: result.error }));
  if (result.answer) {
    const answer = el("div", { class: "answer" });
    answer.innerHTML = renderMarkdown(result.answer);
    parts.push(answer);
  }
  if (result.steps.length) {
    parts.push(el("div", { class: "label steps-title", text: "Tool calls, in order" }));
    result.steps.forEach((step, i) => {
      const cls = step.blocked ? "blocked" : step.is_error ? "err" : "";
      parts.push(el("details", { class: `step ${cls}`, style: `animation-delay:${i * 60}ms` },
        el("summary", {},
          el("span", { class: "step-num", text: i + 1 }),
          el("span", { class: "step-tool", text: step.tool }),
          el("span", { class: "step-args", text: JSON.stringify(step.arguments) }),
          step.blocked ? el("span", { class: "badge write", text: step.result === "Waiting for approval" ? "waiting" : "rejected" })
            : step.is_error ? el("span", { class: "badge write", text: "error" }) : null,
        ),
        el("pre", { text: pretty(step.result) }),
      ));
    });
  }
  box.replaceChildren(...parts);
}

function approvalCard(approval) {
  const card = $("#approval-template").content.firstElementChild.cloneNode(true);
  const preview = approval.preview || {};
  const facts = [
    ["Tool", approval.tool],
    ["Employee", preview.employee_name ? `${preview.employee_name} (${preview.emp_no})` : approval.arguments.emp_no],
    ["From", preview.from_department ? `${preview.from_dept_no} ${preview.from_department}` : "–"],
    ["To", preview.to_department ? `${preview.to_dept_no} ${preview.to_department}` : approval.arguments.to_dept_no],
    ["Effective", preview.effective_date || approval.arguments.effective_date],
  ];
  $(".approval-facts", card).append(...facts.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })]));
  $(".approval-changes", card).append(...(preview.changes || []).map((c) => el("li", { text: c })));
  card.querySelectorAll("button[data-decision]").forEach((button) => {
    button.addEventListener("click", () => decide(approval.id, button.dataset.decision === "approve"));
  });
  return card;
}

// Small Markdown subset for answers: paragraphs, **bold**, `code`, lists and tables. Input is escaped first.
function renderMarkdown(source) {
  const inline = (s) => escapeHtml(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
  const isNumber = (s) => /^-?[\d,.\s]+%?$/.test(s.trim()) && /\d/.test(s);
  const lines = source.replace(/\r/g, "").split("\n");
  const out = [];
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (/^\s*\|/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(cells(lines[i++]));
      const numeric = head.map((_, c) => rows.length && rows.every((r) => isNumber(r[c] || "")));
      out.push("<table><thead><tr>" + head.map((h, c) => `<th class="${numeric[c] ? "num" : ""}">${inline(h)}</th>`).join("") + "</tr></thead><tbody>"
        + rows.map((r, n) => `<tr style="animation-delay:${n * 25}ms">` + r.map((v, c) => `<td class="${numeric[c] ? "num" : ""}">${inline(v)}</td>`).join("") + "</tr>").join("")
        + "</tbody></table>");
      continue;
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.)\s+/, ""));
      out.push(`<${ordered ? "ol" : "ul"}>` + items.map((it) => `<li>${inline(it)}</li>`).join("") + `</${ordered ? "ol" : "ul"}>`);
      continue;
    }
    if (/^#{1,4}\s/.test(line)) { out.push(`<p><strong>${inline(line.replace(/^#+\s/, ""))}</strong></p>`); i++; continue; }
    if (!line.trim()) { i++; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^\s*(\||[-*]\s|\d+\.\s|#)/.test(lines[i])) para.push(lines[i++]);
    if (!para.length) para.push(lines[i++]);
    out.push(`<p>${para.map(inline).join("<br>")}</p>`);
  }
  return out.join("");
}

// ---------------------------------------------------------------- protocol log

const filters = { mcp: true, llm: true, host: true };

function summarize(entry) {
  const m = entry.message;
  if (entry.direction === "stderr") return el("span", { text: `stderr: ${m}` });
  if (entry.channel === "host") {
    if (m.event === "question") return el("span", {}, el("span", { class: "m", text: "question " }), m.text);
    return el("span", { text: Object.entries(m).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ") });
  }
  if (entry.channel === "llm") {
    if (entry.direction === "out") return el("span", {}, el("span", { class: "m", text: "chat request " }), `${m.model} · ${m.messages} messages · ${m.tools} tools`);
    if (entry.direction === "info") return el("span", { text: `${m.event} · retry in ${m.retry_in_seconds}s` });
    if (m.error) return el("span", { class: "e", text: m.error });
    const calls = (m.tool_calls || []).map((c) => c.name).join(", ");
    const tokens = m.usage?.total_tokens ? ` · ${m.usage.total_tokens} tokens` : "";
    return el("span", {}, el("span", { class: "m", text: calls ? "tool calls " : "answer " }), (calls || (m.content || "").slice(0, 120)) + tokens);
  }
  // MCP JSON-RPC
  if (m.method) {
    const detail = m.method === "tools/call" ? ` ${m.params?.name} ${JSON.stringify(m.params?.arguments || {})}`
      : m.method === "resources/read" ? ` ${m.params?.uri}` : m.method === "prompts/get" ? ` ${m.params?.name}` : "";
    return el("span", {}, m.id != null ? `#${m.id} ` : "", el("span", { class: "m", text: m.method }), detail);
  }
  if (m.error) return el("span", {}, `#${m.id} `, el("span", { class: "e", text: `error ${m.error.code}` }), ` ${m.error.message}`);
  const r = m.result || {};
  const detail = r.isError ? el("span", { class: "e", text: " isError" })
    : r.tools ? ` ${r.tools.length} tools` : r.resources ? ` ${r.resources.length} resources` : r.prompts ? ` ${r.prompts.length} prompts`
    : r.protocolVersion ? ` ${r.serverInfo?.name} · protocol ${r.protocolVersion}`
    : r.contents ? ` ${r.contents.length} content item(s)` : r.messages ? ` ${r.messages.length} message(s)`
    : r.content ? ` ${(r.content[0]?.text || "").length.toLocaleString()} chars` : "";
  return el("span", {}, `#${m.id} `, el("span", { class: "m", text: "result" }), detail);
}

function addEntry(entry) {
  const time = entry.time.slice(11, 19);
  const arrow = { out: "→", in: "←", stderr: "!", info: "·" }[entry.direction];
  let open = false;
  const row = el("li", { class: "entry flash", "data-channel": entry.channel },
    el("div", { class: "entry-row" },
      el("span", { class: "time", text: time }),
      el("span", { class: `dir ${entry.direction}`, text: arrow }),
      el("span", { class: `channel ${entry.channel}`, text: entry.channel }),
      el("span", { class: "summary" }, summarize(entry)),
    ),
  );
  row.addEventListener("click", () => {
    open = !open;
    const existing = $("pre", row);
    if (existing) existing.remove();
    if (open) row.append(el("pre", { text: pretty(entry.message) }));
  });
  if (!filters[entry.channel]) row.classList.add("hidden");
  const list = $("#entries");
  list.append(row);
  if ($("#autoscroll").checked) list.scrollTop = list.scrollHeight;
}

// The log arrives over a WebSocket. If that cannot stay open (a proxy, an extension, a network
// that blocks WebSockets), the page falls back to asking /api/log every two seconds.
let lastSeq = 0;
let socketFailures = 0;

function receive(entry) {
  if (entry.seq <= lastSeq) return; // already shown (after a reconnect or a poll)
  lastSeq = entry.seq;
  addEntry(entry);
}

function setLive(mode) {
  const dot = $("#live-dot");
  dot.classList.toggle("on", mode !== "off");
  dot.classList.toggle("poll", mode === "poll");
  dot.title = { live: "Live connection", poll: "Live connection unavailable: refreshing every 2 s", off: "Reconnecting…" }[mode];
}

function connectLog() {
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${protocol}://${location.host}/ws/log`);
  let opened = false;
  socket.onopen = () => { opened = true; socketFailures = 0; setLive("live"); };
  socket.onmessage = (event) => receive(JSON.parse(event.data));
  socket.onclose = () => {
    socketFailures += opened ? 0 : 1;
    if (socketFailures >= 3) return pollLog();
    setLive("off");
    setTimeout(connectLog, 2000);
  };
}

async function pollLog() {
  setLive("poll");
  try {
    for (const entry of await api(`/api/log?after=${lastSeq}`)) receive(entry);
  } catch { setLive("off"); }
  setTimeout(pollLog, 2000);
}

// ---------------------------------------------------------------- wiring

document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
  document.querySelectorAll(".tab-body").forEach((b) => b.classList.toggle("hidden", b.id !== `tab-${tab.dataset.tab}`));
}));

document.querySelectorAll("[data-filter]").forEach((box) => box.addEventListener("change", () => {
  filters[box.dataset.filter] = box.checked;
  document.querySelectorAll(`.entry[data-channel="${box.dataset.filter}"]`).forEach((e) => e.classList.toggle("hidden", !box.checked));
}));

$("#clear-log").addEventListener("click", () => $("#entries").replaceChildren());
$("#viewer-close").addEventListener("click", () => $("#viewer").classList.add("hidden"));

$("#examples").append(...EXAMPLES.map((q) => el("button", { class: "example", type: "button", onclick: () => { $("#question").value = q; ask(q); } }, q)));

$("#ask-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const question = $("#question").value.trim();
  if (question) ask(question);
});
$("#question").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) $("#ask-form").requestSubmit();
});

loadCatalogue();
connectLog();
