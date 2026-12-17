"""
Is the fit check right? (docs/phase-11-job-applications.md, step 3). Coco's ratings and Claude's, on the same
30 jobs, against what the user would actually apply to.

Both get exactly the same prompt, resume, description and schema (job_fit.SYSTEM / SCHEMA, the message
job_fit.rate builds), and both are scored by the same code (job_fit.score, job_fit.decide), so the only
difference is the model reading the posting. "Apply" means status "ready".

    python evals/fit_bench.py pick              choose the 30 (fixed seed), write the labeling sheet
    python evals/fit_bench.py sheet             rewrite the sheet (after editing summaries.json)
    python evals/fit_bench.py labels "1 y, 2 n, 3 apply, 4 no ..."     the user's answers
    python evals/fit_bench.py claude            Claude's ratings (Claude Code CLI, counts against the plan)
    python evals/fit_bench.py coco              Coco's ratings (llama-server; also updates jobs.csv)
    python evals/fit_bench.py report            agreement, with the user once labels exist

Everything it writes is under job_data/fit_bench/ (git-ignored: it holds the user's job search).
"""
import argparse
import csv
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from _paths import LOOP  # noqa: F401  (puts src/loop on sys.path)
import job_finder as jf
import job_fit

BENCH = jf.DATA / "fit_bench"
SEED = 1212
## How many of each to pick. Low fit includes every job the dev-title rule moved (marked "dev_title"): the case
## most worth checking. Skipped: only the hard lines (years, clearance), not duplicates or closed jobs
WANT = {"ready": 11, "low fit": 13, "skipped": 6}
CLAUDE_MODEL = "claude-opus-5-5"
YES = {"y", "yes", "apply", "a", "1"}
NO = {"n", "no", "skip", "x", "0"}


## ---------- picking ----------

def is_dev_title_case(row: dict) -> bool:
    """A job the dev-title rule changes: rated low fit as "some"/"little" coding, but its title is a coding job."""
    return (row["status"] == "low fit" and bool(re.search(r", (some|little) coding", row.get("note", "")))
            and job_fit.coding_share({}, row["title"]) == "most")


def hard_line_skip(row: dict) -> bool:
    return row["status"] == "skipped" and row.get("note", "").startswith("needs ")


def pick(rows: list[dict], has_description, want: dict = WANT, seed: int = SEED) -> list[dict]:
    """Stratified, reproducible: the same queue and seed give the same 30. Each pick is
    {"n", "id", "stratum", "dev_title"}; n is the line number on the sheet."""
    rng = random.Random(seed)
    usable = sorted((r for r in rows if has_description(r)), key=lambda r: r["id"])
    picked = []

    def take(pool: list[dict], k: int, stratum: str):
        ## Both resumes in each stratum: alternate between them while both have jobs left
        by_resume = {k_: [r for r in pool if r["resume"] == k_] for k_ in ("ai", "swe")}
        for lst in by_resume.values():
            rng.shuffle(lst)
        out, turn = [], 0
        while len(out) < k and any(by_resume.values()):
            key = ("ai", "swe")[turn % 2]
            if by_resume[key]:
                out.append(by_resume[key].pop())
            turn += 1
        picked.extend((r, stratum) for r in out)

    dev = [r for r in usable if is_dev_title_case(r)][:want["low fit"]]
    picked.extend((r, "low fit") for r in dev)
    taken = {r["id"] for r in dev}
    take([r for r in usable if r["status"] == "low fit" and r["id"] not in taken], want["low fit"] - len(dev), "low fit")
    take([r for r in usable if r["status"] == "ready"], want["ready"], "ready")
    take([r for r in usable if hard_line_skip(r)], want["skipped"], "skipped")
    rng.shuffle(picked)   ## Mixed on the sheet, so the order doesn't hint at the answer
    return [{"n": i + 1, "id": r["id"], "stratum": s, "dev_title": is_dev_title_case(r)}
            for i, (r, s) in enumerate(picked)]


## ---------- the sheet and the user's labels ----------

def sheet(picks: list[dict], rows_by_id: dict, summaries: dict) -> str:
    lines = ["# Would you apply? (fit check benchmark)", "",
             "For each job: would you apply to it? Answer with the numbers, e.g. `1 y, 2 n, 3 y ...`",
             "(y = would apply, n = wouldn't). Summaries are plain descriptions of the role, no scores.", ""]
    for p in picks:
        r = rows_by_id[p["id"]]
        loc = r["locations"].split(";")[0] + (" +more" if ";" in r["locations"] else "")
        lines.append(f"{p['n']}. **{r['company']}**, {r['title']} ({loc}; {r['ats']}): "
                     f"{summaries.get(p['id'], '(summary pending)')}  apply / no: ___")
    return "\n".join(lines) + "\n"


