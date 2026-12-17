"""
The fit check (docs/phase-11-job-applications.md, step 3): reads each queued job's full description and has
the local model rate it against the resume job_finder picked for it.

Descriptions come from each application system's public job data (Greenhouse, Lever, Ashby, Workday,
SmartRecruiters), or the page itself in a headless browser for the rest. Nothing is logged into; nothing is
sent. Saved to job_data/descriptions/<id>.txt (the form filler reads the pay range from there later).

The model only reads and rates (a plain prompt, no persona, JSON out). Code makes the calls that matter:
  - 3+ years of experience required, an active clearance required, or a posting only for a group the resume shows
    you're not in (one school's students, enrolled undergraduates taking a gap year): "skipped"
  - fit at least min_fit (profile.md): "ready", else "low fit"

    python job_fit.py               rate every queued job that hasn't been rated (llama-server must be running)
    python job_fit.py --limit 10    only the first 10
    python job_fit.py --rescore     rate them all again

It uses the same llama-server as Coco (one slot), so run it when you aren't talking to her: her next reply
re-reads her conversation once.
"""
import argparse
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import job_finder as jf

DESCRIPTIONS = jf.DATA / "descriptions"
RATINGS = jf.DATA / "ratings"      ## The model's raw rating per job: rescored without the model (--recompute)
MAX_DESCRIPTION_CHARS = 9000   ## ~2.3k tokens: requirements are rarely past this; keeps each rating quick
MIN_DESCRIPTION_CHARS = 400    ## Less than this is a cookie banner or an error page, not a job description
TEMPERATURE = 0.2
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
PAUSE_SECONDS = 1.5            ## Between page loads: a person reading postings, not a crawler

## ---------- descriptions ----------

