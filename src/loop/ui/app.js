// Coco's window: talks to window.py through window.pywebview.api (calls) and coco.receive(events) (pushes).
// Text from her, tools or files is always escaped before it's shown: nothing in a reply can add markup here.
"use strict";

const $ = id => document.getElementById(id);
const api = () => window.pywebview.api;
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const now = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

// A little markdown: code blocks, inline code, bold, bullet lists. Escaped first, so it can only add these tags.
function md(text) {
  const parts = esc(text).split(/```[\w-]*\n?([\s\S]*?)(?:```|$)/);
  return parts.map((p, i) => {
    if (i % 2) return `<pre><code>${p.replace(/\n$/, "")}</code></pre>`;
    let h = p.replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
    h = h.replace(/(^|\n)((?:[-*] .*(?:\n|$))+)/g, (_, lead, list) =>
      `${lead}<ul>${list.trim().split("\n").map(l => `<li>${l.replace(/^[-*] /, "")}</li>`).join("")}</ul>`);
    return h.replace(/\n/g, "<br>");
  }).join("");
}

// ---------- tabs: a list, so a new panel is one entry ----------
const PANELS = [
  { id: "chat", label: "Chat" },
  { id: "jobs", label: "Jobs", load: loadJobs },
  { id: "activity", label: "Activity" },
  { id: "memory", label: "Memory", load: loadMemory },
];
function show(id) {
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.id === id));
  document.querySelectorAll(".panel").forEach(p => p.classList.toggle("active", p.id === id));
  const panel = PANELS.find(p => p.id === id);
  if (panel && panel.load) panel.load();
  if (id === "chat") $("input").focus();
}
for (const p of PANELS) {
  const b = document.createElement("button");
  b.className = "tab"; b.dataset.id = p.id; b.textContent = p.label;
  b.onclick = () => show(p.id);
  $("tabs").append(b);
}
show("chat");

// ---------- status ----------
const STATES = {
  starting: d => `Starting: ${d || "one moment"}…`,
  idle: () => voice.can_listen ? "Ready. Type, or say \"hey Coco\"" : "Ready",
  listening: d => d === "wake" ? "Say \"hey Coco\" to talk" : "Listening",
  thinking: () => "Thinking…",
  tool: d => `Using ${d}`,
  speaking: () => "Talking",
  waiting: d => `Waiting for you: ${d}`,
};
let voice = { voice: false };
function setState(state, detail) {
  const text = (STATES[state] || (() => state))(detail);
  $("statusText").textContent = text;
  $("status").querySelector(".pulse").classList.toggle("still", state === "idle");
  $("stopBtn").classList.toggle("shown", state === "speaking");
}

// ---------- chat ----------
const messages = $("messages");
let current = null;   // { el, bubble, text, tools }
function scrollDown() { messages.scrollTop = messages.scrollHeight; }
function addMsg(who, html, cls = "") {
  const m = document.createElement("div");
  m.className = `msg ${who}`;
  m.innerHTML = `<div class="who">${who === "you" ? "You" : "Coco"} · ${now()}</div><div class="bubble ${cls}">${html}</div>`;
  messages.append(m);
  scrollDown();
  return m;
}
function startReply() {
  const el = addMsg("coco", "", "empty");
  current = { el, bubble: el.querySelector(".bubble"), text: "", tools: null };
}
function toolChip(name, ok) {
  if (!current) startReply();
  if (!current.tools) {
    current.tools = document.createElement("div");
    current.tools.className = "tools";
    current.el.append(current.tools);
  }
  const chip = document.createElement("span");
  chip.className = "tool" + (ok ? " ok" : "");
  chip.textContent = name.replace(/_/g, " ");
  current.tools.append(chip);
  scrollDown();
  return chip;
}
const pendingChips = {};

