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
  lastState = [state, detail];
  if (avatar) avatar.setState(state, detail);
}

// ---------- her avatar (avatar.js): the 3D model when there is one, else the placeholder picture ----------
let avatar = null, lastState = ["idle", ""];
async function showAvatar(url) {
  $("addModel").hidden = !!url;
  if (!url) return;
  try {
    const { startAvatar } = await import("./avatar.js");
    avatar = await startAvatar($("avatar3d"), url, { fps: 30, view: "bust" });
    avatar.setState(...lastState);
    $("avatar3d").hidden = false;
    $("placeholder").hidden = true;
  } catch (e) {
    console.error(e);
    $("addModel").hidden = false;
    addActivity({ time: new Date().toLocaleTimeString(), what: "Her 3D model didn't load", detail: String(e.message || e) });
  }
}
$("addModel").onclick = async () => { const url = await api().pick_avatar(); if (url) showAvatar(url); };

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
  mouth(v) { if (avatar) avatar.mouth(v); },     // Her voice's loudness, ~30 times a second while she talks
  pause(p) { if (avatar) avatar.pause(p); },     // Minimized: the mascot draws her instead
  frames() { return avatar ? avatar.frames : 0; },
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
    case "notice": addMsg("coco", md(ev.text)); scrollDown(); if ($("jobsBody").offsetParent) loadJobs(); break;   // Her job alerts (window.needs_you)
    case "jobs-updated": if ($("jobsBody").offsetParent) loadJobs(); break;   // An email check finished (job_tracker.py)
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
const input = $("input"), sendBtn = $("send"), attBox = $("attachments"), menu = $("addMenu"), chat = $("chat");
const MAX_MB = 20;   // Bigger files are refused (Python checks too), with the reason on the chip
let bar = [];        // Chips waiting to go: { id, name, kind, size, error, thumb } from Python, or { loading }
const ext = name => (name.split(".").pop() || "").slice(0, 4).toUpperCase();
const size = b => b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(0)} KB` : `${(b / 1048576).toFixed(1)} MB`;
const sendable = () => bar.filter(a => a.id && !a.error);

function refresh() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 200) + "px";
  sendBtn.classList.toggle("ready", !!input.value.trim() || sendable().length > 0);
}
function chip(a, removable) {
  const d = document.createElement("div");
  d.className = "att" + (a.error ? " big" : "") + (a.loading ? " loading" : "");
  const ic = a.kind === "screen" ? "&#128421;" : a.thumb && a.thumb.startsWith("data:image/") ? `<img src="${esc(a.thumb)}" alt="">` : esc(ext(a.name));
  const note = a.loading ? "adding…" : a.error ? a.error : a.kind === "screen" ? "she looks when she answers" : size(a.size);
  d.innerHTML = `<span class="ic">${ic}</span><span><div class="nm"></div><div class="sz"></div></span>`;
  d.querySelector(".nm").textContent = a.name;
  d.querySelector(".sz").textContent = note;
  d.title = a.name;
  if (removable) {
    const x = document.createElement("button");
    x.className = "x"; x.textContent = "✕"; x.title = "Remove";
    x.onclick = () => { bar = bar.filter(b => b !== a); if (a.id) api().remove_attachment(a.id); draw(); };
    d.append(x);
  }
  return d;
}
function draw() { attBox.replaceChildren(...bar.map(a => chip(a, true))); refresh(); }
function add(chips) { bar.push(...chips); draw(); input.focus(); }

// Pasted or dropped files: read here, sent to Python as base64 (it saves and checks them)
function readB64(file) {
  return new Promise((ok, fail) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).replace(/^data:[^,]*,/, ""));
    r.onerror = () => fail(r.error);
    r.readAsDataURL(file);
  });
}
async function addFiles(list) {
  for (const file of list) {
    const name = file.name || "pasted.png";
    if (file.size > MAX_MB * 1048576) { add([{ name, size: file.size, error: `over ${MAX_MB} MB: not sent` }]); continue; }
    const holder = { name, size: file.size, loading: true };
    add([holder]);
    let result;
    try { result = await api().add_data(name, await readB64(file)); }
    catch (e) { result = { name, size: file.size, error: "couldn't read it" }; }
    const i = bar.indexOf(holder);
    if (i >= 0) bar[i] = result; else if (result.id) api().remove_attachment(result.id);   // Removed while loading
    draw();
  }
}
async function pick(kind) {
  menu.classList.remove("open");
  if (kind === "screen") {
    if (!bar.some(a => a.kind === "screen")) add([await api().add_screen()]);
    return;
  }
  add(await api().pick_files(kind));
}
menu.querySelectorAll("[data-pick]").forEach(b => b.onclick = () => pick(b.dataset.pick));

async function send() {
  const text = input.value.trim(), files = sendable();
  if (!text && !files.length) return;
  if (bar.some(a => a.loading)) return;   // Wait for the file still being added
  // With a change waiting, a typed y/n answers it (typing counts; voice never does)
  const waiting = Object.keys(approvals).filter(id => !approvals[id].dataset.answered);
  if (!files.length && waiting.length && /^(y|yes|n|no)$/i.test(text)) {
    const id = waiting[waiting.length - 1];
    approvals[id].dataset.answered = "1";
    await api().answer(id, /^y/i.test(text));
  } else {
    if (files.length || !/^clear[\s.!?]*$/i.test(text)) {
      const m = addMsg("you", esc(text));
      if (!text) m.querySelector(".bubble").remove();
      if (files.length) {
        const list = document.createElement("div");
        list.className = "files";
        list.append(...files.map(a => chip(a, false)));
        m.querySelector(".who").after(list);
      }
      scrollDown();
    }
    await api().send(text, files.map(a => a.id));
    bar = []; draw();
  }
  input.value = ""; refresh();
}
input.addEventListener("input", refresh);
input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
input.addEventListener("paste", e => {
  const pasted = [...(e.clipboardData?.files || [])];
  if (pasted.length) { e.preventDefault(); addFiles(pasted); }
});
sendBtn.onclick = send;
$("plus").onclick = e => { e.stopPropagation(); menu.classList.toggle("open"); };
document.addEventListener("click", e => { if (!menu.contains(e.target)) menu.classList.remove("open"); });
// Drag files anywhere over the window. preventDefault on drop: otherwise the page would open the file itself.
let depth = 0;
const hasFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
document.addEventListener("dragenter", e => { if (!hasFiles(e)) return; e.preventDefault(); depth++; show("chat"); chat.classList.add("dragging"); });
document.addEventListener("dragleave", e => { if (hasFiles(e) && --depth <= 0) { depth = 0; chat.classList.remove("dragging"); } });
document.addEventListener("dragover", e => e.preventDefault());
document.addEventListener("drop", e => {
  e.preventDefault();
  depth = 0; chat.classList.remove("dragging");
  if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files);
});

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
function jobRow(j, actions, note) {
  const fit = Number(j.fit || 0);
  return `<div class="row"><div class="fit ${fit >= 9 ? "hi" : ""}">${esc(j.fit)}</div>
    <div><div class="t">${esc(j.title)}${j.favored ? ' <span class="tag local">your area</span>' : ""}</div><div class="s">${esc(j.company)} · ${esc(j.ats)} · ${esc(j.resume)} resume${j.locations ? " · " + esc(j.locations) : ""}</div>${note ? `<div class="s">${esc(note)}</div>` : ""}</div>
    <div class="acts">${actions}</div></div>`;
}
async function loadJobs() {
  const d = await api().jobs();
  const body = $("jobsBody");
  if (d.error) { body.innerHTML = `<div class="empty">No job data yet (${esc(d.error)}). Run job_finder.py and job_fit.py first.</div>`; return; }
  const s = d.status;
  const setup = d.connected ? "" : `
    <div class="setup"><b>Connect the Chrome extension (once)</b>
      <ol><li>In Chrome, open <code>chrome://extensions</code> and turn on <b>Developer mode</b>.</li>
      <li><b>Load unpacked</b> and pick <code>${esc(d.extension)}</code>.</li>
      <li>Open the extension's <b>Options</b>, paste this key, and press Save: <code class="key">${esc(d.key)}</code>
        <button class="btn" id="copyKey">Copy key</button></li></ol>
      Until then, nothing she fills or you send gets tracked automatically (use <b>I applied</b> below).</div>`;
  const applied = j => `<button class="btn" data-applied="${esc(j.id)}">I applied</button>`;
  body.innerHTML = `${setup}
    <div class="stats">
      <div class="stat"><div class="n">${s.today} / ${s.cap}</div><div class="l">sent today</div></div>
      <div class="stat"><div class="n" style="font-size:15px">${esc(d.wait || "Go ahead")}</div><div class="l">next one</div></div>
      <div class="stat"><div class="n">${s.ready}</div><div class="l">ready she can fill</div></div>
    </div>
    <div class="acts" style="margin-bottom:14px"><button class="btn primary" id="startApplying" ${d.wait ? "disabled" : ""}>${d.auto ? "Start applying" : "Open the next job"}</button>
      <span class="tag">${d.auto ? "she submits complete forms herself, one tab, within your limits" : "she fills, you submit (auto_submit is off)"}</span></div>
    ${d.needs.length ? `<h3>Needs you <span class="tag">she couldn't finish these alone</span></h3>
    ${askBlock(d)}
    <div class="rows">${d.needs.map(j => jobRow(j, `<button class="btn primary" data-open="${esc(j.id)}">Open</button>${applied(j)}<button class="btn" data-skip="${esc(j.id)}">Skip</button>`, j.note)).join("")}</div>` : ""}
    <h3>Ready, best fit first</h3>
    <div class="rows">${d.fill.map(j => jobRow(j, `<button class="btn primary" data-open="${esc(j.id)}">Open in browser</button>${applied(j)}<button class="btn" data-skip="${esc(j.id)}">Skip</button>`)).join("") || '<div class="empty">None right now.</div>'}</div>
    <h3>Do these yourself <span class="tag">need an account on their site</span></h3>
    <div class="rows">${d.yourself.slice(0, 30).map(j => jobRow(j, `<button class="btn" data-open="${esc(j.id)}">Open</button>${applied(j)}<button class="btn" data-skip="${esc(j.id)}">Skip</button>`)).join("") || '<div class="empty">None.</div>'}</div>