def parse_labels(text: str, count: int = 30) -> dict[int, bool]:
    """'1 y, 2 n, 3: apply, 4 no' or one per line. Unknown words and out-of-range numbers are errors, so a
    typo isn't silently read as "no"."""
    labels, problems = {}, []
    for n, word in re.findall(r"(\d+)\s*[:.)=-]?\s*([A-Za-z]+|[01])\b", text):
        num, w = int(n), word.lower()
        if not 1 <= num <= count:
            problems.append(f"{num} is not 1-{count}")
        elif w in YES:
            labels[num] = True
        elif w in NO:
            labels[num] = False
        else:
            problems.append(f"{num}: '{word}' isn't yes or no")
    if problems:
        raise ValueError("; ".join(problems))
    return labels


## ---------- ratings ----------

def prompt_for(row: dict, profile: dict) -> tuple[str, str]:
    """(system, user message): exactly what job_fit.rate sends, captured from it with a stand-in client."""
    sent = {}

    def create(**kw):
        sent.update(kw)
        empty = {"duties": [], "required": [], "coding": "little", "years_required": 0, "clearance": "none"}

        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": json.dumps(empty)})()})()]
        return R()
    client = type("Client", (), {"chat": type("Chat", (), {"completions": type("Comp", (), {"create": staticmethod(create)})()})()})()
    job_fit.rate(row, description(row), job_fit.resume_text(row["resume"], profile), client, "capture")
    msgs = sent["messages"]
    return msgs[0]["content"], msgs[1]["content"]


def description(row: dict) -> str:
    path = job_fit.DESCRIPTIONS / f"{row['id']}.txt"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def ask_claude(system: str, user: str) -> tuple[dict, float]:
    from code_evals import CLAUDE_EXE
    if not CLAUDE_EXE:
        raise RuntimeError("Claude Code's CLI wasn't found")
    cmd = [str(CLAUDE_EXE), "-p", "--model", CLAUDE_MODEL, "--output-format", "json", "--tools", "",
           "--system-prompt", system, "--json-schema", json.dumps(job_fit.SCHEMA), "--setting-sources", "project",
           "--strict-mcp-config", "--no-session-persistence", "--max-budget-usd", "0.5"]
    with tempfile.TemporaryDirectory() as empty:   ## Nothing in reach: no files, no project instructions
        run = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             cwd=empty, timeout=300)
    out = json.loads(run.stdout)
    rating = out.get("structured_output")
    if not isinstance(rating, dict):
        raise RuntimeError(f"no structured output: {str(out.get('result'))[:200]}")
    return rating, float(out.get("total_cost_usd") or 0)


def scored(rating: dict, row: dict, profile: dict) -> dict:
    rating = dict(rating, described=bool(description(row)))
    rating = job_fit.score(rating, row["title"])
    status, note = job_fit.decide(rating, profile)
    return {"rating": rating, "fit": rating["fit"], "status": status, "note": note}


## ---------- report ----------

def agreement(pred: dict[int, bool], truth: dict[int, bool]) -> dict:
    both = sorted(set(pred) & set(truth))
    c = Counter((truth[n], pred[n]) for n in both)
    tp, tn, fp, fn = c[(True, True)], c[(False, False)], c[(False, True)], c[(True, False)]
    return {"n": len(both), "agree": tp + tn, "tp": tp, "tn": tn, "fp": fp, "fn": fn,
            "rate": round((tp + tn) / len(both), 3) if both else None,
            "disagree": [n for n in both if pred[n] != truth[n]]}


def confusion(a: dict, who: str) -> str:
    return (f"{who}: agrees on {a['agree']}/{a['n']} ({a['rate']:.0%})\n"
            f"                      user: apply   user: no\n"
            f"    {who:>8} says apply     {a['tp']:>4}        {a['fp']:>4}\n"
            f"    {who:>8} says no        {a['fn']:>4}        {a['tn']:>4}")


## ---------- commands ----------

