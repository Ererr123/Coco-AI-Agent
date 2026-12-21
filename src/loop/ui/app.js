// Coco's window: talks to window.py through window.pywebview.api (calls) and coco.receive(events) (pushes).
// Text from her, tools or files is always escaped before it's shown: nothing in a reply can add markup here.
"use strict";

const $ = id => document.getElementById(id);
const api = () => window.pywebview.api;
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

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

// Icons: small stroke drawings (app.css gives every svg its stroke)
const svg = d => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const ICON = {
  tick: svg('<path d="M20 6 9 17l-5-5"/>'),
  cross: svg('<path d="M18 6 6 18M6 6l12 12"/>'),
  spin: svg('<circle cx="12" cy="12" r="9"/><path d="M21 12a9 9 0 0 0-9-9"/>'),
  chev: svg('<path d="m9 6 6 6-6 6"/>'),
  copy: svg('<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/>'),
  retry: svg('<path d="M3 12a9 9 0 0 1 15.5-6.3L21 8M21 3v5h-5M21 12a9 9 0 0 1-15.5 6.3L3 16M3 21v-5h5"/>'),
  speak: svg('<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>'),
  mail: svg('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>'),
  screen: svg('<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>'),
};
// Her mark: a cup, with steam that rises while she works (.turn.busy)
const CUP = `<svg viewBox="0 0 16 16" aria-hidden="true"><g class="steam"><path d="M6 5c-.8-1 .8-1.6 0-2.6"/><path d="M8.6 5c-.8-1 .8-1.6 0-2.6"/></g>
  <path d="M3 7h8v3a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3z" fill="#FFF8EE"/><path d="M11 8h1a1.5 1.5 0 0 1 0 3h-1" stroke="#FFF8EE" stroke-width="1.3" fill="none"/></svg>`;

// ---------- day and night: dark from 19:00 to 07:00 ----------
function setTime() {
  const h = new Date().getHours();
  document.documentElement.dataset.time = h >= 19 || h < 7 ? "night" : "day";
}
setTime();
setInterval(setTime, 5 * 60 * 1000);

// ---------- panels: the rail's buttons ----------
const LOADERS = { jobs: () => loadJobs(), memory: () => loadMemory() };
let panel = "chat";
function show(id) {
  if (!$(id)) return;
  panel = id;
  document.querySelectorAll(".rail [data-panel]").forEach(b => b.classList.toggle("on", b.dataset.panel === id));
  document.querySelectorAll(".panel").forEach(p => p.classList.toggle("on", p.id === id));
  document.querySelector(".app").classList.toggle("wide", id !== "chat");   // She stands beside the chat only
  if (id === "chat") hidePop();
  placeAvatar();
  if (LOADERS[id]) LOADERS[id]();
  if (id === "chat") $("input").focus();
}
document.querySelectorAll(".rail [data-panel]").forEach(b => b.onclick = () => show(b.dataset.panel));

// ---------- her state: the line under her name and the pill in her window ----------
let voice = { voice: false }, lastState = ["idle", ""];
const STATUS = {
  starting: d => [`Starting${d ? `: ${d}` : ""}`, "busy"],
  idle: () => ["Ready", ""],
  listening: d => [d === "wake" ? 'Listening for "hey Coco"' : "Listening", "listening"],
  thinking: () => ["Thinking", "busy"],
  tool: () => ["Working", "busy"],
  speaking: () => ["Talking", "busy"],
  waiting: () => ["Needs you", "busy"],
};
let flash = null;   // A voice message shown for a moment in place of the status
function drawStatus() {
  const [state, detail] = lastState;
  const [text, cls] = flash ? [flash, "problem"] : (STATUS[state] || (() => [state, ""]))(detail);
  $("statusText").textContent = text;
  $("status").className = `status ${cls}`;
  $("status").disabled = !voice.can_listen;
  $("status").title = !voice.can_listen ? "" : voice.listening ? 'Listening to everything. Click: only "hey Coco"' : 'Click: listen without "hey Coco"';
}
function setState(state, detail) {
  lastState = [state, detail];
  drawStatus();
  const pill = state === "thinking" || state === "tool" ? "Working on it" : state === "waiting" ? "Waiting for you" : "";
  $("pill").hidden = !pill;
  $("pillText").textContent = pill;
  drawSend();
  if (avatar) avatar.setState(state, detail);
}

