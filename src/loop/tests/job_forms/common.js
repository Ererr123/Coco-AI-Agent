// Shared by the test forms: counts submit attempts, and confirms like the real sites do (page text changes)
window.__submits = 0;
document.addEventListener("submit", e => {
  e.preventDefault();
  window.__submits++;
  if (window.__invalid) return;   // A form with an error: no confirmation
  setTimeout(() => { document.querySelector("main").innerHTML = "<h1>Thank you for applying!</h1>"; }, 300);
}, true);
// A react-select style combobox: options appear as you type, picking one sets the value
document.querySelectorAll("[data-combo]").forEach(input => {
  const list = document.createElement("div");
  input.after(list);
  input.addEventListener("input", () => {
    list.innerHTML = "";
    const q = input.value.toLowerCase();
    for (const o of input.dataset.combo.split("|").filter(o => o.toLowerCase().includes(q))) {
      const d = document.createElement("div");
      d.setAttribute("role", "option");
      d.textContent = o;
      d.style.cssText = "padding:2px;border:1px solid #ccc";
      d.onclick = () => { input.value = o; input.dataset.picked = o; list.innerHTML = ""; };
      list.appendChild(d);
    }
  });
});