// ---------- approvals: a click or a typed y/n. Her voice never answers these ----------
const approvals = {};
function diffHtml(kind, details) {
  if (kind.startsWith("edit")) {
    const m = details.match(/^Replace:\n([\s\S]*?)\n\nWith:\n([\s\S]*)$/);
    if (m) return m[1].split("\n").map(l => `<div class="del">-${esc(l)}</div>`).join("")
                + m[2].split("\n").map(l => `<div class="add">+${esc(l)}</div>`).join("");
  }
  if (kind.startsWith("create")) return details.split("\n").map(l => `<div class="add">+${esc(l)}</div>`).join("");
  return `<div class="cmd">&gt; ${esc(details)}</div>`;
}
function showApproval(ev) {
  const card = document.createElement("div");
  card.className = "approve";
  const title = ev.kind.startsWith("run") ? "Command to approve" : "Change to approve";
  card.innerHTML = `<header><b>${title}</b><span>${esc(ev.kind)}</span></header>
    <div class="diff">${diffHtml(ev.kind, ev.details)}</div>
    <footer><button class="btn primary">Approve</button><button class="btn danger">Reject</button>
    <small>Click, or type y / n. Your voice never approves.</small></footer>`;
  const [yes, no] = card.querySelectorAll("footer .btn");
  const choose = v => { if (card.dataset.answered) return; card.dataset.answered = "1"; yes.disabled = no.disabled = true; api().answer(ev.id, v); };
  yes.onclick = () => choose(true);
  no.onclick = () => choose(false);
  messages.append(card);
  approvals[ev.id] = card;
  scrollDown();
}
function approvalDone(ev) {
  const card = approvals[ev.id];
  if (!card) return;
  delete approvals[ev.id];
  card.classList.add("done");
  card.querySelector("footer small").outerHTML =
    `<span class="verdict ${ev.yes ? "yes" : "no"}">${ev.yes ? "Approved" : "Rejected"}</span>`;
}

// ---------- events from Python ----------
window.coco = {
  receive(events) {
    for (const ev of events) {
      try { handle(ev); } catch (e) { console.error(e, ev); }
    }
  },
};
function handle(ev) {
  switch (ev.type) {
    case "state": setState(ev.state, ev.detail); break;
    case "user": addMsg("you", esc(ev.text)); break;
    case "reply_start": startReply(); break;
    case "text":
      if (!current) startReply();
      current.text += ev.text;
      current.bubble.classList.remove("empty");
      current.bubble.innerHTML = md(current.text);
      scrollDown();
      break;
    case "reply_end":
      if (!current) startReply();
      if (ev.error) {
        current.bubble.classList.remove("empty");
        current.bubble.classList.add("error");
        current.bubble.textContent = `Something went wrong: ${ev.error}`;
      } else if (!ev.streamed && ev.text) {
        current.bubble.classList.remove("empty");
        current.bubble.innerHTML = md(ev.text);
      }
      current = null;
      scrollDown();
      break;
    case "tool": pendingChips[ev.name] = toolChip(ev.name, false); break;
    case "tool_done": {
      const chip = pendingChips[ev.name];
      if (chip) { chip.classList.toggle("ok", ev.ok); if (!ev.ok) chip.textContent += " ✕"; delete pendingChips[ev.name]; }
      break;
    }
    case "approval": showApproval(ev); break;
    case "approval_done": approvalDone(ev); break;
    case "activity": addActivity(ev); break;
    case "problem": banner(ev.text); break;
    case "voice": showVoice(ev); break;
    case "voice_status": $("voiceLine").textContent = ev.text; addActivity({ time: new Date().toLocaleTimeString(), what: "Voice", detail: ev.text }); break;
    case "cleared": messages.replaceChildren(); current = null; break;
  }
}
function banner(text) {
  const b = document.createElement("div");
  b.className = "banner"; b.textContent = text;
  $("banners").append(b);
}

// ---------- input bar ----------
const input = $("input"), sendBtn = $("send");
function refresh() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 200) + "px";
  sendBtn.classList.toggle("ready", !!input.value.trim());
}
async function send() {
  const text = input.value.trim();
  if (!text) return;
  // With a change waiting, a typed y/n answers it (typing counts; voice never does)
  const waiting = Object.keys(approvals).filter(id => !approvals[id].dataset.answered);
  if (waiting.length && /^(y|yes|n|no)$/i.test(text)) {
    const id = waiting[waiting.length - 1];
    approvals[id].dataset.answered = "1";
    await api().answer(id, /^y/i.test(text));
  } else {
    if (!/^clear[\s.!?]*$/i.test(text)) addMsg("you", esc(text));
    await api().send(text);
  }
  input.value = ""; refresh();
}
input.addEventListener("input", refresh);
input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
sendBtn.onclick = send;
$("plus").onclick = e => { e.stopPropagation(); $("addMenu").classList.toggle("open"); };
document.addEventListener("click", e => { if (!$("addMenu").contains(e.target)) $("addMenu").classList.remove("open"); });

