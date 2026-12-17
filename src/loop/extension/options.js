const $ = id => document.getElementById(id);
chrome.storage.local.get(["key", "port"]).then(s => { $("key").value = s.key || ""; $("port").value = s.port || 8765; });
$("save").onclick = async () => {
  await chrome.storage.local.set({ key: $("key").value.trim(), port: Number($("port").value) || 8765 });
  const r = await chrome.runtime.sendMessage({ type: "status" });
  $("out").textContent = r.ok ? `Connected: ${r.data.ready} jobs ready, ${r.data.today}/${r.data.cap} applied today.` : r.error;
};
