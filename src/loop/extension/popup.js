const $ = id => document.getElementById(id);
chrome.runtime.sendMessage({ type: "status" }).then(r => {
  $("status").textContent = r.ok ? `${r.data.ready} ready to fill · ${r.data.today}/${r.data.cap} applied today` : r.error;
});
$("next").onclick = async () => {
  const r = await chrome.runtime.sendMessage({ type: "next", newTab: true });
  $("out").textContent = !r.ok ? r.error : r.data.wait || `Opening ${r.data.job.company}: ${r.data.job.title}`;
  if (r.ok && r.data.job) setTimeout(() => window.close(), 800);
};
