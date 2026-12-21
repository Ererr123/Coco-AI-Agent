// Bridge to Coco's local job_apply_server.py. Only this worker holds the key; pages can't reach the server.
const DEFAULTS = { port: 8765, key: "" };
// Hide the key from content scripts running in job sites
chrome.storage.local.setAccessLevel?.({ accessLevel: "TRUSTED_CONTEXTS" }).catch(() => {});

// Tabs opened by "Next job" (they auto-fill): tab id -> the job URL it was opened on, since a closed posting
// redirects and the server knows the original URL. Session storage because Chrome kills idle workers.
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
  } catch {
    throw new Error("Coco's job server isn't running: start it with  python job_apply_server.py  (in src/loop).");
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `server said ${r.status}`);
  return data;
}

async function nextJob(tabId) {
  // Chrome keeps running an unpacked extension's old code until reload, so the server compares versions and
  // answers {reload: true} when newer files (an update, or Claude's fix) are on disk
  const out = await call("GET", "/next?v=" + encodeURIComponent(chrome.runtime.getManifest().version))
    .catch(e => { if (/no such endpoint/.test(e.message)) return call("GET", "/next"); throw e; });   // Older server
  if (out.reload) {   // Resumed in this tab after the reload (see resumeTab below)
    await chrome.storage.local.set({ resumeTab: tabId || -1 });
    chrome.runtime.reload();
    return { wait: "Loading Claude's fix..." };
  }
  if (out.job) {
    const url = out.job.url;
    if (tabId) {
      await markOpened(tabId, url);   // Before navigating: the new page asks immediately
      await chrome.tabs.update(tabId, { url });
    } else {
      const tab = await chrome.tabs.create({ url });
      await markOpened(tab.id, url);
    }
  } else if (tabId) {
    await markOpened(tabId, null);   // Run stopped (limit hit or nothing ready): a normal tab again
  }
  return out;
}

// Per-tab Submit awaiting its confirmation page. Kept here, not in the page, so a page can't forge one
async function pendingNotes() { return (await chrome.storage.session.get("pendingSubmits")).pendingSubmits || {}; }
async function setPending(id, note) {
  const notes = await pendingNotes();
  if (note) notes[id] = note; else delete notes[id];
  await chrome.storage.session.set({ pendingSubmits: notes });
}

// Trusted input via the debugger (per tab) for dropdowns that ignore scripted events (Greenhouse).
// Chrome shows its "started debugging this browser" bar while attached.
const attached = new Set();
async function attach(tabId) {
  if (attached.has(tabId)) return;
  await chrome.debugger.attach({ tabId }, "1.3");
  attached.add(tabId);
  // Keep the page focused while Chrome is in the background, so focus/blur-driven dropdowns behave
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

// After a reload for a fix, the tab that was running moves on to the next job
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
      case "pending?": {   // Notes expire 5 minutes after the click
        const note = (await pendingNotes())[tabId];
        if (note && Date.now() - note.at < 5 * 60000) return note;
        if (note) await setPending(tabId, null);
        return null;
      }
      case "pending-clear": await setPending(tabId, null); return {};
      case "auto": return { auto: tabId in (await opened()) };
      case "closed": {   // Skip the closed posting (by its original URL if known), then move on
        const url = (await opened())[tabId] || msg.url;
        await call("POST", "/skip", { url, reason: "the posting is closed" }).catch(() => {});
        return nextJob(tabId);
      }
      default: throw new Error("unknown message " + msg.type);
    }
  })().then(data => reply({ ok: true, data }), e => reply({ ok: false, error: String(e.message || e) }));
  return true;   // Keeps the channel open for the async reply
});