def html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|h\d|tr|ul|ol)>", "\n\n", s)
    s = re.sub(r"(?i)<li\b[^>]*>", "\n- ", s)
    s = re.sub(r"(?i)</t[dh]>|<(span|a|b|strong|em|i)\b[^>]*>", " ", s)  ## Words in cells or spans don't run together
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def get_json(url: str, headers: dict | None = None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def api_url(url: str, ats: str) -> str | None:
    """The public JSON for a job link, for the systems that publish one."""
    u = urlparse(url)
    parts = [p for p in u.path.split("/") if p]
    if ats == "greenhouse":
        m = re.search(r"/([\w-]+)/jobs/(\d+)", u.path)
        if m:
            return f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs/{m.group(2)}?pay_transparency=true"
    if ats == "lever" and len(parts) >= 2:
        return f"https://api.lever.co/v0/postings/{parts[0]}/{parts[1]}"
    if ats == "ashby" and len(parts) >= 2:
        return f"https://api.ashbyhq.com/posting-api/job-board/{parts[0]}?includeCompensation=true#{parts[1]}"
    if ats == "smartrecruiters" and len(parts) >= 2:
        return f"https://api.smartrecruiters.com/v1/companies/{parts[0]}/postings/{parts[1]}"
    if ats == "workday" and "job" in parts:
        if parts[0].lower() in ("en-us", "en"):
            parts = parts[1:]
        i = parts.index("job")
        if u.netloc.endswith("myworkdaysite.com"):   ## /recruiting/<tenant>/<site>/job/...
            tenant, site = parts[i - 2], parts[i - 1]
        else:                                        ## <tenant>.wdN.myworkdayjobs.com/<site>/job/...
            tenant, site = u.netloc.split(".")[0], parts[i - 1]
        return f"https://{u.netloc}/wday/cxs/{tenant}/{site}/{'/'.join(parts[i:])}"
    return None


def text_from_api(data, ats: str, fragment: str = "") -> str:
    if ats == "greenhouse":
        pay = "; ".join(f"{r.get('title', 'Pay')}: ${r.get('min_cents', 0) / 100:,.0f} - ${r.get('max_cents', 0) / 100:,.0f}"
                        for r in data.get("pay_input_ranges") or [])
        return html_to_text(html.unescape(data.get("content", ""))) + (f"\n\nPay range: {pay}" if pay else "")
    if ats == "lever":
        lists = "\n\n".join(f"{l.get('text', '')}\n{html_to_text(l.get('content', ''))}" for l in data.get("lists") or [])
        sal = data.get("salaryRange") or {}
        pay = f"\n\nPay range: ${sal['min']:,} - ${sal['max']:,}" if sal.get("min") and sal.get("max") else ""
        return "\n\n".join(filter(None, [data.get("openingPlain"), data.get("descriptionPlain"), lists,
                                         data.get("additionalPlain")])) + pay
    if ats == "ashby":
        job = next((j for j in data.get("jobs") or [] if j.get("id") == fragment), None)
        if not job:
            return ""
        pay = (job.get("compensation") or {}).get("compensationTierSummary") or ""
        return job.get("descriptionPlain", "") + (f"\n\nPay range: {pay}" if pay else "")
    if ats == "smartrecruiters":
        sections = (data.get("jobAd") or {}).get("sections") or {}
        return "\n\n".join(f"{s.get('title', '')}\n{html_to_text(s.get('text', ''))}" for s in sections.values())
    if ats == "workday":
        return html_to_text((data.get("jobPostingInfo") or {}).get("jobDescription", ""))
    return ""


GH_JID = re.compile(r"[?&]gh_jid=(\d+)")   ## A company careers page with a Greenhouse job embedded in it


def page_url(url: str) -> str:
    """Where the posting's text is. A careers page with ?gh_jid= shows its menus to a plain fetch; Greenhouse's embed page has the job."""
    m = GH_JID.search(url)
    return f"https://boards.greenhouse.io/embed/job_app?token={m[1]}" if m else url


def prose_chars(text: str) -> int:
    """Characters in lines of 8+ words. Menus, buttons and footers are short lines, so a page of only those counts as almost nothing."""
    return sum(len(line) for line in text.splitlines() if len(line.split()) >= 8)


def text_from_page(url: str, browser) -> str:
    page = browser.new_page(user_agent=UA)
    try:
        page.goto(re.sub(r"/apply/?$", "", url), wait_until="networkidle", timeout=45000)
        return page.inner_text("body")
    finally:
        page.close()


def description(row: dict, browser_box: list) -> str:
    """The job's description text, from the cache or fetched. "" if it couldn't be read."""
    path = DESCRIPTIONS / f"{row['id']}.txt"
    if path.exists():
        return path.read_text(encoding="utf-8")
    text = ""
    try:
        api = api_url(row["url"], row["ats"])
        if api:
            base, _, fragment = api.partition("#")
            text = text_from_api(get_json(base), row["ats"], fragment)
        if len(text) < MIN_DESCRIPTION_CHARS:
            if not browser_box:
                from playwright.sync_api import sync_playwright
                pw = sync_playwright().start()
                browser_box += [pw, pw.chromium.launch()]
            text = text_from_page(page_url(row["url"]), browser_box[1])
    except Exception as e:  ## One bad page shouldn't stop the batch; the job is rated on what's known
        print(f"    couldn't read {row['url'][:80]}: {type(e).__name__}: {str(e)[:120]}")
    time.sleep(PAUSE_SECONDS)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    if prose_chars(text) >= MIN_DESCRIPTION_CHARS:
        DESCRIPTIONS.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return text
    return ""


## ---------- rating ----------

SYSTEM = """You screen job postings for one candidate, a new graduate. Read the posting and compare it with the candidate's resume. Use only what the posting and the resume say; don't give credit for things the resume doesn't show, and don't excuse a missing requirement because the candidate could learn it.

Fill in, in this order:
- duties: what the person will actually do day to day, from the posting's responsibilities (up to 4, a few words each).
- required: the posting's REQUIRED qualifications (skills, tools, experience, domain knowledge), up to 8, a few words each. Leave out "preferred"/"nice to have" items, degrees, work authorization, soft skills (communication, teamwork) and everyday office tools (MS Office, Google Suite, email). For each: "yes" if the resume clearly shows it, "partly" if it shows something close, "no" if it doesn't.
- coding: judging by the duties, how much of the job is writing software or building ML/AI models: "most", "some" or "little". Reporting, dashboards, spreadsheets, GIS/CAD work, support, testing by hand and admin are not writing software.
- years_required: the minimum years of professional experience the posting REQUIRES (not preferred). 0 if it's for new grads or doesn't say. Internships and degrees don't count.
- clearance: "active clearance required" only if the candidate must already hold one; "must be able to obtain" if they would need to get one; otherwise "none".
- only_for: if only a particular group may apply, who, in a few words: students of named schools ("UIUC students"), currently enrolled undergraduates, a gap-year or co-op program, people finishing school in a given term. Otherwise "". Work authorization, citizenship, clearances, degrees and years of experience don't count here.
- candidate_eligible: "no" if the resume shows the candidate is outside that group; "yes" if they're in it or only_for is ""; "unclear" if the resume doesn't say."""

## How well the work suits this candidate (both resumes are software / AI): sets the ceiling of the fit score
## "some" is 7: such a job reaches min_fit only when nearly every requirement is met. Chosen against the user's
## 30 labelled jobs (evals/fit_bench.py): 6 turned down coding-heavy roles they wanted, 8 let one more they didn't want through
CODING = {"most": 10, "some": 7, "little": 3}

SCHEMA = {"type": "object", "properties": {
    "duties": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
    "required": {"type": "array", "maxItems": 8, "items": {"type": "object", "properties": {
        "item": {"type": "string"}, "met": {"type": "string", "enum": ["yes", "partly", "no"]}},
        "required": ["item", "met"]}},
    "coding": {"type": "string", "enum": list(CODING)},
    "years_required": {"type": "integer", "minimum": 0, "maximum": 20},
    "clearance": {"type": "string", "enum": ["none", "must be able to obtain", "active clearance required"]},
    "only_for": {"type": "string", "maxLength": 120},
    "candidate_eligible": {"type": "string", "enum": ["yes", "no", "unclear"]}},
    "required": ["duties", "required", "coding", "years_required", "clearance", "only_for", "candidate_eligible"]}


## Titles that are coding jobs whatever the duties list says: the model called "Junior Full Stack Developer" and
## FullStory's "Data Engineer" "some coding" from a vague duties list. Not when the title also says the work is
## something else ("Software Support Analyst")
DEV_TITLE = re.compile(r"\b(software (engineer|developer|development engineer)|developer|programmer|full[- ]?stack"
                       r"|back[- ]?end|front[- ]?end|data engineer|(ml|ai|machine learning|computer vision) engineer"
                       r"|sde|swe)\b", re.I)
NOT_DEV_TITLE = re.compile(r"\b(analyst|support|technician|specialist|tester|sales|consultant|recruiter)\b", re.I)


def coding_share(rating: dict, title: str = "") -> str:
    if DEV_TITLE.search(title) and not NOT_DEV_TITLE.search(title):
        return "most"
    return rating.get("coding") if rating.get("coding") in CODING else "little"


def fit_score(rating: dict, title: str = "") -> int:
    """0-10, computed here rather than asked for: the model's own number excused every gap ("but they can learn")
    and put a drone-pilot job missing all its requirements at 7. How much of the job is coding sets the ceiling
    (asked after it lists the duties: asked first, as a category, it said "AI/ML" for all 116 jobs; a plain dev
    title overrides it); the share of required qualifications met (partly = half) scales it."""
    reqs = rating.get("required") or []
    met = (sum({"yes": 1, "partly": 0.5}.get(r.get("met"), 0) for r in reqs) / len(reqs)) if reqs else 0.5
    return round(CODING[coding_share(rating, title)] * (0.4 + 0.6 * met))


def resume_text(kind: str, profile: dict, cache: dict = {}) -> str:  ## noqa: B006 (deliberate per-run cache)
    if kind not in cache:
        from pypdf import PdfReader
        path = jf.DATA / profile[f"resume_{kind}"]
        cache[kind] = "\n".join(p.extract_text() or "" for p in PdfReader(path).pages).strip()
    return cache[kind]


def rate(row: dict, desc: str, resume: str, client, model: str) -> dict:
    posting = (f"Company: {row['company']}\nTitle: {row['title']}\nLocations: {row['locations']}\n\n"
               + (desc[:MAX_DESCRIPTION_CHARS] if desc else "(The description couldn't be read: rate from the title, "
                  "and no higher than 6.)"))
    r = client.chat.completions.create(
        model=model, temperature=TEMPERATURE, max_tokens=800,
        messages=[{"role": "system", "content": SYSTEM},
                  {"role": "user", "content": f"RESUME\n{resume}\n\nJOB POSTING\n{posting}"}],
        response_format={"type": "json_schema", "json_schema": {"name": "fit", "schema": SCHEMA}},
        ## No hidden reasoning first: Qwen4 spent the whole token budget thinking and returned no rating
        extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    out = json.loads(r.choices[0].message.content)
    out["described"] = bool(desc)
    return score(out, row["title"])


def score(rating: dict, title: str) -> dict:
    """Adds fit and the coding share used to the model's rating. Separate from rate(), so a saved rating can be
    scored again when the scoring changes, without asking the model again."""
    rating["coding_used"] = coding_share(rating, title)
    rating["fit"] = fit_score(rating, title)
    if not rating.get("described", True):
        rating["fit"] = min(rating["fit"], 6)
    return rating


def decide(rating: dict, profile: dict, locations: str = "") -> tuple[str, str]:
    """(status, note) from a rating: the hard lines are here, not in the prompt. A job in a favored place
    (favor_locations) gets favor_bonus toward min_fit; the hard lines are the same everywhere."""
    years, clearance = rating["years_required"], rating["clearance"]
    gaps = [r["item"] for r in rating.get("required") or [] if r.get("met") == "no"]
    gist = f"{rating['fit']}/10, {rating.get('coding_used', rating['coding'])} coding. {'; '.join(rating.get('duties') or [])}."
    if gaps:
        gist += " Missing: " + "; ".join(gaps[:4]) + "."
    if years >= 3:
        return "skipped", f"needs {years}+ years. {gist}"
    if clearance == "active clearance required" and profile.get("security_clearance", "").strip().lower() in ("", "none", "no", jf.UNANSWERED.lower()):
        return "skipped", f"needs an active clearance. {gist}"
    only_for = (rating.get("only_for") or "").strip().rstrip(".")
    if only_for and rating.get("candidate_eligible") == "no":   ## Ratings saved before 2026-12-17 have neither
        return "skipped", f"only for {only_for}. {gist}"
    min_fit = int(profile.get("min_fit") or 7)
    weighted = jf.weighted_fit({"fit": rating["fit"], "locations": locations}, profile)
    return ("ready" if weighted >= min_fit else "low fit"), gist


FIT_SKIP = re.compile(r"(needs (\d+\+ years|an active clearance)|only for .+?)\. \d+/10")   ## A skip decide() wrote


def fit_decided(row: dict) -> bool:
    """Whether the row's status came from the fit check, so re-rating may change it. A skip for any other reason
    (a duplicate, the title or place filters) isn't the fit check's to undo."""
    return bool(row.get("fit")) and (row["status"] in ("ready", "low fit")
                                     or (row["status"] == "skipped" and bool(FIT_SKIP.match(row.get("note") or ""))))


def recompute() -> int:
    profile = jf.load_profile()
    queue_path = jf.DATA / "jobs.csv"
    queue = jf.read_queue(queue_path)
    changed = 0
    for row in queue:
        path = RATINGS / f"{row['id']}.json"
        if not fit_decided(row) or not path.exists():
            continue
        rating = score(json.loads(path.read_text(encoding="utf-8")), row["title"])
        status, note = decide(rating, profile, row.get("locations", ""))
        if (status, str(rating["fit"])) != (row["status"], row["fit"]):
            print(f"  {row['status']} {row['fit']} -> {status} {rating['fit']}  {row['company'][:24]} | {row['title'][:55]}")
            changed += 1
        row["fit"], row["status"], row["note"] = str(rating["fit"]), status, note
    jf.write_queue(queue_path, queue)
    print(f"{changed} job(s) changed.")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--rescore", action="store_true", help="rate jobs that were already rated, too")
    p.add_argument("--recompute", action="store_true",
                   help="no model: score the saved ratings again (after a change to the scoring or to profile.md)")
    args = p.parse_args()
    if args.recompute:
        return recompute()

    import agent  ## The shared llama-server client and model name
    profile = jf.load_profile()
    queue_path = jf.DATA / "jobs.csv"
    queue = jf.read_queue(queue_path)
    todo = [r for r in queue if r["status"] == "new"
            or (args.rescore and fit_decided(r))]
    if args.limit:
        todo = todo[:args.limit]
    print(f"Rating {len(todo)} job(s).")
    browser_box: list = []
    try:
        for n, row in enumerate(todo, 1):
            desc = description(row, browser_box)
            try:
                rating = rate(row, desc, resume_text(row["resume"], profile), agent.client, agent.MODEL)
            except Exception as e:
                print(f"  [{n}] {row['company']}: rating failed ({type(e).__name__}); left as new")
                continue
            RATINGS.mkdir(parents=True, exist_ok=True)
            (RATINGS / f"{row['id']}.json").write_text(json.dumps(rating, indent=1), encoding="utf-8")
            row["fit"] = str(rating["fit"])
            row["status"], row["note"] = decide(rating, profile, row.get("locations", ""))
            jf.write_queue(queue_path, queue)  ## After each one: a stopped run keeps what it did
            print(f"  [{n}/{len(todo)}] {row['status']:8} {row['fit']:>2}  {row['company'][:24]} | {row['title'][:60]}"
                  + ("" if desc else "  (no description)"))
    finally:
        if browser_box:
            browser_box[1].close()
            browser_box[0].stop()

    counts = {s: sum(r["status"] == s for r in queue) for s in ("ready", "low fit", "skipped", "new")}
    ready_fill = sum(r["status"] == "ready" and r["ats"] in jf.FILLABLE for r in queue)
    print(f"\nQueue: {counts['ready']} ready ({ready_fill} Coco can fill), {counts['low fit']} low fit, "
          f"{counts['skipped']} skipped, {counts['new']} not rated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