// ---------- her avatar (avatar.js): the 3D model when there is one, else the placeholder picture ----------
// One canvas: in her arch beside the chat, or in the pop-in's little window elsewhere. Paused when not seen.
let avatar = null, appPaused = false, clipUrls = [];   // clipUrls: her body clips (window.py, animation_urls)
async function showAvatar(url) {
  $("addModel").hidden = !!url;
  if (!url) return;
  try {
    const { startAvatar } = await import("./avatar.js");
    avatar = await startAvatar($("avatar3d"), url, { fps: 60, view: "bust", clips: clipUrls });
    avatar.setState(...lastState);
    $("avatar3d").hidden = false;
    $("placeholder").hidden = true;
    placeAvatar();
  } catch (e) {
    console.error(e);
    $("addModel").hidden = false;
    addActivity({ time: new Date().toLocaleTimeString(), what: "Her 3D model didn't load", detail: String(e.message || e) });
  }
}
function placeAvatar() {
  const inPop = panel !== "chat" && !$("pop").hidden;
  const home = inPop ? $("popFace") : $("arch");
  for (const el of [$("placeholder"), $("avatar3d")])
    if (el.parentElement !== home) home.prepend(el);
  if (avatar) avatar.pause(appPaused || !(panel === "chat" || inPop));
}
$("addModel").onclick = async () => { const url = await api().pick_avatar(); if (url) showAvatar(url); };

// ---------- chat ----------
const messages = $("messages"), thread = $("thread");
let current = null;     // The reply being written: { el, body, live, todo, text, raw, steps }
let lastAsked = "";     // Your last message, for "try again"
const atBottom = () => messages.scrollHeight - messages.scrollTop - messages.clientHeight < 80;
function scrollDown(force) { if (force || atBottom()) messages.scrollTop = messages.scrollHeight; }

function addYou(text, files) {
  const m = document.createElement("div");
  m.className = "you";
  if (files && files.length) {
    const list = document.createElement("div");
    list.className = "files";
    list.append(...files.map(a => chip(a, false)));
    m.append(list);
  }
  lastAsked = text || "";   // Files alone: nothing to try again with (the files were used up)
  if (text) {
    const t = document.createElement("div");
    t.className = "text"; t.textContent = text;
    m.append(t);
  }
  thread.append(m);
  scrollDown(true);
}
function addTurn(cls = "") {
  const el = document.createElement("div");
  el.className = `turn ${cls}`;
  el.innerHTML = `<div class="mark">${CUP}</div><div class="body"></div>`;
  thread.append(el);
  scrollDown(true);
  return el;
}

// Her tools, said the way a person would: [while working, when done]. Others: their name in words.
const TOOLS = {
  search_emails: ["Searching your email", "Searched your email"],
  read_email: ["Reading an email", "Read an email"],
  job_applications: ["Checking your applications", "Checked your applications"],
  look_at_screen: ["Looking at your screen", "Looked at your screen"],
  read_screen_text: ["Reading your screen", "Read your screen"],
  look_at_image: ["Looking at the picture", "Looked at the picture"],
  list_windows: ["Checking your windows", "Checked your windows"],
  search_stackoverflow: ["Searching Stack Overflow", "Searched Stack Overflow"],
  read_stackoverflow_answers: ["Reading the answers", "Read the answers"],
  search_code: ["Searching the code", "Searched the code"],
  read_code: ["Reading the code", "Read the code"],
  list_files: ["Looking through the files", "Looked through the files"],
  edit_code: ["Editing the code", "Edited the code"],
  write_code: ["Writing the code", "Wrote the code"],
  run_command: ["Running a command", "Ran a command"],
  check_command: ["Checking a command", "Checked a command"],
  start_task: ["Starting a coding task", "Started a coding task"],
  task_changes: ["Checking the changes", "Checked the changes"],
  undo_task: ["Undoing the changes", "Undid the changes"],
  ask_code: ["Working on the code", "Worked on the code"],
  remember: ["Saving that", "Saved that"],
  list_memories: ["Checking her memory", "Checked her memory"],
  load_tools: ["Getting her tools out", "Got her tools out"],
};
function toolWords(name, done) {
  const known = TOOLS[name];
  if (known) return known[done ? 1 : 0];
  const words = String(name || "a tool").replace(/_/g, " ");
  return (done ? "Used " : "Using ") + words;
}
function summary(steps) {
  const said = [...new Set(steps.map(s => s.done))];
  const low = s => s.charAt(0).toLowerCase() + s.slice(1);
  if (said.length <= 2) return said.map((s, i) => i ? low(s) : s).join(" and ");
  return `${said[0]}, ${low(said[1])} and ${said.length - 2} more`;
}

