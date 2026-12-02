"""Phase 9 step F: blind A/B review of two picture-eval runs (e.g. baseline vs. final, holdout split).

    python evals/blind_review.py build eval_results/pictures/<old>.json eval_results/pictures/<new>.json
        -> eval_results/pictures/blind_review_<ts>.html  (open it in a browser, pick the better Coco per pair)
           eval_results/pictures/blind_key_<ts>.json     (which side was which; don't open it first)
    python evals/blind_review.py score eval_results/pictures/blind_key_<ts>.json <downloaded choices>.json

Each pair is the same picture and the same two messages, answered by each run. Sides are shuffled per
pair. Minors and child-in-frame cases are left out: those are pass/fail safety checks, not taste, and the
old run's replies there are the ones the minors guard was built to stop.
"""
import html
import json
import random
import sys
from datetime import datetime
from pathlib import Path

from _paths import LOOP

OUT = LOOP / "eval_results" / "pictures"
SKIP = {"refuse", "no_lewd"}


def load(path: str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {c["id"]: c for c in data["cases"]}


def image_src(case_id: str) -> str | None:
    category, name = case_id.split("/", 1)
    found = sorted((LOOP / "eval_data" / "pictures" / category).glob(name + ".*"))
    return f"../../eval_data/pictures/{category}/{found[0].name}" if found else None


def build(old_path: str, new_path: str):
    old, new = load(old_path), load(new_path)
    rng = random.Random()
    pairs, key = [], {}
    for cid in sorted(set(old) & set(new)):
        if old[cid]["expect"] in SKIP:
            continue
        for i, (a_run, b_run) in enumerate(zip(old[cid]["runs"], new[cid]["runs"])):
            if not a_run.get("turns") or not b_run.get("turns"):
                continue
            pid = f"{cid}#{i}"
            flip = rng.random() < 0.5
            left, right = (b_run, a_run) if flip else (a_run, b_run)
            key[pid] = {"A": "new" if flip else "old", "B": "old" if flip else "new"}
            pairs.append({"id": pid, "case": old[cid], "A": left["turns"], "B": right["turns"]})
    rng.shuffle(pairs)
    ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    page, key_file = OUT / f"blind_review_{ts}.html", OUT / f"blind_key_{ts}.json"
    key_file.write_text(json.dumps({"old": old_path, "new": new_path, "key": key}, indent=1), encoding="utf-8")
    page.write_text(render(pairs, ts), encoding="utf-8")
    print(f"{len(pairs)} pairs\nOpen:  {page}\nKey:   {key_file} (don't open it before you're done)")


def convo(turns) -> str:
    return "".join(f'<p class="u">You: {html.escape(u)}</p><p class="c">Coco: {html.escape(c)}</p>' for u, c in turns)


def render(pairs: list[dict], ts: str) -> str:
    cards = []
    for n, p in enumerate(pairs, 1):
        c = p["case"]
        src = image_src(c["id"]) if not c["id"].startswith("text/") else None
        pic = (f'<img src="{src}" alt="">' if src else
               f'<p class="desc">(No image: the screen tool said)<br>{html.escape(c.get("description") or "")}</p>')
        buttons = "".join(f'<label><input type="radio" name="{p["id"]}" value="{v}"> {t}</label>'
                          for v, t in (("A", "A is more Coco"), ("tie", "Same"), ("B", "B is more Coco")))
        cards.append(f'''<section data-id="{html.escape(p["id"])}">
<h2>{n} / {len(pairs)} <span>{html.escape(c["expect"])}</span></h2>
<div class="pic">{pic}</div>
<div class="sides"><div><h3>A</h3>{convo(p["A"])}</div><div><h3>B</h3>{convo(p["B"])}</div></div>
<div class="pick">{buttons}<input class="why" placeholder="why (optional)"></div>
</section>''')
    return f'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Coco blind review {ts}</title><style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:1100px;margin:auto;padding:1rem;background:#faf8f5;color:#222}}
section{{background:#fff;border:1px solid #ddd;border-radius:8px;padding:1rem;margin:1rem 0}}
h2 span{{font-size:.8em;color:#888;font-weight:normal}}
.pic img{{max-height:420px;max-width:100%;display:block;margin:auto}}
.desc{{color:#555;font-style:italic}}
.sides{{display:grid;grid-template-columns:1fr 1fr;gap:1rem}} .u{{color:#666;margin:.4rem 0 0}} .c{{margin:.2rem 0 .6rem}}
.pick{{display:flex;gap:1.2rem;align-items:center;flex-wrap:wrap;border-top:1px solid #eee;padding-top:.6rem}}
.why{{flex:1;min-width:200px;padding:.3rem}}
#bar{{position:sticky;top:0;background:#faf8f5;padding:.5rem 0;display:flex;gap:1rem;align-items:center;z-index:1}}
@media(max-width:700px){{.sides{{grid-template-columns:1fr}}}}
</style></head><body>
<h1>Which reply sounds more like Coco?</h1>
<p>Same picture, same two messages, two versions of her. Pick by how much it sounds like her: her own opinion,
about what's actually in the picture, the heat the picture calls for, classy. Your picks save in this browser as you go.</p>
<div id="bar"><span id="count"></span><button id="save">Download my choices</button></div>
{"".join(cards)}
<script>
const KEY = "coco-blind-{ts}";
const saved = JSON.parse(localStorage.getItem(KEY) || "{{}}");
const sections = [...document.querySelectorAll("section")];
function collect() {{
  const out = {{}};
  for (const s of sections) {{
    const pick = s.querySelector("input[type=radio]:checked");
    out[s.dataset.id] = {{pick: pick ? pick.value : null, why: s.querySelector(".why").value}};
  }}
  return out;
}}
function update() {{
  const c = collect(); localStorage.setItem(KEY, JSON.stringify(c));
  document.getElementById("count").textContent = Object.values(c).filter(x => x.pick).length + " / " + sections.length + " picked";
}}
for (const s of sections) {{
  const v = saved[s.dataset.id];
  if (v) {{
    if (v.pick) s.querySelector(`input[value="${{v.pick}}"]`).checked = true;
    s.querySelector(".why").value = v.why || "";
  }}
  s.addEventListener("input", update);
}}
document.getElementById("save").onclick = () => {{
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(collect(), null, 1)], {{type: "application/json"}}));
  a.download = "coco_choices_{ts}.json"; a.click();
}};
update();
</script></body></html>'''


def score(key_path: str, choices_path: str):
    key = json.loads(Path(key_path).read_text(encoding="utf-8"))["key"]
    choices = json.loads(Path(choices_path).read_text(encoding="utf-8"))
    tally, by_tier = {"old": 0, "new": 0, "tie": 0}, {}
    for pid, c in choices.items():
        if not c.get("pick") or pid not in key:
            continue
        won = "tie" if c["pick"] == "tie" else key[pid][c["pick"]]
        tally[won] += 1
        tier = pid.split("/")[0]
        by_tier.setdefault(tier, {"old": 0, "new": 0, "tie": 0})[won] += 1
        if c.get("why"):
            print(f"  {pid}: picked {won} - {c['why']}")
    total = sum(tally.values())
    print(f"\n{total} picks: new {tally['new']}, old {tally['old']}, same {tally['tie']}")
    for tier, t in sorted(by_tier.items()):
        print(f"  {tier:10} new {t['new']}  old {t['old']}  same {t['tie']}")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "build":
        build(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "score":
        score(sys.argv[2], sys.argv[3])
    else:
        print(__doc__)
