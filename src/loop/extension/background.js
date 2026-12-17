// Talks to Coco's job_apply_server.py on this PC. Pages can't reach it: only this worker holds the key.
const DEFAULTS = { port: 8765, key: "" };
// The key stays with the extension's own pages and this worker (content scripts in job sites can't read it)
chrome.storage.local.setAccessLevel && chrome.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" }).catch(() => {});
// Tabs opened with "Next job" fill by themselves. In session storage: Chrome stops this worker when idle,
// and anything kept in a variable would be forgotten
// tab id -> the job link it was opened on (a closed posting redirects, and the link is what the server knows)
async function opened() { return (await chrome.storage.session.get("openedJobs")).openedJobs || {}; }
async function markOpened(id, url) {
  const tabs = await opened();
  if (url) tabs[id] = url; else delete tabs[id];
  await chrome.storage.session.set({ openedJobs: tabs });
}

async function settings() {
  return Object.assign({}, DEFAULTS, await chrome.storage.local.get(["port", "key"]));
}

async function call(method, path, body) {
  const { port, key } = await settings();
  if (!key) throw new Error("No key yet: open the extension's options and paste the key job_apply_server.py printed.");
  let r;
  try {
    r = await fetch(`http://127.0.0.1:${port}${path}`, {
      method, headers: { "X-Coco-Key": key, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) {
    throw new Error("Coco's job server isn't running: start it with  python job_apply_server.py  (in src/loop).");
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `server said ${r.status}`);
  return data;
}

async function nextJob(tabId) {
  // Its version goes along: Chrome runs an unpacked extension's old files until it's reloaded, so newer files on disk
  // (an update, or Claude's fix) come back as {reload: true}
  const out = await call("GET", "/next?v=" + encodeURIComponent(chrome.runtime.getManifest().version))
    .catch(e => { if (/no such endpoint/.test(e.message)) return call("GET", "/next"); throw e; });   // An older server
  if (out.reload) {   // Newer files on disk: the extension reloads with them, and this tab carries on
    await chrome.storage.local.set({ resumeTab: tabId || -1 });
    chrome.runtime.reload();
    return { wait: "Loading Claude's fix..." };
  }
  if (!out.job && tabId) await markOpened(tabId, null);   // The run stopped (a limit, or nothing ready): a normal tab again
  if (out.job) {
    if (tabId) await markOpened(tabId, out.job.url);   // Before the page loads: it asks straight away
    const tab = tabId ? await chrome.tabs.update(tabId, { url: out.job.url }) : await chrome.tabs.create({ url: out.job.url });
    if (!tabId) await markOpened(tab.id, out.job.url);
  }
  return out;
}

// A Submit waiting for its confirmation page, per tab: here, not in the page, which could write its own note
async function pendingNotes() { return (await chrome.storage.session.get("pendingSubmits")).pendingSubmits || {}; }
async function setPending(id, note) {
  const notes = await pendingNotes();
  if (note) notes[id] = note; else delete notes[id];
  await chrome.storage.session.set({ pendingSubmits: notes });
}

// Real key presses and clicks for dropdowns that ignore scripted events (Greenhouse), through Chrome's debugger on
// that tab only. Chrome shows "Coco job applications started debugging this browser" while it's attached
const attached = new Set();
async function attach(tabId) {
  if (attached.has(tabId)) return;
  await chrome.debugger.attach({ tabId }, "1.3");
  attached.add(tabId);
  // The page acts as focused while Chrome isn't the window in front (you're working elsewhere): dropdowns that open
  // and close on focus and blur behave as they do for you
  await chrome.debugger.sendCommand({ tabId }, "Emulation.setFocusEmulationEnabled", { enabled: true }).catch(() => {});
}
async function detach(tabId) {
  if (!attached.has(tabId)) return;
  attached.delete(tabId);
  await chrome.debugger.detach({ tabId }).catch(() => {});
}
chrome.debugger.onDetach.addListener(src => attached.delete(src.tabId));
const VK = { ArrowDown: 40, ArrowUp: 38, Escape: 27, Enter: 13, Tab: 9, Backspace: 8 };
const input = (tabId, method, params) => chrome.debugger.sendCommand({ tabId }, method, params);
async function pressKeys(tabId, keys) {
  await attach(tabId);
  for (const key of keys) {
    const k = { key, code: key, windowsVirtualKeyCode: VK[key], nativeVirtualKeyCode: VK[key] };
    await input(tabId, "Input.dispatchKeyEvent", { type: "rawKeyDown", ...k });
    await input(tabId, "Input.dispatchKeyEvent", { type: "keyUp", ...k });
  }
}
async function typeText(tabId, text) {
  await attach(tabId);
  for (const ch of text) {
    await input(tabId, "Input.dispatchKeyEvent", { type: "keyDown", key: ch, text: ch, unmodifiedText: ch });
    await input(tabId, "Input.dispatchKeyEvent", { type: "keyUp", key: ch });
  }
}
async function clickAt(tabId, x, y) {
  await attach(tabId);
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"])
    await input(tabId, "Input.dispatchMouseEvent", { type, x, y, button: type === "mouseMoved" ? "none" : "left", clickCount: 1 });
}

// Back from a reload for a fix: the tab that was running goes on to the next job
chrome.storage.local.get("resumeTab").then(async ({ resumeTab }) => {
  if (resumeTab === undefined) return;
  await chrome.storage.local.remove("resumeTab");
  await nextJob(resumeTab > 0 ? resumeTab : null);
}).catch(() => {});

chrome.tabs.onRemoved.addListener(id => { markOpened(id, null); setPending(id, null); attached.delete(id); });

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  const tabId = sender.tab && sender.tab.id;
  (async () => {
    switch (msg.type) {
      case "answers": return call("POST", "/answers", { url: msg.url, title: msg.title, fields: msg.fields });
      case "submitted": await markOpened(tabId, null); await setPending(tabId, null); return call("POST", "/submitted", { url: msg.url, title: msg.title, typed: msg.typed });
      case "skip": await call("POST", "/skip", { url: msg.url, reason: msg.reason || "" }); return nextJob(tabId);
      case "stuck": return call("POST", "/stuck", { url: msg.url, title: msg.title, left: msg.left || [], reason: msg.reason || "",
                                                    snapshot: msg.snapshot || null });
      case "next": return nextJob(msg.newTab ? null : tabId);
      case "status": return call("GET", "/status");
      case "keys": await pressKeys(tabId, msg.keys || []); return {};
      case "type": await typeText(tabId, String(msg.text || "")); return {};
      case "click": await clickAt(tabId, Number(msg.x), Number(msg.y)); return {};
      case "real-done": await detach(tabId); return {};
      case "pending": await setPending(tabId, msg.note); return {};
      case "pending?": {   // Within 5 minutes of the click; older notes are dropped
        const note = (await pendingNotes())[tabId];
        if (note && Date.now() - note.at < 5 * 60000) return note;
        if (note) await setPending(tabId, null);
        return null;
      }
      case "pending-clear": await setPending(tabId, null); return {};
      case "auto": return { auto: tabId in (await opened()) };
      case "closed": {   // The posting closed: skipped (if this tab's job is known), then on to the next one
        const url = (await opened())[tabId] || msg.url;
        await call("POST", "/skip", { url, reason: "the posting is closed" }).catch(() => {});
        return nextJob(tabId);
      }
      default: throw new Error("unknown message " + msg.type);
    }
  })().then(data => reply({ ok: true, data }), e => reply({ ok: false, error: String(e.message || e) }));
  return true;   // Replies after the await
});