`;
  (body.querySelector(".setup") || body.firstElementChild).insertAdjacentHTML(d.connected ? "beforebegin" : "afterend", appliedBlock(d));
  body.querySelectorAll("[data-open]").forEach(b => b.onclick = async () => { b.disabled = true; try { await api().open_job(b.dataset.open); } finally { b.disabled = false; } });
  body.querySelectorAll("[data-skip]").forEach(b => b.onclick = async () => { b.disabled = true; try { await api().skip_job(b.dataset.skip); } finally { b.disabled = false; } loadJobs(); });
  body.querySelectorAll("[data-answer]").forEach(b => b.onclick = async () => {
    const box = b.closest(".ask"), field = box.querySelector("select, input");
    if (!field.value.trim()) return;
    b.disabled = true;
    try { await api().answer_question(box.dataset.label, field.value); } finally { b.disabled = false; }
    loadJobs();
  });
  body.querySelectorAll("[data-clear]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { await api().clear_question(b.closest(".ask").dataset.label); } finally { b.disabled = false; }
    loadJobs();
  });
  body.querySelectorAll("[data-applied]").forEach(b => b.onclick = async () => { b.disabled = true; try { await api().mark_applied(b.dataset.applied); } finally { b.disabled = false; } loadJobs(); });
  body.querySelectorAll("[data-stage]").forEach(s => s.onchange = async () => { s.disabled = true; try { await api().set_stage(s.dataset.stage, s.value); } finally { s.disabled = false; } loadJobs(); });
  const check = $("checkEmail");
  if (check) check.onclick = async () => { check.disabled = true; check.textContent = "Checking..."; await api().check_email(); };
  const start = $("startApplying");
  if (start) start.onclick = async () => { start.disabled = true; await api().start_applying(); setTimeout(loadJobs, 1500); };
  const copy = $("copyKey");
  if (copy) copy.onclick = async () => {
    try { await navigator.clipboard.writeText(d.key); copy.textContent = "Copied"; }
    catch { copy.textContent = "Select the key and press Ctrl+C"; }
  };
}

// Every application and where it stands: hers and the ones found in your email (job_tracker.py)
function appliedBlock(d) {
  const apps = d.applied || [];
  const count = s => apps.filter(a => a.stage === s).length;
  const summary = d.stages.filter(count).map(s => `<span class="tag stage ${s}">${s} ${count(s)}</span>`).join(" ");
  const last = d.email.last ? `email checked ${esc(d.email.last.replace("T", " ").slice(0, 16))}` : "email not checked yet";
  const row = a => {
    const latest = a.events.length ? a.events[a.events.length - 1] : null;
    const opts = d.stages.map(s => `<option ${s === a.stage ? "selected" : ""}>${s}</option>`).join("");
    return `<div class="row app"><div><div class="t">${esc(a.title || "(role not named)")}</div>
      <div class="s">${esc(a.company)} · applied ${esc(a.applied.slice(0, 10))}${a.source === "email" ? " · found in your email" : ""}${a.quiet ? " · no reply yet" : ""}</div>
      ${latest && latest.subject ? `<div class="s" title="${esc(a.events.map(e => `${e.at.slice(0, 10)} ${e.stage}: ${e.subject || "(you)"}`).join("\n"))}">Last: ${esc(latest.subject)}</div>` : ""}</div>
      <div class="acts"><select class="stage ${esc(a.stage)}" data-stage="${esc(a.key)}">${opts}</select></div></div>`;
  };
  return `<h3>Applied (${apps.length}) <span class="tag">${last}</span>
      <button class="btn" id="checkEmail" ${d.email.checking ? "disabled" : ""}>${d.email.checking ? "Checking..." : "Check email"}</button></h3>
    ${summary ? `<div class="acts" style="margin-bottom:8px">${summary}</div>` : ""}
    <div class="rows">${apps.map(row).join("") || '<div class="empty">Nothing yet.</div>'}</div>`;
}

// Her questions waiting on you, once each even if several jobs ask it: answered here, remembered for every form
function askBlock(d) {
  const seen = new Map();
  const waiting = new Set(d.needs.map(j => j.id));   // Entries for jobs that are done or skipped don't show
  for (const [id, w] of Object.entries(d.questions || {}))
    for (const q of waiting.has(id) ? w.questions : []) {
      const k = q.label.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
      if (!seen.has(k)) seen.set(k, { ...q, jobs: [] });
      seen.get(k).jobs.push(w.company);
    }
  if (!seen.size) return "";
  return `<div class="asks">${[...seen.values()].map(q => {
    const input = q.statement ? `<span class="tag">tick this on the form yourself</span>`
      : (q.options || []).filter(o => o && !/^select/i.test(o)).length
        ? `<select>${["", ...q.options.filter(o => o && !/^select/i.test(o))].map(o => `<option>${esc(o)}</option>`).join("")}</select><button class="btn primary" data-answer>Save</button>`
        : `<input type="text" placeholder="Your answer"><button class="btn primary" data-answer>Save</button>`;
    return `<div class="ask" data-label="${esc(q.label)}"><div class="t">${esc(q.label)}</div>
      <div class="s">${esc([...new Set(q.jobs)].join(", "))}</div><div class="acts">${input}<button class="btn" data-clear title="Remove this question. Jobs waiting only on it go back in her queue.">Clear</button></div></div>`;
  }).join("")}</div>`;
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
  showAvatar(info.avatar);
  const projects = info.projects || [];
  $("pickProject").disabled = !projects.length;
  $("projectNote").textContent = projects.length ? `A file from ${projects.join(", ")}` : "No project set up yet (the workspace server)";
  (info.problems || []).forEach(banner);
});
refresh();