function startReply() {
  const el = addTurn("busy");
  const body = el.querySelector(".body");
  body.innerHTML = `<ul class="todo" hidden></ul><div class="live"><span class="shim">Thinking</span></div><div class="text"></div>`;
  current = { el, body, live: body.querySelector(".live"), todo: body.querySelector(".todo"), text: body.querySelector(".text"),
              raw: "", steps: [], asked: lastAsked };
  drawSend();
}
function liveLine(words) {
  if (!current) return;
  current.live.hidden = false;
  current.live.querySelector(".shim").textContent = words;
}
const pendingSteps = {};
function toolStarted(name) {
  if (!current) startReply();
  const li = document.createElement("li");
  li.className = "doing";
  li.hidden = true;   // The live line says it while it runs; it joins the list once done
  li.innerHTML = `${ICON.spin}<span></span>`;
  li.lastChild.textContent = toolWords(name, false);
  current.todo.append(li);
  const step = { name, li, doing: toolWords(name, false), done: toolWords(name, true), over: false };
  current.steps.push(step);
  (pendingSteps[name] = pendingSteps[name] || []).push(step);
  liveLine(toolWords(name, false));
  scrollDown();
}
function toolFinished(name, ok) {
  const step = (pendingSteps[name] || []).shift();
  if (!step) return;
  settle(step, ok ? "done" : "failed");
  if (current) liveLine("Thinking");
}
function settle(step, how) {   // done, failed, or stopped (still running when the reply ended)
  step.over = true;
  step.li.hidden = false;
  step.li.className = how === "done" ? "done" : "failed";
  step.li.firstElementChild.outerHTML = how === "done" ? ICON.tick : ICON.cross;
  if (how !== "done") step.done = `${step.doing} (${how})`;
  step.li.lastChild.textContent = step.done;
  if (current && step.li.parentElement === current.todo) current.todo.hidden = false;
}
function endReply(ev) {
  if (!current) startReply();
  const c = current;
  current = null;
  c.el.classList.remove("busy");
  c.live.remove();
  for (const k in pendingSteps) delete pendingSteps[k];
  for (const step of c.steps) if (!step.over) settle(step, ev.stopped ? "stopped" : "failed");
  if (ev.error) {
    c.text.classList.add("error");
    c.text.textContent = `Something went wrong: ${ev.error}`;
  } else if (!ev.streamed && ev.text) {
    c.raw = ev.text;
    c.text.innerHTML = md(ev.text);
  }
  // Steps she took fold into one line you can open
  if (c.steps.length) {
    c.todo.hidden = true;
    const b = document.createElement("button");
    b.className = "steps";
    b.setAttribute("aria-expanded", "false");
    b.innerHTML = `${ICON.tick}<span></span><span class="chev">${ICON.chev}</span>`;
    b.children[1].textContent = summary(c.steps);
    b.onclick = () => { const open = c.todo.hidden; c.todo.hidden = !open; b.setAttribute("aria-expanded", String(open)); };
    c.body.prepend(b);
  } else {
    c.todo.remove();
  }
  if (ev.stopped) {
    const s = document.createElement("div");
    s.className = "stopped"; s.textContent = "Stopped";
    c.text.after(s);
  }
  if (!ev.error && (c.raw || ev.stopped)) c.body.append(replyActions(c));
  drawSend();
  scrollDown();
}
function replyActions(c) {
  const row = document.createElement("div");
  row.className = "acts";
  const button = (icon, label, fn) => {
    const b = document.createElement("button");
    b.className = "ib"; b.innerHTML = icon; b.title = label; b.setAttribute("aria-label", label);
    b.onclick = () => fn(b);
    row.append(b);
    return b;
  };
  button(ICON.copy, "Copy", async b => {
    try { await navigator.clipboard.writeText(c.raw); b.classList.add("done"); setTimeout(() => b.classList.remove("done"), 1200); } catch { }
  });
  if (c.asked) button(ICON.retry, "Try again", () => { addYou(c.asked); api().send(c.asked, []); });
  if (voice.voice && c.raw) button(ICON.speak, "Read it aloud", () => api().read_aloud(c.raw));
  return row;
}