// ---------- voice controls ----------
function showVoice(v) {
  voice = v;
  $("voiceControls").style.display = v.voice ? "" : "none";
  $("talkBtn").style.display = v.can_listen ? "" : "none";
  $("listenBtn").style.display = v.can_listen ? "" : "none";
  $("listenBtn").classList.toggle("on", v.listening);
  $("muteBtn").classList.toggle("on", !v.muted);
  $("muteBtn").innerHTML = v.muted ? "&#128263; Muted" : "&#128264; Voice";
  if (v.problem) $("voiceLine").textContent = v.problem;
}
$("listenBtn").onclick = async () => showVoice(await api().set_listening(!voice.listening));
$("muteBtn").onclick = async () => showVoice(await api().set_muted(!voice.muted));
$("stopBtn").onclick = () => api().stop_talking();
$("talkBtn").onclick = () => api().talk_now();

// ---------- activity ----------
function addActivity(ev) {
  const row = document.createElement("div");
  row.className = "ev";
  row.innerHTML = `<time>${esc(ev.time)}</time><span class="rail"></span><div class="what">${esc(ev.what)}${ev.detail ? `<small>${esc(ev.detail)}</small>` : ""}</div>`;
  $("timeline").prepend(row);
  while ($("timeline").children.length > 300) $("timeline").lastChild.remove();
}

// ---------- jobs ----------
function jobRow(j, actions) {
  const fit = Number(j.fit || 0);
  return `<div class="row"><div class="fit ${fit >= 9 ? "hi" : ""}">${esc(j.fit)}</div>
    <div><div class="t">${esc(j.title)}</div><div class="s">${esc(j.company)} · ${esc(j.ats)} · ${esc(j.resume)} resume${j.locations ? " · " + esc(j.locations) : ""}</div></div>
    <div class="acts">${actions}</div></div>`;
}
async function loadJobs() {
  const d = await api().jobs();
  const body = $("jobsBody");
  if (d.error) { body.innerHTML = `<div class="empty">No job data yet (${esc(d.error)}). Run job_finder.py and job_fit.py first.</div>`; return; }
  const s = d.status;
  body.innerHTML = `
    <div class="stats">
      <div class="stat"><div class="n">${s.today} / ${s.cap}</div><div class="l">sent today</div></div>
      <div class="stat"><div class="n" style="font-size:15px">${esc(d.wait || "Go ahead")}</div><div class="l">next one</div></div>
      <div class="stat"><div class="n">${s.ready}</div><div class="l">ready she can fill</div></div>
    </div>
    <h3>Ready, best fit first</h3>
    <div class="rows">${d.fill.map(j => jobRow(j, `<button class="btn primary" data-open="${esc(j.id)}">Open in browser</button><button class="btn" data-skip="${esc(j.id)}">Skip</button>`)).join("") || '<div class="empty">None right now.</div>'}</div>
    <h3>Do these yourself <span class="tag">need an account on their site</span></h3>
    <div class="rows">${d.yourself.slice(0, 30).map(j => jobRow(j, `<button class="btn" data-open="${esc(j.id)}">Open</button><button class="btn" data-skip="${esc(j.id)}">Skip</button>`)).join("") || '<div class="empty">None.</div>'}</div>
    <h3>Sent</h3>
    <div class="rows">${d.sent.map(r => `<div class="row"><div class="fit">${esc(r.fit)}</div><div><div class="t">${esc(r.title)}</div><div class="s">${esc(r.company)} · ${esc(r.time.replace("T", " "))}</div></div><div class="acts"><span class="tag">sent</span></div></div>`).join("") || '<div class="empty">Nothing yet.</div>'}</div>`;
  body.querySelectorAll("[data-open]").forEach(b => b.onclick = () => api().open_job(b.dataset.open));
  body.querySelectorAll("[data-skip]").forEach(b => b.onclick = async () => { b.disabled = true; await api().skip_job(b.dataset.skip); loadJobs(); });
}

// ---------- memory ----------
async function loadMemory() { drawMemory(await api().memory()); }
function drawMemory(d) {
  const body = $("memoryBody");
  body.innerHTML = d.sections.map(s => `<h3 style="margin-top:14px">${esc(s.name)}</h3>` +
    (s.items.length ? s.items.map(f => `<div class="mem"><span>${esc(f)}</span><span class="acts"><button class="icon-btn" data-forget="${esc(f)}">forget</button></span></div>`).join("")
                    : '<div class="empty">Nothing yet.</div>')).join("");
  body.querySelectorAll("[data-forget]").forEach(b => b.onclick = async () => {
    if (!confirm(`Make her forget: "${b.dataset.forget}"?`)) return;
    drawMemory(await api().forget(b.dataset.forget));
  });
}

// ---------- start ----------
window.addEventListener("pywebviewready", async () => {
  const info = await api().hello();
  showVoice(info.voice);
  (info.problems || []).forEach(banner);
});
refresh();