def load(name: str, default=None):
    path = BENCH / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(name: str, data) -> None:
    BENCH.mkdir(parents=True, exist_ok=True)
    (BENCH / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def rows_by_id() -> dict:
    return {r["id"]: r for r in jf.read_queue(jf.DATA / "jobs.csv")}


def cmd_pick(args) -> int:
    if load("picked.json") and not args.force:
        print("Already picked (picked.json). --force to pick again (labels would no longer match).")
        return 1
    rows = jf.read_queue(jf.DATA / "jobs.csv")
    picks = pick(rows, lambda r: bool(description(r)))
    save("picked.json", picks)
    by = rows_by_id()
    print(f"Picked {len(picks)}: {dict(Counter(p['stratum'] for p in picks))}, "
          f"resumes {dict(Counter(by[p['id']]['resume'] for p in picks))}, dev-title cases {sum(p['dev_title'] for p in picks)}")
    return cmd_sheet(args)


def cmd_sheet(args) -> int:
    picks, by = load("picked.json"), rows_by_id()
    (BENCH / "label_me.md").write_text(sheet(picks, by, load("summaries.json", {})), encoding="utf-8")
    print(f"Wrote {BENCH / 'label_me.md'}")
    return 0


def cmd_labels(args) -> int:
    picks = load("picked.json")
    labels = parse_labels(args.text, len(picks))
    merged = {**{int(k): v for k, v in load("labels.json", {}).items()}, **labels}
    save("labels.json", {str(k): v for k, v in sorted(merged.items())})
    missing = [p["n"] for p in picks if p["n"] not in merged]
    print(f"{len(merged)}/{len(picks)} labelled" + (f"; still missing: {missing}" if missing else "."))
    return 0


def cmd_rate(args, who: str) -> int:
    picks, by, profile = load("picked.json"), rows_by_id(), jf.load_profile()
    results = load(f"{who}.json", {})
    total = sum(r.get("cost", 0) for r in results.values())
    if who == "coco":
        import agent
        queue_path = jf.DATA / "jobs.csv"
        queue = jf.read_queue(queue_path)
        qby = {r["id"]: r for r in queue}
    for p in picks:
        if p["id"] in results and not args.again:
            continue
        row = by[p["id"]]
        try:
            if who == "claude":
                system, user = prompt_for(row, profile)
                rating, cost = ask_claude(system, user)
                res = scored(rating, row, profile)
                res["cost"] = cost
                total += cost
            else:
                rating = job_fit.rate(row, description(row), job_fit.resume_text(row["resume"], profile),
                                      agent.client, agent.MODEL)
                job_fit.RATINGS.mkdir(parents=True, exist_ok=True)
                (job_fit.RATINGS / f"{row['id']}.json").write_text(json.dumps(rating, indent=1), encoding="utf-8")
                res = scored({k: v for k, v in rating.items() if k not in ("fit", "coding_used")}, row, profile)
                q = qby[row["id"]]
                q["fit"], q["status"], q["note"] = str(res["fit"]), res["status"], res["note"]
                jf.write_queue(queue_path, queue)
        except Exception as e:
            print(f"  {p['n']:>2}. {row['company'][:24]}: failed ({type(e).__name__}: {str(e)[:120]})")
            continue
        results[p["id"]] = res
        save(f"{who}.json", results)
        print(f"  {p['n']:>2}. {res['status']:8} {res['fit']:>2}  {row['company'][:24]} | {row['title'][:55]}")
    if who == "claude":
        print(f"Claude usage: ${total:.2f} (API-priced; on a subscription it counts against the plan)")
    return 0


def cmd_report(args) -> int:
    picks, by = load("picked.json"), rows_by_id()
    coco, claude = load("coco.json", {}), load("claude.json", {})
    ## Scored again from the raw ratings with today's rules, so a scoring change shows here without asking anyone again
    profile = jf.load_profile()
    for res in (coco, claude):
        for job_id, r in res.items():
            if job_id in by and "rating" in r:
                r.update(scored(r["rating"], by[job_id], profile))
    labels = {int(k): v for k, v in load("labels.json", {}).items()}
    say = {who: {p["n"]: res[p["id"]]["status"] == "ready" for p in picks if p["id"] in res}
           for who, res in (("coco", coco), ("claude", claude))}
    lines = [f"Fit check benchmark: {len(picks)} jobs; Coco rated {len(coco)}, Claude {len(claude)}, "
             f"user labelled {len(labels)}.", ""]
    if say["coco"] and say["claude"]:
        a = agreement(say["coco"], say["claude"])
        lines += [f"Coco vs Claude: same answer on {a['agree']}/{a['n']} ({a['rate']:.0%})"
                  + (f"; differ on {a['disagree']}" if a["disagree"] else ""), ""]
        fits = [(coco[p["id"]]["fit"], claude[p["id"]]["fit"]) for p in picks if p["id"] in coco and p["id"] in claude]
        lines.append(f"Fit scores: mean Coco {sum(c for c, _ in fits) / len(fits):.1f}, Claude "
                     f"{sum(c for _, c in fits) / len(fits):.1f}; within 1 point on {sum(abs(c - d) <= 1 for c, d in fits)}/{len(fits)}")
        lines.append("")
    if labels:
        for who in ("coco", "claude"):
            if say[who]:
                a = agreement(say[who], labels)
                lines += [confusion(a, who.capitalize()), ""]
                for n in a["disagree"]:
                    p = next(p for p in picks if p["n"] == n)
                    res = (coco if who == "coco" else claude)[p["id"]]
                    r = by[p["id"]]
                    lines.append(f"  {n}. user {'apply' if labels[n] else 'no'}, {who} {res['status']} "
                                 f"{res['fit']}: {r['company']} | {r['title']}")
                    lines.append(f"      {res['note'][:240]}")
                lines.append("")
    text = "\n".join(lines)
    print(text)
    (BENCH / "report.md").write_text(text, encoding="utf-8")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("pick").add_argument("--force", action="store_true")
    sub.add_parser("sheet")
    sub.add_parser("labels").add_argument("text")
    for who in ("claude", "coco"):
        sub.add_parser(who).add_argument("--again", action="store_true", help="rate ones already rated again")
    sub.add_parser("report")
    args = p.parse_args()
    if args.command in ("claude", "coco"):
        return cmd_rate(args, args.command)
    return {"pick": cmd_pick, "sheet": cmd_sheet, "labels": cmd_labels, "report": cmd_report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