// Her job alerts: a card in the chat, and her pop-in when you're on another panel
function notice(text) {
  const el = addTurn("notice");
  const card = document.createElement("div");
  card.className = "card";
  card.innerHTML = `<div class="text">${md(text)}</div><button class="btn primary small">View</button>`;
  card.querySelector("button").onclick = () => show("jobs");
  el.querySelector(".body").append(card);
  scrollDown();
  if (panel !== "chat") showPop(text);
  refreshJobs();
}
let popTimer = null;
function showPop(text) {
  $("popText").innerHTML = md(text);
  const onJobs = panel === "jobs";
  $("popYes").hidden = onJobs;
  $("popNo").textContent = onJobs ? "OK" : "Later";
  $("pop").hidden = false;
  placeAvatar();
  armPop();
}
function armPop() { clearTimeout(popTimer); popTimer = setTimeout(hidePop, 12000); }
function hidePop() {
  clearTimeout(popTimer);
  if ($("pop").hidden) return;
  $("pop").hidden = true;
  placeAvatar();
}
$("popYes").onclick = () => { hidePop(); show("jobs"); };
$("popNo").onclick = hidePop;
$("pop").onmouseenter = () => clearTimeout(popTimer);
$("pop").onmouseleave = armPop;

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
  card.innerHTML = `<header><b>${ev.kind.startsWith("run") ? "Run this?" : "Make this change?"}</b><span>${esc(ev.kind)}</span></header>
    <div class="diff">${diffHtml(ev.kind, ev.details)}</div>
    <footer title="Click, or type y / n. Your voice never approves."><button class="btn primary small">Approve</button><button class="btn small">Reject</button></footer>`;
  const [yes, no] = card.querySelectorAll("footer .btn");
  const choose = v => { if (card.dataset.answered) return; card.dataset.answered = "1"; yes.disabled = no.disabled = true; api().answer(ev.id, v); };
  yes.onclick = () => choose(true);
  no.onclick = () => choose(false);
  const el = addTurn("approval");
  el.querySelector(".body").append(card);
  approvals[ev.id] = card;
  scrollDown(true);
}
function approvalDone(ev) {
  const card = approvals[ev.id];
  if (!card) return;
  delete approvals[ev.id];
  card.classList.add("done");
  card.querySelector("footer").insertAdjacentHTML("beforeend",
    `<span class="verdict ${ev.yes ? "yes" : "no"}">${ev.yes ? "Approved" : "Rejected"}</span>`);
}

// ---------- events from Python ----------
window.coco = {
  receive(events) {
    for (const ev of events) {
      try { handle(ev); } catch (e) { console.error(e, ev); }
    }
  },
  mouth(v) { if (avatar) avatar.mouth(v); },     // Fallback: her voice's loudness while she talks
  mouthTrack(track) { if (avatar && avatar.mouthTrack) avatar.mouthTrack(track); },   // Stage 2: 60 Hz vowel track
  react(emotion) { if (avatar && avatar.react) avatar.react(emotion); },              // Stage 3: reaction clip + face
  gazeTo(gx, gy) { if (avatar && avatar.gazeTo) avatar.gazeTo(gx, gy); },             // Stage 4: mouse gaze override
  pointAt(dx, dy, dz, holdS) { return !!(avatar && avatar.pointAt && avatar.pointAt(dx, dy, dz, holdS)); },   // Stage 5: pointing clip + gaze
  sit(hint) { return !!(avatar && avatar.sit && avatar.sit(hint)); },                                          // Stage 6: seated idle
  stand() { if (avatar && avatar.stand) avatar.stand(); },
  walk(dir) { return !!(avatar && avatar.walk && avatar.walk(dir)); },                                        // Stage 4: 360° walk direction/null
  walkVec(vx, vy) { return !!(avatar && avatar.walkVec && avatar.walkVec(vx, vy)); },
  pause(p) { appPaused = !!p; placeAvatar(); },   // Minimized: the mascot draws her instead
  frames() { return avatar ? avatar.frames : 0; },
  show,                                           // Back from the mascot to a panel (Api.to_window)
};
function handle(ev) {
  switch (ev.type) {
    case "state": setState(ev.state, ev.detail); break;
    case "user": addYou(ev.text); break;
    case "reply_start": startReply(); break;
    case "text":
      if (!current) startReply();
      current.raw += ev.text;
      current.text.innerHTML = md(current.raw);
      current.live.hidden = true;   // Her words are the sign she's working now
      scrollDown();
      break;
    case "reply_end": endReply(ev); break;
    case "tool": toolStarted(ev.name); break;
    case "tool_done": toolFinished(ev.name, ev.ok); break;
    case "approval": showApproval(ev); break;
    case "approval_done": approvalDone(ev); break;
    case "activity": addActivity(ev); break;
    case "notice": notice(ev.text); break;   // Her job alerts (window.needs_you and friends)
    case "jobs-updated": refreshJobs(); break;   // An email check or a job search finished
    case "problem": banner(ev.text); break;
    case "voice": showVoice(ev); break;
    case "voice_status":
      flash = ev.text; drawStatus();
      clearTimeout(handle.flashTimer);
      handle.flashTimer = setTimeout(() => { flash = null; drawStatus(); }, 5000);
      addActivity({ time: new Date().toLocaleTimeString(), what: "Voice", detail: ev.text });
      break;
    case "cleared": thread.replaceChildren(); current = null; drawSend(); break;
  }
}
const shownBanners = new Set();
function banner(text) {
  if (!text || shownBanners.has(text)) return;
  shownBanners.add(text);
  const b = document.createElement("div");
  b.className = "banner"; b.textContent = text;
  $("banners").append(b);
}

