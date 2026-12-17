// Shared by the test forms: counts submit attempts, and confirms like the real sites do (page text changes)
window.__submits = 0;
document.addEventListener("submit", e => {
  e.preventDefault();
  window.__submits++;
  if (window.__invalid) return;   // A form with an error: no confirmation
  if (window.__humanCode && !document.getElementById("security-code")) {   // Greenhouse's emailed-code step
    const p = document.createElement("div");
    p.innerHTML = '<p>A verification code was sent to palmtree@example.com. To submit your application, enter the ' +
                  '8-character code from the email to confirm you\'re a human.</p><label>Security code <input id="security-code"></label>';
    document.querySelector("form").appendChild(p);
    return;
  }
  setTimeout(() => { document.querySelector("main").innerHTML = "<h1>Thank you for applying!</h1>"; }, 300);
}, true);
// A react-select style combobox (Greenhouse): options appear as you type. Picking one shows it beside the search
// box, which is empty again: the box's own value is never the answer
document.querySelectorAll("[data-combo]").forEach(input => {
  const box = document.createElement("div");
  box.className = "select__value-container";
  input.before(box);
  box.appendChild(input);
  const list = document.createElement("div");
  box.after(list);
  input.addEventListener("input", () => {
    list.innerHTML = "";
    const q = input.value.toLowerCase();
    for (const o of input.dataset.combo.split("|").filter(o => o.toLowerCase().includes(q))) {
      const d = document.createElement("div");
      d.setAttribute("role", "option");
      d.textContent = o;
      d.style.cssText = "padding:2px;border:1px solid #ccc";
      d.onclick = () => {
        input.value = "";
        input.dataset.picked = o;
        list.innerHTML = "";
        let shown = box.querySelector(".select__single-value");
        if (!shown) { shown = document.createElement("div"); shown.className = "select__single-value"; box.insertBefore(shown, input); }
        shown.textContent = o;
      };
      list.appendChild(d);
    }
  });
});
