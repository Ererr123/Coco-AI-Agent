// Coco's job application filler, in the page (docs/phase-11-job-applications.md, step 4).
// Reads the form's questions, asks Coco's server what goes in each, fills them, and marks what's left for you.
// When you submit and the page confirms it, it tells Coco, so the application is logged.
// Auto-submit (2026-12-16, `auto_submit: yes` in profile.md): only in a tab Coco opened ("Next job", or a link
// ending in #coco-auto), and only when no required question is left for you and no CAPTCHA is showing, it clicks
// the form's own Submit button once. A CAPTCHA is never touched: that form goes on your "needs you" list. Then the
// same tab goes on to the next job, within the server's limits.
(() => {
  if (window.__cocoLoaded) return;
  window.__cocoLoaded = true;

  // After the extension is reloaded, a page's old script can't reach it any more: that's an error reply, not a crash
  // A reply that never comes (a debugger command stuck on the page) stops waiting after `ms`, when given
  const send = (msg, ms) => new Promise(res => {
    if (ms) setTimeout(() => res({ ok: false, error: "no reply in time" }), ms);
    try {
      chrome.runtime.sendMessage(msg, r => res(chrome.runtime.lastError ? { ok: false, error: chrome.runtime.lastError.message }
                                                                          : r || { ok: false, error: "no reply" }));
    } catch (e) { res({ ok: false, error: String(e.message || e) }); }
  });
  const clean = s => (s || "").replace(/\s+/g, " ").trim();
  const textOf = el => clean(el ? el.innerText || el.textContent : "");
  const visible = el => {
    if (el.type === "file") return true;   // Upload inputs are hidden behind a styled button
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return (r.width > 0 || r.height > 0) && s.visibility !== "hidden" && s.display !== "none";
  };
  const ATTEST = /\b(acknowledg|certif|attest|agree|consent|i have read|i understand|accurate|true and complete|privacy (policy|notice)|terms|signature|e-?sign|sign (here|below|your))\w*/i;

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
    return entryLabel([el]) || questionOf([el]) || clean(el.placeholder);
  }

  // Forms that wrap each question in its own box (Ashby's "field entry"): that box's title. Without this, a field
  // next to an upload got the upload's "or drag and drop here" as its question (seen on a real Ashby form)
  function entryLabel(inputs) {
    const box = inputs[0].closest("[class*='field-entry'], [class*='fieldEntry'], [data-field-path]");
    if (!box || !inputs.every(i => box.contains(i))) return "";
    const t = box.querySelector("[class*='question-title'], label");
    return t && !inputs.some(i => t.contains(i)) ? textOf(t) : "";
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
    const entry = entryLabel(inputs);
    if (entry) return entry;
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

  let keyed = [], fieldLabels = [], fieldRequired = [];   // key -> {kind, els}, and each key's question and required
  function collect() {
    keyed = [];
    const fields = [], groups = new Map();
    const all = [...document.querySelectorAll("input, select, textarea")].filter(el =>
      !["hidden", "submit", "button", "reset", "image"].includes(el.type) && !el.disabled && visible(el)
      && !el.closest("#coco-panel-host")
      // A dropdown's hidden "required" twin (Greenhouse's react-select): not a question, though a heading can name it
      && !(el.type !== "file" && el.getAttribute("aria-hidden") === "true" && el.tabIndex < 0));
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
      // Greenhouse's education block labels its dates just "End date month": say whose dates they are
      if (/^(start|end)-(month|year)--\d+$/.test(el.id) || (/^(start|end) date/i.test(label)
          && el.closest("[class*='education' i], [id*='education' i]"))) label = `Education ${label}`;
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
    fieldRequired = fields.map(f => !!f.required);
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

  // Real key presses and clicks, sent by the extension through Chrome's debugger: Greenhouse's dropdowns ignore
  // scripted events and open only for real input (checked 2026-12-16). Chrome shows "started debugging this
  // browser" while it's attached. Where it isn't available (the tests' pages), scripted events are used instead
  let realInput = null;   // Unknown until first used; then whether it works
  async function real(msg) {
    if (realInput === false) return false;
    const r = await send(msg, 20000);
    if (r.ok) return realInput = true;
    // A slow reply (a background tab is throttled) fails this one only; an error from the debugger stops real input
    if (r.error !== "no reply in time") realInput = false;
    return false;
  }
  // A real click lands on whatever is on top at that point: her own panel (bottom right, where Greenhouse puts its
  // Submit button) is hidden for it, and if something else still covers the element, no click: the caller clicks
  // the element directly
  async function realClick(el) {
    el.scrollIntoView({ block: "center" });
    await sleep(120);
    const host = document.getElementById("coco-panel-host");
    if (host) host.style.visibility = "hidden";
    try {
      const r = el.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
      const top = document.elementFromPoint(x, y);
      if (!top || !(top === el || el.contains(top))) return false;
      return await real({ type: "click", x, y });
    } finally { if (host) host.style.visibility = ""; }
  }
  const comboList = el => {
    const id = el.getAttribute("aria-controls") || el.getAttribute("aria-owns");
    return id ? document.getElementById(id) : null;
  };

  // A dropdown's choices show only once it's open: opened (ArrowDown), read and closed, so the answer can be one of them
  async function readComboOptions(el) {
    el.scrollIntoView({ block: "center" });
    el.focus();
    if (!await real({ type: "keys", keys: ["ArrowDown"] })) return [];
    await sleep(350);
    const list = comboList(el);
    const texts = list ? [...list.querySelectorAll("[role='option']")].map(textOf).filter(Boolean) : [];
    await real({ type: "keys", keys: ["Escape"] });
    el.blur();
    return texts.length > 300 ? [] : texts;   // A country-sized list: typed and matched instead
  }

  async function pickCombobox(el, value) {
    el.scrollIntoView({ block: "center" });
    el.focus();
    const typed = await real({ type: "type", text: value });
    if (!typed) { el.click(); setValue(el, value); }
    const want = value.toLowerCase();
    // Its own list when it names one (another open dropdown's options aren't its answers); a whole-word start only,
    // so "No" never picks "Not a protected veteran"
    const startsWord = t => t.startsWith(want) && !/[a-z0-9]/.test(t.charAt(want.length));
    // "Springfield, IL" for "Springfield, Illinois, United States": each typed word starts a word of the option, in order
    const words = want.split(/[^a-z0-9]+/).filter(Boolean);
    const wordsStart = t => { const ow = t.split(/[^a-z0-9]+/).filter(Boolean); let j = 0;
      for (const w of words) { while (j < ow.length && !ow[j].startsWith(w)) j++; if (j++ >= ow.length) return false; } return true; };
    for (let i = 0; i < 60; i++) {   // Options load as you type (a city search can take seconds): up to ~6 s
      await sleep(100);
      const list = comboList(el);
      const opts = [...(list || document).querySelectorAll("[role='option']")].filter(o => visible(o));
      const near = opts.filter(o => wordsStart(textOf(o).toLowerCase()));
      const best = opts.find(o => textOf(o).toLowerCase() === want) || opts.find(o => startsWord(textOf(o).toLowerCase()))
        || (near.length === 1 ? near[0] : null);
      if (best) {
        // Picked with the keyboard: down to it from the first (highlighted) option, then Enter. A click on an option
        // didn't always take on Greenhouse; Enter did
        if (typed && list && await real({ type: "keys", keys: [...Array(opts.indexOf(best)).fill("ArrowDown"), "Enter"] })) {
          await sleep(150);
          return true;
        }
        if (!(typed && await realClick(best))) {
          best.scrollIntoView({ block: "nearest" });
          best.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
          best.click();
        }
        await sleep(150);
        return true;
      }
    }
    if (typed) await real({ type: "keys", keys: ["Escape"] });   // Nothing matched: what was typed is dropped
    else { el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); setValue(el, ""); }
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

  let leftForYou = [], lastAnswers = {}, fieldOptions = {};
  const COULDNT = "couldn't fill it here: please check";
  async function fill(reply) {
    const { answers, resume, job } = reply;
    let filled = 0;
    leftForYou = [];
    lastAnswers = {};
    for (const a of answers) {
      const entry = keyed[a.key];
      if (!entry) continue;
      lastAnswers[a.key] = a.value;
      if (autoMode && a.value != null) await sleep(150 + Math.random() * 450);   // A short, uneven pause per field (you, 2026-12-16)
      const ok = a.value != null && await fillOne(entry, a, resume);
      if (ok) { filled++; continue; }
      if (a.value != null) a.why = COULDNT;
      leftForYou.push({ entry, why: a.why, label: fieldLabels[a.key], required: fieldRequired[a.key] });
    }
    for (const { entry } of leftForYou) entry.els.forEach(e => (e.style.outline = "2px solid #e0802b"));
    return { filled, left: leftForYou, job };
  }

  // ---------- after YOU submit ----------
  // Logged only once the page confirms it, so a click that hits a validation error isn't counted
  const DONE = /thank(s| you) for (applying|your (application|interest))|application (has been |was )?(submitted|received)|we.ve received your application/i;
  let watching = false, typedNow = [], codeAsked = false;
  // The site's own check after Submit: a code emailed to you, to confirm you're a human (Greenhouse asks when its
  // invisible check isn't sure). Yours to type: she never reads it from your email
  const HUMAN_CODE = /verification code (was|has been) sent|code .{0,60}confirm (that )?you.re (a )?human|confirm (that )?you.re (a )?human .{0,40}code/i;
  function watchForSubmit() {
    document.addEventListener("click", e => {
      const b = e.target.closest("button, input[type=submit]");
      if (!b || b.closest("#coco-panel-host")) return;
      if (!(b.type === "submit" || /submit|apply/i.test(textOf(b) || b.value || ""))) return;
      // What you typed, as of this click (a second Submit after fixing an error counts its answers too)
      typedNow = leftForYou.map(x => ({ label: x.label, value: currentValue(x.entry) }))
        .filter(t => t.value && !ATTEST.test(t.label));
      const url = location.href, title = document.title;
      // Some sites answer Submit with a whole new page ("/thanks"), and this script goes with the old one: the
      // extension keeps a note for this tab (not the page, which could write its own), and the next page checks it
      send({ type: "pending", note: { url, title, typed: typedNow, auto: autoMode, at: Date.now() } });
      if (watching) return;
      watching = true;
      const hadForm = !!document.querySelector("form");
      const beforeDone = DONE.test(textOf(document.body));
      const started = Date.now();
      const timer = setInterval(async () => {
        const urlConfirmed = location.href !== url && CONFIRM_URL.test(location.pathname);
        const textConfirmed = DONE.test(textOf(document.body)) && (!beforeDone || !hadForm || !document.querySelector("form"));
        if (urlConfirmed || textConfirmed) {
          clearInterval(timer);
          await logged(url, title, typedNow);
        } else if (autoSubmitting && !codeAsked && HUMAN_CODE.test(textOf(document.body))) {
          codeAsked = true;   // Watched for 30 minutes from here: your Submit with the code is logged
          humanCode();
        } else if (Date.now() - started > (codeAsked ? 30 * 60000 : 45000)) {
          clearInterval(timer);
          watching = false;   // Not confirmed (a validation error?): the next Submit click is watched again
          if (autoSubmitting) {
            autoSubmitting = false;
            stuck(["(the form didn't confirm it was sent: an error on it, a check that needs you, or a slow site)"],
                  "submit wasn't confirmed: check whether it went through");
          }
        }
      }, 500);
    }, true);
  }
  // The code is yours to type: this tab stays as it is for you, and the run goes on in a new tab
  async function humanCode() {
    autoSubmitting = false;
    autoMode = false;   // Your tab now: your Submit is logged, and the run carries on only in the new tab
    if (realInput) send({ type: "real-done" });
    const reason = "the site emailed you a code to confirm you're a human";
    status(`Needs you: ${reason}. Type it in here and press Submit: this tab stays open for you. Going on in a new tab.`);
    const r = await send({ type: "stuck", url: location.href, title: document.title, reason,
                           left: ["(type the code from your email into the open tab, then Submit)"] });
    if (r.ok) goNext("", true);
  }
  // A confirmation page's own address: /thanks, /confirmation... as a whole path segment ("/clientsuccess/" isn't)
  const CONFIRM_URL = /\/(thanks|thank-you|confirmation|confirmed|submitted|success)(\/|$)/i;
  const appForm = () => document.querySelector("input[type=file], input[type=email], textarea");

  async function logged(url, title, typed) {
    let r = await send({ type: "submitted", url, title, typed });
    if (!r.ok) { await sleep(2000); r = await send({ type: "submitted", url, title, typed }); }   // One retry
    status(r.ok ? `Logged. ${r.data.remembered && r.data.remembered.length ? "Saved your new answers for next time." : ""}`
                : `Sent, but not logged: ${r.error}. Press "I applied" in Coco's Jobs panel.`);
    if (autoMode) goNext("Sent. ");
  }

  // The page after a Submit that loaded a new page: logged if it confirms. The form again (an error on it): the note
  // is dropped, nothing logged. Anything else (a redirect on the way): the note waits for the next page
  async function confirmPending() {
    const r = await send({ type: "pending?" });
    const p = r.ok && r.data;
    if (!p) return false;
    const confirmed = () => (location.href !== p.url && CONFIRM_URL.test(location.pathname))
      || (DONE.test(textOf(document.body)) && !appForm());
    // A confirmation that renders its text a moment later (a single-page app): watched for up to 8 s
    for (let i = 0; i < 16 && !confirmed() && !appForm(); i++) await sleep(500);
    if (!confirmed()) {
      if (appForm()) send({ type: "pending-clear" });
      return false;
    }
    makePanel();
    autoMode = !!p.auto;
    await logged(p.url, p.title, p.typed || []);
    return true;
  }

  function currentValue(entry) {
    const { kind, els } = entry;
    if (kind === "radio" || kind === "checkbox") return els.filter(e => e.checked).map(optionLabel).join(", ");
    if (kind === "select")   // The placeholder ("Select...", value "") is no answer
      return els[0].value === "" ? "" : clean(els[0].selectedOptions[0] && els[0].selectedOptions[0].text);
    if (kind === "file") return "";
    // A picked choice in a React dropdown (Greenhouse) is shown beside the search box, not in it: the box itself is
    // empty once the choice is made
    if (kind === "combobox" && !clean(els[0].value)) {
      const box = els[0].closest("[class*='value-container']");
      const chosen = box && box.querySelector("[class*='single-value']");
      if (chosen) return clean(textOf(chosen));
    }
    return clean(els[0].value);
  }

  // ---------- auto-submit (only in tabs Coco opened, and only when the profile allows it) ----------
  let autoMode = false, autoSubmitting = false, refills = 0;
  const visibleDeep = el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 30 && r.height > 30 && s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) > 0.1;
  };
  // A CAPTCHA that wants a person: reCAPTCHA's challenge, an hCaptcha challenge, or a visible checkbox widget
  function captchaShowing() {
    return [...document.querySelectorAll("iframe")].some(f =>
      /recaptcha\/(api2|enterprise)\/(bframe|anchor)|hcaptcha\.com|challenges\.cloudflare\.com|turnstile/i.test(f.src || "")
      && !/size=invisible/i.test(f.src || "") && visibleDeep(f));
  }
  function submitButton() {
    const inPanel = b => b.closest("#coco-panel-host");
    const buttons = [...document.querySelectorAll("button, input[type=submit]")].filter(b => !inPanel(b) && visible(b) && !b.disabled);
    return buttons.find(b => /submit/i.test(textOf(b) || b.value || "")) || buttons.find(b => b.type === "submit"
      && /apply|send/i.test(textOf(b) || b.value || ""));
  }
  async function stuck(left, reason, snapshot) {
    if (realInput) send({ type: "real-done" });   // Kept attached for the Submit click; not needed now
    status(`Needs you: ${reason}. It's on your list in Coco's Jobs panel.`);
    const r = await send({ type: "stuck", url: location.href, title: document.title, left, reason, snapshot });
    if (!r.ok) return status(`Needs you: ${reason}. (Coco didn't get the note: ${r.error})`);   // Not on to the next one blind
    if (r.data && r.data.claude) status(`Stuck: ${reason}. Claude's looking at it; on to the next one.`);
    goNext("");
  }
  // What Claude needs to find a filling bug (job_fixer.py): the fields that didn't take, as the page has them. What
  // you typed stays here: only choices (the options, the one picked) and the page's own markup go, with typed values
  // taken out of it (Coco blanks your contact details too)
  const CHOICE = new Set(["select", "radio", "checkbox", "combobox"]);
  function diagnosis(labels) {
    const scrub = html => html.replace(/\svalue="[^"]*"/g, ' value="…"').replace(/<(svg|script|style)\b[\s\S]*?<\/\1>/gi, "");
    const fields = labels.map(l => fieldLabels.indexOf(l)).filter(i => i >= 0).slice(0, 8).map(i => {
      const entry = keyed[i], el = entry.els[0], choice = CHOICE.has(entry.kind);
      let box = el;   // The field with its label: a few levels up, enough markup to see how it's built
      for (let up = 0; up < 5 && box.parentElement && box.outerHTML.length < 800; up++) box = box.parentElement;
      return { label: fieldLabels[i], kind: entry.kind, tag: el.tagName.toLowerCase(), type: el.type || "", id: el.id,
               role: el.getAttribute("role") || "", required: fieldRequired[i],
               wanted: choice ? (lastAnswers[i] ?? null) : (lastAnswers[i] ? "(a typed answer)" : null),
               shown: choice ? currentValue(entry) : (currentValue(entry) ? "(something)" : ""),
               options: (fieldOptions[i] || []).slice(0, 30), html: scrub(box.outerHTML).slice(0, 3000) };
    });
    const errors = [...document.querySelectorAll("[role=alert], [aria-live], [class*=error i]")].map(textOf)
      .filter(Boolean).slice(0, 10).join(" | ").slice(0, 1500);
    const buttons = [...document.querySelectorAll("button, input[type=submit], [role=button]")].slice(0, 30)
      .map(b => (textOf(b) || b.value || "").slice(0, 60));
    return { site: location.hostname, path: location.pathname, extension: chrome.runtime.getManifest ? chrome.runtime.getManifest().version : "",
             realInput, fields, errors, buttons };
  }
  let nextTimer = null;   // One wait at a time: a second goNext replaces the first, so the tab is moved on once
  async function goNext(prefix, newTab = false) {
    clearTimeout(nextTimer);
    await sleep(3000);
    const r = await send({ type: "next", newTab });
    if (!r.ok) return status(prefix + r.error);
    if (r.data.wait) {
      status(prefix + r.data.wait);
      const m = /(\d+) minute/.exec(r.data.wait);
      clearTimeout(nextTimer);
      if (m) nextTimer = setTimeout(() => goNext(prefix, newTab), (Number(m[1]) * 60 + 5) * 1000);   // Spacing: try again then
    }
  }
  // What the form holds now, read back after filling: a value the site rejected or reset counts as empty
  function emptyRequired() {
    return keyed.map((entry, i) => ({ entry, i })).filter(({ entry, i }) => fieldRequired[i] && !(entry.kind === "file"
      ? entry.els[0].files && entry.els[0].files.length : currentValue(entry))).map(({ i }) => fieldLabels[i]);
  }
  async function autoSubmit(out) {
    const required = out.left.filter(x => x.required);
    // Answers she had that the page wouldn't take, and nothing else missing: her bug, so Claude looks first
    if (required.length && required.every(x => x.why === COULDNT))
      return stuck(required.map(x => x.label), "couldn't fill answers it had", diagnosis(required.map(x => x.label)));
    if (required.length) return stuck(required.map(x => x.label), "questions only you can answer");
    if (captchaShowing()) return stuck([], "a CAPTCHA is showing");
    let button = submitButton();
    if (!button) return stuck([], "couldn't find the Submit button", diagnosis([]));
    status("Everything's answered. Submitting...");
    await sleep(2000);   // Let the page finish reacting to the filled fields (uploads, validation)
    if (rebuilt) return;   // The page redrew itself meanwhile: run() fills it again
    // The page drew its fields again (inside the form, her panel untouched): what she filled is in fields no longer on
    // the page, and still reads as filled. Filled again, twice at most
    if (keyed.some(e => e.kind !== "file" && !e.els[0].isConnected) && refills < 2) { refills++; rebuilt = true; return; }
    const empty = emptyRequired();
    if (empty.length) return stuck(empty, "required fields still empty after filling", diagnosis(empty));
    if (!button.isConnected) button = submitButton() || button;
    if (captchaShowing()) return stuck([], "a CAPTCHA is showing");
    if (autoSubmitting || watching) return;   // Already submitted from this page
    autoSubmitting = true;
    if (!await realClick(button)) button.click();
    if (realInput) send({ type: "real-done" });
    await sleep(3000);
    if (!watching && document.contains(button)) button.click();   // The click didn't register (nothing seen): once more, directly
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
      <div><small>In tabs Coco opens, complete forms are submitted for you (if allowed); anything else waits for you.</small></div></div>`;
    document.documentElement.appendChild(host);
    panel = root;
    // A React page that rebuilds itself (its first render not matching the page it was sent) takes the panel away,
    // and any answers filled before then: the panel goes back, and a fill that was running starts over
    new MutationObserver(() => {
      if (host.isConnected) return;
      rebuilt = true;
      document.documentElement.appendChild(host);
    }).observe(document.documentElement, { childList: true, subtree: true });
    root.querySelector("#fill").onclick = run;
    root.querySelector("#next").onclick = async () => { const r = await send({ type: "next" }); if (!r.ok) status(r.error); else if (r.data.wait) status(r.data.wait); };
    root.querySelector("#skip").onclick = async () => {
      const reason = prompt("Why skip it? (optional)") || "";
      const r = await send({ type: "skip", url: location.href, reason });
      status(!r.ok ? r.error : r.data.wait || "Skipped.");
    };
  }

  let running = false;   // One fill at a time: a second click on Fill while one runs is ignored
  let rebuilt = false;   // The page threw its fields away and drew them again while a fill ran
  async function run() {
    if (running) return;
    running = true;
    try {
      for (let tries = 0; tries < 3; tries++) {
        rebuilt = false;
        await runOnce();
        if (!rebuilt) break;
        status("The page redrew itself while filling: filling it again...");
        await settled();
      }
    } finally { running = false; }
  }
  async function runOnce() {
    const fields = collect();
    status(`Reading ${fields.length} fields...`);
    for (const f of fields)
      if (f.kind === "combobox" && !f.options.length) f.options = await readComboOptions(keyed[f.key].els[0]);
    fieldOptions = Object.fromEntries(fields.map(f => [f.key, f.options || []]));
    status(`Asking Coco about ${fields.length} fields...`);
    const r = await send({ type: "answers", url: location.href, title: document.title, fields });
    if (!r.ok) return status(r.error);
    const out = await fill(r.data);
    // Submitted only for a job on your own list, ready to go: a link from anywhere else ending in #coco-auto is filled,
    // never sent
    const auto = autoMode && r.data.auto_submit && r.data.job && r.data.job.status === "ready";
    // Chrome's debugging bar goes away. Not before a Submit: attaching again brings the bar back, which moves the page
    // down under a click already aimed
    if (realInput && !auto) await send({ type: "real-done" });
    if (rebuilt) return;   // What it filled is gone with the old page: run() fills the new one, and only that is sent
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
    if (auto) await autoSubmit(out);
    else if (autoMode && r.data.auto_submit && r.data.job && r.data.job.status !== "ready")
      status(`Filled; not sent: this job is marked "${r.data.job.status}" on your list.`);
  }

  const CLOSED = /(job|position|posting|role) you are looking for is no longer|no longer (open|available|accepting applications)|this (job|position|posting) (has been |is )?(closed|filled)/i;
  const postingClosed = () => /[?&]error=true\b/.test(location.search) || CLOSED.test(textOf(document.body).slice(0, 3000));

  // Only on pages with an application form (job listings without one get no panel). The page after a Submit that
  // loaded a new page is checked first. Only the page itself acts, never a frame inside it
  // Wait for the page to finish starting up: loaded, then nothing on it changing for a moment (capped). Pages built
  // with React draw themselves a second time as they start, and when that draw does not match the page as sent
  // (anything added to it counts) React throws the page away and draws it again, taking filled answers with it
  async function settled(quietMs = 1000, maxMs = 10000) {
    if (document.readyState !== "complete")
      await new Promise(r => { addEventListener("load", r, { once: true }); setTimeout(r, maxMs); });
    let last = Date.now();
    const watch = new MutationObserver(() => { last = Date.now(); });
    watch.observe(document.documentElement, { childList: true, subtree: true });
    const end = Date.now() + maxMs;
    while (Date.now() - last < quietMs && Date.now() < end) await sleep(200);
    watch.disconnect();
  }

  async function start() {
    if (window !== window.top) return;
    if (await confirmPending()) return;
    const hasForm = () => document.querySelector("input[type=file], input[type=email], form input");
    for (let i = 0; i < 20 && !hasForm() && !postingClosed(); i++) await sleep(500);
    await settled();   // Nothing touched before the page is done drawing itself
    const r = await send({ type: "auto" });
    autoMode = (r.ok && r.data.auto) || /coco-auto/.test(location.hash);
    if (postingClosed()) {   // Greenhouse sends a closed job to the company's board ("no longer open"): skipped
      if (autoMode) {
        makePanel();
        status("This posting is closed: skipping it.");
        await sleep(1500);
        const s = await send({ type: "closed", url: location.href });
        if (!s.ok) status(s.error);
      }
      return;
    }
    if (!hasForm()) {
      // A tab Coco opened with no form in it (the posting closed, or a listing page): on your list, and on to the next
      if (autoMode) { makePanel(); stuck(["(no application form on the page: the posting may be closed)"], "no form to fill"); }
      return;
    }
    makePanel();
    watchForSubmit();
    if (autoMode) setTimeout(run, 1500);   // Opened by Coco: fill straight away (and submit, if allowed)
  }

  window.__coco = { collect, fill, run, labelOf, questionOf, captchaShowing, submitButton };   // For the tests
  start();
})();