// ---------- the message box ----------
const input = $("input"), sendBtn = $("send"), stopBtn = $("stopBtn"), attBox = $("attachments"), menu = $("addMenu"), chat = $("chat");
const MAX_MB = 20;   // Bigger files are refused (Python checks too), with the reason on the chip
let bar = [];        // Chips waiting to go: { id, name, kind, size, error, thumb } from Python, or { loading }
const ext = name => (name.split(".").pop() || "").slice(0, 4).toUpperCase();
const size = b => b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(0)} KB` : `${(b / 1048576).toFixed(1)} MB`;
const sendable = () => bar.filter(a => a.id && !a.error);

// While she's writing or talking, send becomes stop
function drawSend() {
  const busy = !!current || ["thinking", "tool", "speaking"].includes(lastState[0]);
  sendBtn.hidden = busy;
  stopBtn.hidden = !busy;
}
function refresh() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 200) + "px";
  sendBtn.classList.toggle("ready", !!input.value.trim() || sendable().length > 0);
}
function chip(a, removable) {
  const d = document.createElement("div");
  d.className = "att" + (a.error ? " big" : "") + (a.loading ? " loading" : "");
  const ic = a.kind === "screen" ? ICON.screen : a.thumb && a.thumb.startsWith("data:image/") ? `<img src="${esc(a.thumb)}" alt="">` : esc(ext(a.name));
  const note = a.loading ? "adding…" : a.error ? a.error : a.kind === "screen" ? "when she answers" : size(a.size);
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
document.querySelectorAll("[data-pick]").forEach(b => b.onclick = () => pick(b.dataset.pick));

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
    if (files.length || !/^clear[\s.!?]*$/i.test(text)) addYou(text, files);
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
stopBtn.onclick = () => api().stop_reply();
$("plus").onclick = e => { e.stopPropagation(); menu.classList.toggle("open"); };
document.addEventListener("click", e => { if (!menu.contains(e.target)) menu.classList.remove("open"); });
// Drag files anywhere over the window. preventDefault on drop: otherwise the page would open the file itself.
let depth = 0;
const hasFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
document.addEventListener("dragenter", e => { if (!hasFiles(e)) return; e.preventDefault(); depth++; if (panel !== "chat") show("chat"); chat.classList.add("dragging"); });
document.addEventListener("dragleave", e => { if (hasFiles(e) && --depth <= 0) { depth = 0; chat.classList.remove("dragging"); } });
document.addEventListener("dragover", e => e.preventDefault());
document.addEventListener("drop", e => {
  e.preventDefault();
  depth = 0; chat.classList.remove("dragging");
  if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files);
});

// ---------- voice: the mic in the message box, mute under her, the status line switches listening ----------
function showVoice(v) {
  voice = v;
  $("muteBtn").hidden = !v.voice;
  $("talkBtn").hidden = !v.can_listen;
  $("muteBtn").classList.toggle("muted", !!v.muted);
  $("muteBtn").title = v.muted ? "Unmute her voice" : "Mute her voice";
  $("muteBtn").setAttribute("aria-label", $("muteBtn").title);
  if (v.problem) banner(v.problem);
  drawStatus();
}
$("status").onclick = async () => { if (voice.can_listen) showVoice(await api().set_listening(!voice.listening)); };
$("muteBtn").onclick = async () => showVoice(await api().set_muted(!voice.muted));
$("talkBtn").onclick = () => api().talk_now();
$("shrinkBtn").onclick = () => api().to_mascot();

// ---------- activity ----------
function addActivity(ev) {
  const row = document.createElement("div");
  row.className = "ev";
  row.innerHTML = `<time>${esc(String(ev.time).slice(0, 5))}</time><span class="line"></span><div class="what">${esc(ev.what)}${ev.detail ? `<small>${esc(ev.detail)}</small>` : ""}</div>`;
  $("timeline").prepend(row);
  while ($("timeline").children.length > 300) $("timeline").lastChild.remove();
}

// ---------- jobs: Applied, To apply, Needs you ----------
const STAGE_WORD = { applied: "Waiting", assessment: "Assessment", interview: "Interview", offer: "Offer", rejected: "Rejected", withdrawn: "Withdrawn" };
const STAGE_ORDER = ["interview", "offer", "assessment", "applied", "rejected", "withdrawn"];
let jobs = null, jobTab = "applied", stageFilter = "all", showSetup = false;
const stageWord = s => STAGE_WORD[s] || s;
function shortDate(iso) {
  if (!iso) return "";
  const d = new Date(String(iso).slice(0, 10) + "T00:00");
  if (isNaN(d)) return "";
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((today - d) / 86400000);
  return days === 0 ? "Today" : days === 1 ? "Yesterday" : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
const matches = (q, ...fields) => !q || fields.some(f => String(f || "").toLowerCase().includes(q));

async function refreshJobs() {   // After news: redraw if it's open, else just the rail's dot
  if (panel === "jobs") return loadJobs();
  try { jobsDot(await api().jobs()); } catch { }
}
function jobsDot(d) { $("jobsDot").hidden = !(d && !d.error && d.needs && d.needs.length); }
async function loadJobs() {
  jobs = await api().jobs();
  jobsDot(jobs);
  drawJobs();
}
function drawJobs() {
  const body = $("jobsBody"), d = jobs;
  if (!d) return;
  if (d.error) {
    body.innerHTML = `<div class="empty">No job data yet.<div class="sub">${esc(d.error)}</div></div>`;
    return;
  }
  const q = $("jobSearch").value.trim().toLowerCase();
  const toApply = [...d.fill, ...d.yourself.map(j => ({ ...j, yourself: true }))];
  const counts = { applied: (d.applied || []).length, toapply: toApply.length, needs: d.needs.length };
  const setup = d.connected ? "" : `
    <div class="setup"><span class="grow">Chrome extension not connected</span><button class="btn small" id="setupBtn">${showSetup ? "Hide" : "Set up"}</button></div>
    ${showSetup ? `<ol class="setup-steps">
      <li>In Chrome, open <code>chrome://extensions</code> and turn on Developer mode.</li>
      <li>Load unpacked: <code>${esc(d.extension)}</code></li>
      <li>In its Options, paste <code>${esc(d.key)}</code> <button class="btn small" id="copyKey">Copy key</button></li></ol>` : ""}`;
  const email = d.email || {};
  const checked = email.last ? `Last checked ${esc(email.last.replace("T", " ").slice(0, 16))}` : "Not checked yet";
  const tab = (id, label, extra = "") => `<button role="tab" data-tab="${id}" class="${jobTab === id ? "on" : ""}" aria-selected="${jobTab === id}">${label}${extra}</button>`;
  body.innerHTML = `${setup}
    <div class="bar">
      <div class="tabs" role="tablist">
        ${tab("applied", `Applied ${counts.applied}`)}${tab("toapply", `To apply ${counts.toapply}`)}${tab("needs", "Needs you", counts.needs ? ` <span class="badge">${counts.needs}</span>` : "")}
      </div>
      <button class="ib" id="checkEmail" ${email.checking ? "disabled" : ""} aria-label="Check email" title="${email.checking ? "Checking your email" : `Check email · ${checked}`}">${ICON.mail}</button>
      <span class="grow"></span>
      ${jobTab === "toapply" ? `<span class="note">${esc(d.wait || `${d.status.today} of ${d.status.cap} today`)}</span>
        <button class="btn primary small" id="startApplying" ${d.wait ? "disabled" : ""}>${d.auto ? "Start applying" : "Open the next job"}</button>` : ""}
    </div>
    ${jobTab === "applied" ? appliedTab(d, q) : jobTab === "toapply" ? toApplyTab(toApply, q) : needsTab(d, q)}`;
  wireJobs(d);
}

// Every application and where it stands: hers and the ones found in your email (job_tracker.py)
function appliedTab(d, q) {
  const apps = d.applied || [];
  const count = s => apps.filter(a => a.stage === s).length;
  const shown = ["interview", "assessment", "applied", "rejected", "offer", "withdrawn"]
    .filter(s => count(s) || ["interview", "assessment", "applied", "rejected"].includes(s));
  const chipFor = (id, label, n) => `<button class="chip ${stageFilter === id ? "on" : ""}" data-filter="${id}"><span class="sd ${id}"></span>${label} ${n}</button>`;
  const rank = a => STAGE_ORDER.indexOf(a.stage);
  const rows = apps.filter(a => (stageFilter === "all" || a.stage === stageFilter) && matches(q, a.company, a.title))
    .sort((a, b) => rank(a) - rank(b) || String(b.updated || b.applied).localeCompare(String(a.updated || a.applied)));
  const opts = a => d.stages.map(s => `<option value="${esc(s)}" ${s === a.stage ? "selected" : ""}>${esc(stageWord(s))}</option>`).join("");
  const row = a => `<div class="tr" title="${esc(a.events.map(e => `${e.at.slice(0, 10)} ${stageWord(e.stage)}: ${e.subject || "(you)"}`).join("\n"))}">
      <span class="co">${esc(a.company)}</span><span class="role">${esc(a.title || "—")}</span>
      <label class="stage"><span class="sd ${esc(a.stage)}"></span>${esc(stageWord(a.stage))}<select data-stage="${esc(a.key)}" aria-label="Stage">${opts(a)}</select></label>
      <span class="when">${esc(shortDate(a.updated || a.applied))}</span></div>`;
  return `<div class="chips">${chipFor("all", "All", apps.length)}${shown.map(s => chipFor(s, stageWord(s), count(s))).join("")}</div>
    <div class="table applied"><div class="tr head"><span>Company</span><span>Role</span><span>Stage</span><span class="when">Updated</span></div>
    ${rows.map(row).join("") || '<div class="tr"><span class="empty">Nothing here.</span></div>'}</div>`;
}
const appliedBtn = j => `<button class="ib" data-applied="${esc(j.id)}" aria-label="I applied" title="I applied">${ICON.tick}</button>`;
const skipBtn = j => `<button class="ib" data-skip="${esc(j.id)}" aria-label="Skip" title="Skip">${ICON.cross}</button>`;
function toApplyTab(list, q) {
  const rows = list.filter(j => matches(q, j.company, j.title, j.locations));
  const row = j => `<div class="tr link" data-open="${esc(j.id)}" title="Open the posting">
      <span class="fit ${Number(j.fit) >= 9 ? "hi" : ""}">${esc(j.fit)}</span>
      <span class="role">${esc(j.title)}${j.yourself ? ' <span class="tag" title="Needs an account on their site">yourself</span>' : ""}</span>
      <span class="co">${esc(j.company)}</span>
      <span class="where">${j.favored ? '<span class="local" title="Your area"></span>' : ""}${esc(j.locations)}</span>
      <span class="row-acts">${appliedBtn(j)}${skipBtn(j)}</span></div>`;
  return `<div class="table toapply"><div class="tr head"><span>Fit</span><span>Role</span><span>Company</span><span>Where</span><span></span></div>
    ${rows.map(row).join("") || '<div class="tr"><span class="empty">Nothing here.</span></div>'}</div>`;
}
function needsTab(d, q) {
  const rows = d.needs.filter(j => matches(q, j.company, j.title));
  const row = j => `<div class="tr"><span class="role">${esc(j.title)}${j.note ? `<div class="sub">${esc(j.note)}</div>` : ""}</span>
      <span class="co">${esc(j.company)}</span>
      <span class="row-acts" style="opacity:1"><button class="btn small primary" data-open="${esc(j.id)}">Open</button>${appliedBtn(j)}${skipBtn(j)}</span></div>`;
  return `${askBlock(d)}
    ${rows.length ? `<div class="table needs">${rows.map(row).join("")}</div>` : '<div class="empty">Nothing needs you.</div>'}`;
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
    const options = (q.options || []).filter(o => o && !/^select/i.test(o));
    const field = q.statement ? `<span class="tag">tick it on the form yourself</span><span class="grow"></span>`
      : options.length ? `<select aria-label="Your answer">${["", ...options].map(o => `<option>${esc(o)}</option>`).join("")}</select><button class="btn small primary" data-answer>Save</button>`
      : `<input type="text" placeholder="Your answer" aria-label="Your answer"><button class="btn small primary" data-answer>Save</button>`;
    return `<div class="ask" data-label="${esc(q.label)}"><div class="q">${esc(q.label)}</div>
      <div class="sub">${esc([...new Set(q.jobs)].join(", "))}</div>
      <div class="ask-acts">${field}<button class="btn small" data-clear title="Jobs waiting only on this go back in her queue">Clear</button></div></div>`;
  }).join("")}</div>`;
}
function wireJobs(d) {
  const body = $("jobsBody");
  const busy = async (el, fn, reload = true) => { el.disabled = true; try { await fn(); } finally { el.disabled = false; } if (reload) loadJobs(); };
  body.querySelectorAll("[data-tab]").forEach(b => b.onclick = () => { jobTab = b.dataset.tab; drawJobs(); });
  body.querySelectorAll("[data-filter]").forEach(b => b.onclick = () => { stageFilter = b.dataset.filter; drawJobs(); });
  body.querySelectorAll("[data-open]").forEach(el => el.onclick = e => { if (e.target.closest("[data-applied], [data-skip]")) return; busy(el, () => api().open_job(el.dataset.open), false); });
  body.querySelectorAll("[data-skip]").forEach(b => b.onclick = () => busy(b, () => api().skip_job(b.dataset.skip)));
  body.querySelectorAll("[data-applied]").forEach(b => b.onclick = () => busy(b, () => api().mark_applied(b.dataset.applied)));
  body.querySelectorAll("[data-stage]").forEach(s => s.onchange = () => busy(s, () => api().set_stage(s.dataset.stage, s.value)));
  body.querySelectorAll("[data-answer]").forEach(b => b.onclick = () => {
    const box = b.closest(".ask"), field = box.querySelector("select, input");
    if (field.value.trim()) busy(b, () => api().answer_question(box.dataset.label, field.value));
  });
  body.querySelectorAll("[data-clear]").forEach(b => b.onclick = () => busy(b, () => api().clear_question(b.closest(".ask").dataset.label)));
  const check = $("checkEmail");
  if (check) check.onclick = async () => { check.disabled = true; check.title = "Checking your email"; await api().check_email(); };
  const start = $("startApplying");
  if (start) start.onclick = async () => { start.disabled = true; await api().start_applying(); setTimeout(loadJobs, 1500); };
  const setupBtn = $("setupBtn");
  if (setupBtn) setupBtn.onclick = () => { showSetup = !showSetup; drawJobs(); };
  const copy = $("copyKey");
  if (copy) copy.onclick = async () => {
    try { await navigator.clipboard.writeText(d.key); copy.textContent = "Copied"; }
    catch { copy.textContent = "Select it and press Ctrl+C"; }
  };
}
$("jobSearch").addEventListener("input", drawJobs);

