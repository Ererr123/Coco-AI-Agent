// Coco's job application filler, in the page (docs/phase-11-job-applications.md, step 4).
// Reads the form's questions, asks Coco's server what goes in each, fills them, and marks what's left for you.
// It never presses Submit: there is no code here that clicks a submit button or submits a form. When YOU
// submit and the page confirms it, it tells Coco, so the application is logged.
(() => {
  if (window.__cocoLoaded) return;
  window.__cocoLoaded = true;

  const send = msg => new Promise(res => chrome.runtime.sendMessage(msg, r => res(r || { ok: false, error: "no reply" })));
  const clean = s => (s || "").replace(/\s+/g, " ").trim();
  const textOf = el => clean(el ? el.innerText || el.textContent : "");
  const visible = el => {
    if (el.type === "file") return true;   // Upload inputs are hidden behind a styled button
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return (r.width > 0 || r.height > 0) && s.visibility !== "hidden" && s.display !== "none";
  };
  const ATTEST = /\b(acknowledg|certif|attest|agree|consent|i have read|i understand|accurate|true and complete|privacy (policy|notice)|terms)\w*/i;

  // ---------- reading the form ----------
  function labelOf(el) {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) return textOf(l);
    }
    const by = el.getAttribute("aria-labelledby");
    if (by) return clean(by.split(/\s+/).map(i => textOf(document.getElementById(i))).join(" "));
    if (el.getAttribute("aria-label")) return clean(el.getAttribute("aria-label"));
    const wrap = el.closest("label");
    if (wrap) {   // Lever wraps the select in its label: its options aren't part of the question
      const c = wrap.cloneNode(true);
      c.querySelectorAll("select, textarea, input").forEach(n => n.remove());
      return clean(c.textContent);
    }
    return questionOf([el]) || clean(el.placeholder);
  }

  // Greenhouse labels both upload buttons just "Attach": the input's id says which is the resume
  function fileLabel(el) {
    const l = labelOf(el), id = (el.id || el.name || "").replace(/[_-]+/g, " ");
    return /^(attach|upload|choose file|browse)?$/i.test(l) ? clean(`${l} ${id}`) : l;
  }

  // The question a group of inputs (radios, checkboxes, a Lever card's select) belongs to: a fieldset's legend,
  // else the text of the nearest block holding them, without the options' own text
  function questionOf(inputs) {
    const fs = inputs[0].closest("fieldset");
    if (fs && fs.querySelector("legend")) return textOf(fs.querySelector("legend"));
    let box = inputs[0].parentElement;
    while (box && !inputs.every(i => box.contains(i))) box = box.parentElement;
    for (let up = 0; box && up < 4; up++, box = box.parentElement) {
      const q = box.querySelector(".application-label, .text, legend, [class*='question'] > label, h3, h4, p");
      const t = q && !inputs.some(i => q.contains(i)) ? textOf(q) : "";
      if (t) return t;
    }
    return "";
  }

  function optionLabel(input) {
    const l = (input.id && document.querySelector(`label[for="${CSS.escape(input.id)}"]`)) || input.closest("label");
    return l ? textOf(l) : clean(input.value);
  }

  let keyed = [], fieldLabels = [];   // key -> {kind, els}, and the question each key was
  function collect() {
    keyed = [];
    const fields = [], groups = new Map();
    const all = [...document.querySelectorAll("input, select, textarea")].filter(el =>
      !["hidden", "submit", "button", "reset", "image"].includes(el.type) && !el.disabled && visible(el)
      && !el.closest("#coco-panel-host"));
    for (const el of all) {
      if (el.type === "radio" || el.type === "checkbox") {
        const gname = el.name || `__unnamed_${keyed.length}_${groups.size}`;
        if (!groups.has(gname)) groups.set(gname, []);
        groups.get(gname).push(el);
        continue;
      }
      const kind = el.type === "file" ? "file" : el.tagName === "SELECT" ? "select" : el.tagName === "TEXTAREA" ? "textarea"
        : el.getAttribute("role") === "combobox" ? "combobox" : "text";
      let label = kind === "file" ? fileLabel(el) : labelOf(el);
      if (el.tagName === "SELECT" && /^cards\[/.test(label)) label = questionOf([el]);   // Lever: the name, not a label
      if (!label && kind !== "file") continue;   // Greenhouse's hidden twins of real fields
      const required = el.required || el.getAttribute("aria-required") === "true" || /[*✱]\s*$/.test(label);
      const options = kind === "select" ? [...el.options].map(o => clean(o.text)) : [];
      keyed.push({ kind, els: [el] });
      fields.push({ key: keyed.length - 1, label, kind, options, required });
    }
    for (const els of groups.values()) {
      const kind = els[0].type;
      const options = els.map(optionLabel);
      // A lone checkbox is its own question ("I acknowledge"); a group's question is the text above it
      const label = els.length === 1 && kind === "checkbox" ? options[0] : questionOf(els) || options.join(" / ");
      keyed.push({ kind, els });
      fields.push({ key: keyed.length - 1, label, kind, options,
                    required: els.some(e => e.required || e.getAttribute("aria-required") === "true") || /[*✱]\s*$/.test(label) });
    }
    fieldLabels = fields.map(f => f.label);
    return fields;
  }

  // ---------- filling ----------
  // React and similar frameworks ignore .value = x: set it through the native setter, then tell them
  function setValue(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  const sleep = ms => new Promise(r => setTimeout(r, ms));

  async function pickCombobox(el, value) {
    el.focus();
    el.click();
    setValue(el, value);
    const want = value.toLowerCase();
    for (let i = 0; i < 20; i++) {   // Options load as you type: up to ~2 s
      await sleep(100);
      const opts = [...document.querySelectorAll("[role='option']")].filter(o => visible(o));
      const best = opts.find(o => textOf(o).toLowerCase() === want) || opts.find(o => textOf(o).toLowerCase().startsWith(want))
        || opts.find(o => textOf(o).toLowerCase().includes(want));
      if (best) {
        best.scrollIntoView({ block: "nearest" });
        best.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
        best.click();
        return true;
      }
    }
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    setValue(el, "");
    return false;
  }

  function attachFile(el, resume) {
    const bytes = Uint8Array.from(atob(resume.data), c => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], resume.name, { type: resume.type }));
    el.files = dt.files;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  async function fillOne(entry, answer, resume) {
    const { kind, els } = entry, el = els[0], v = answer.value;
    if (kind === "file") { if (!resume) return false; attachFile(el, resume); return true; }
    if (kind === "select") {
      const opt = [...el.options].find(o => clean(o.text) === v);
      if (!opt) return false;
      setValue(el, opt.value);
      return true;
    }
    if (kind === "radio" || kind === "checkbox") {
      const target = els.find(e => optionLabel(e) === v);
      if (!target) return false;
      if (!target.checked) target.click();
      return target.checked;
    }
    if (kind === "combobox") return pickCombobox(el, v);
    if (clean(el.value)) return true;   // Already filled (by you, or the site): left alone
    setValue(el, v);
    return true;
  }

  let leftForYou = [];
  async function fill(reply) {
    const { answers, resume, job } = reply;
    let filled = 0;
    leftForYou = [];
    for (const a of answers) {
      const entry = keyed[a.key];
      if (!entry) continue;
      const ok = a.value != null && await fillOne(entry, a, resume);
      if (ok) { filled++; continue; }
      if (a.value != null) a.why = "couldn't fill it here: please check";
      leftForYou.push({ entry, why: a.why, label: fieldLabels[a.key] });
    }
    for (const { entry } of leftForYou) entry.els.forEach(e => (e.style.outline = "2px solid #e0802b"));
    return { filled, left: leftForYou, job };
  }

  // ---------- after YOU submit ----------
  // Logged only once the page confirms it, so a click that hits a validation error isn't counted
  const DONE = /thank(s| you) for (applying|your (application|interest))|application (has been |was )?(submitted|received)|we.ve received your application/i;
  let watching = false;
  function watchForSubmit() {
    document.addEventListener("click", e => {
      const b = e.target.closest("button, input[type=submit]");
      if (!b || watching) return;
      if (!(b.type === "submit" || /submit|apply/i.test(textOf(b) || b.value || ""))) return;
      watching = true;
      const hadForm = !!document.querySelector("form");
      const beforeDone = DONE.test(textOf(document.body));
      const typed = leftForYou.map(x => ({ label: x.label, value: currentValue(x.entry) }))
        .filter(t => t.value && !ATTEST.test(t.label));
      const started = Date.now(), url = location.href;
      const timer = setInterval(async () => {
        const urlConfirmed = location.href !== url && /\/thanks|confirmation|submitted/i.test(location.pathname);
        const textConfirmed = DONE.test(textOf(document.body)) && (!beforeDone || !hadForm || !document.querySelector("form"));
        if (urlConfirmed || textConfirmed) {
          clearInterval(timer);
          const r = await send({ type: "submitted", url, title: document.title, typed });
          status(r.ok ? `Logged. ${r.data.remembered.length ? "Saved your new answers for next time." : ""}` : r.error);
        } else if (Date.now() - started > 20000) {
          clearInterval(timer);
          watching = false;   // Not confirmed (a validation error?): the next Submit click is watched again
        }
      }, 500);
    }, true);
  }

  function currentValue(entry) {
    const { kind, els } = entry;
    if (kind === "radio" || kind === "checkbox") return els.filter(e => e.checked).map(optionLabel).join(", ");
    if (kind === "select") return clean(els[0].selectedOptions[0] && els[0].selectedOptions[0].text);
    if (kind === "file") return "";
    return clean(els[0].value);
  }

  // ---------- the panel ----------
  let panel;
  function status(text) { if (panel) panel.querySelector("#msg").textContent = text; }

  function makePanel() {
    const host = document.createElement("div");
    host.id = "coco-panel-host";
    host.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483647";
    const root = host.attachShadow({ mode: "open" });
    root.innerHTML = `<style>
      .p{font:13px system-ui;background:#fff;color:#222;border:1px solid #c9a27a;border-radius:10px;padding:10px 12px;width:280px;box-shadow:0 4px 16px #0003}
      b{color:#7a4a1e} button{margin:6px 6px 0 0;padding:5px 10px;border-radius:6px;border:1px solid #c9a27a;background:#fff7ef;cursor:pointer}
      ul{margin:6px 0 0;padding-left:18px;max-height:160px;overflow:auto} li{cursor:pointer;margin:2px 0} small{color:#666}</style>
      <div class="p"><b>Coco</b> <small id="job"></small><div id="msg">Ready to fill this application.</div><ul id="left"></ul>
      <button id="fill">Fill</button><button id="next">Next job</button><button id="skip">Skip this job</button>
      <div><small>You check everything and press Submit yourself.</small></div></div>`;
    document.documentElement.appendChild(host);
    panel = root;
    root.querySelector("#fill").onclick = run;
    root.querySelector("#next").onclick = async () => { const r = await send({ type: "next" }); if (!r.ok) status(r.error); else if (r.data.wait) status(r.data.wait); };
    root.querySelector("#skip").onclick = async () => {
      const reason = prompt("Why skip it? (optional)") || "";
      const r = await send({ type: "skip", url: location.href, reason });
      status(!r.ok ? r.error : r.data.wait || "Skipped.");
    };
  }

  async function run() {
    const fields = collect();
    status(`Asking Coco about ${fields.length} fields...`);
    const r = await send({ type: "answers", url: location.href, title: document.title, fields });
    if (!r.ok) return status(r.error);
    const out = await fill(r.data);
    if (out.job) panel.querySelector("#job").textContent = `${out.job.company} · fit ${out.job.fit}`;
    status(`Filled ${out.filled}. Resume: ${r.data.resume ? r.data.resume.name : "none found"}.` +
           (out.left.length ? ` Left for you (${out.left.length}):` : " Nothing left: check it and submit."));
    const ul = panel.querySelector("#left");
    ul.innerHTML = "";
    for (const x of out.left) {
      const li = document.createElement("li");
      li.textContent = `${x.label.slice(0, 70)} — ${x.why}`;
      li.onclick = () => x.entry.els[0].scrollIntoView({ block: "center" });
      ul.appendChild(li);
    }
  }

  // Only on pages with an application form (job listings without one get no panel)
  async function start() {
    for (let i = 0; i < 20 && !document.querySelector("input[type=file], input[type=email], form input"); i++) await sleep(500);
    if (!document.querySelector("input[type=file], input[type=email], form input")) return;
    makePanel();
    watchForSubmit();
    const r = await send({ type: "auto" });
    if (r.ok && r.data.auto) setTimeout(run, 1500);   // Opened from "Next job": fill straight away
  }

  window.__coco = { collect, fill, run, labelOf, questionOf };   // For the tests
  start();
})();
