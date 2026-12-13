// Talks to Coco's job_apply_server.py on this PC. Pages can't reach it: only this worker holds the key.
const DEFAULTS = { port: 8765, key: "" };
// Tabs opened with "Next job" fill by themselves. In session storage: Chrome stops this worker when idle,
// and anything kept in a variable would be forgotten
async function opened() { return (await chrome.storage.session.get("opened")).opened || []; }
async function markOpened(id, on) {
  const ids = new Set(await opened());
  on ? ids.add(id) : ids.delete(id);
  await chrome.storage.session.set({ opened: [...ids] });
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
  const out = await call("GET", "/next");
  if (out.job) {
    const tab = tabId ? await chrome.tabs.update(tabId, { url: out.job.url }) : await chrome.tabs.create({ url: out.job.url });
    await markOpened(tab.id, true);
  }
  return out;
}

chrome.tabs.onRemoved.addListener(id => markOpened(id, false));

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  const tabId = sender.tab && sender.tab.id;
  (async () => {
    switch (msg.type) {
      case "answers": return call("POST", "/answers", { url: msg.url, title: msg.title, fields: msg.fields });
      case "submitted": await markOpened(tabId, false); return call("POST", "/submitted", { url: msg.url, title: msg.title, typed: msg.typed });
      case "skip": await call("POST", "/skip", { url: msg.url, reason: msg.reason || "" }); return nextJob(tabId);
      case "next": return nextJob(msg.newTab ? null : tabId);
      case "status": return call("GET", "/status");
      case "auto": return { auto: (await opened()).includes(tabId) };
      default: throw new Error("unknown message " + msg.type);
    }
  })().then(data => reply({ ok: true, data }), e => reply({ ok: false, error: String(e.message || e) }));
  return true;   // Replies after the await
});