// ---------- memory ----------
async function loadMemory() { drawMemory(await api().memory()); }
function drawMemory(d) {
  const body = $("memoryBody");
  body.innerHTML = d.sections.map(s => `<div class="mem-section"><h2>${esc(s.name)}</h2>` +
    (s.items.length ? `<div class="mem-list">${s.items.map(f => `<div class="mem"><span>${esc(f)}</span><button class="ib" data-forget="${esc(f)}" aria-label="Forget" title="Forget">${ICON.cross}</button></div>`).join("")}</div>`
                    : '<div class="empty">Nothing yet.</div>') + "</div>").join("");
  body.querySelectorAll("[data-forget]").forEach(b => b.onclick = async () => {
    if (!confirm(`Make her forget: "${b.dataset.forget}"?`)) return;
    drawMemory(await api().forget(b.dataset.forget));
  });
}

// ---------- start ----------
show("chat");
window.addEventListener("pywebviewready", async () => {
  const info = await api().hello();
  showVoice(info.voice);
  clipUrls = Array.isArray(info.animations) ? info.animations : [];
  showAvatar(info.avatar);
  const projects = info.projects || [];
  $("pickProject").disabled = !projects.length;
  $("pickProject").title = projects.length ? projects.join(", ") : "No project set up yet (the workspace server)";
  (info.problems || []).forEach(banner);
  refreshJobs();
});
refresh();
drawSend();
