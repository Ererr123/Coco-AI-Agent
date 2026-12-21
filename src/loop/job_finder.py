"""
Finds new-grad jobs for the user (docs/phase-11-job-applications.md, step 2).

Sources:
  - the SimplifyJobs New-Grad-Positions list on GitHub (a community-kept list, one JSON file, each job with a
    direct employer link), and vanshb03/New-Grad-2027 (same format; duplicates of one job are kept once)
  - local employers' own job boards for your favored places (job_boards.py, job_data/boards.txt), if any
Not Jobright or newgrad-jobs.com: Jobright's terms ban bots.

Filters come from job_data/profile.md (git-ignored). Each job that passes goes into job_data/jobs.csv
once, with the resume to send (AI or SWE) and the application system it uses (Greenhouse, Workday...),
so later steps know which ones Coco can fill. Nothing here applies to anything.

    python job_finder.py            pull the list, add new matches to jobs.csv, print a summary
    python job_finder.py --offline  use the last downloaded copy
    python job_finder.py --dry-run  show what would be added, change nothing
    python job_finder.py --no-boards  skip the local job boards (they take a few minutes)
"""
import argparse
import csv
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

DATA = Path(__file__).resolve().parent / "job_data"
LISTINGS_URL = "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"
MORE_LISTINGS = [("https://raw.githubusercontent.com/vanshb03/New-Grad-2027/dev/.github/scripts/listings.json",
                  "listings-vanshb03.json")]
MAX_AGE_HOURS = 6       ## The list is updated through the day; don't re-download more often than this
UNANSWERED = "?"

COLUMNS = ["id", "found", "posted", "company", "title", "locations", "category", "url", "ats", "resume", "fit",
           "status", "note"]

## Application systems, from the link's host. Coco fills the first three (simple one-page forms);
## the rest need an account per company or are custom, so they go on the user's own list
ATS_HOSTS = [("greenhouse", "greenhouse.io"), ("lever", "lever.co"), ("ashby", "ashbyhq.com"),
             ("workday", "myworkdayjobs.com"), ("workday", "myworkdaysite.com"), ("icims", "icims.com"), ("smartrecruiters", "smartrecruiters.com"),
             ("workable", "workable.com"), ("oracle", "oraclecloud.com"), ("bamboohr", "bamboohr.com"),
             ("jobvite", "jobvite.com"), ("taleo", "taleo.net"), ("successfactors", "successfactors.")]
FILLABLE = {"greenhouse", "lever", "ashby"}

## Titles that go with the AI resume. Checked before the list's category: "Data Engineer" is filed under
## AI/ML/Data but is closer to the SWE resume (SQL, APIs, pipelines)
AI_TITLE = re.compile(r"\b(ai|ml|machine learning|deep learning|artificial intelligence|llm|nlp|genai|generative"
                      r"|computer vision|data scien\w*|applied scien\w*|research (engineer|scientist)|mlops)\b", re.IGNORECASE)
SWE_TITLE = re.compile(r"\b(data engineer\w*|software|backend|back-end|frontend|front-end|full[- ]?stack|web|mobile"
                       r"|ios|android|devops|platform|infrastructure|site reliability|sre)\b", re.IGNORECASE)


def load_profile(path: Path = DATA / "profile.md") -> dict[str, str]:
    """`key: value` lines; headings, comments and blank lines skipped. Missing keys read as unanswered."""
    profile = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([a-z][a-z0-9_]*):\s*(.*?)\s*$", line)
        if m:
            profile[m.group(1)] = m.group(2)
    return profile


def items(value: str | None) -> list[str]:
    return [] if not value or value == UNANSWERED else [v.strip() for v in value.split(";") if v.strip()]


def fetch_listings(offline: bool = False, cache: Path = DATA / "listings.json", url: str = LISTINGS_URL) -> list[dict]:
    fresh = cache.exists() and time.time() - cache.stat().st_mtime < MAX_AGE_HOURS * 3600
    if not offline and not fresh:
        cache.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "job-finder"})
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
        json.loads(body)  ## Don't replace a good copy with a broken download
        cache.write_bytes(body)
    if not cache.exists():
        raise SystemExit("No downloaded list yet: run without --offline first.")
    return json.loads(cache.read_text(encoding="utf-8"))


## Other lists' names for the SimplifyJobs categories
CATEGORY_NAMES = {"software engineering": "Software", "data science, ai & machine learning": "AI/ML/Data",
                  "quantitative finance": "Quant", "product management": "Product", "hardware engineering": "Hardware"}


def same_categories(job: dict) -> dict:
    """A job from another list with SimplifyJobs' category names; one with none gets one from its title."""
    cat = job.get("category")
    job["category"] = CATEGORY_NAMES.get((cat or "").lower(), cat) or (
        "AI/ML/Data" if AI_TITLE.search(job.get("title", "")) else "Software" if SWE_TITLE.search(job.get("title", "")) else "")
    return job


SHORT_LINKS = ("go.vansh.nyc",)   ## vanshb03's list links through its own short links


def expand_link(url: str) -> str:
    """A list's short link as the posting it leads to (so the application system shows); the link itself if that fails."""
    if not any(f"//{h}/" in url for h in SHORT_LINKS):
        return url
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "job-finder"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.geturl()
    except Exception:
        return url


def first_of_each(listings: list[dict]) -> list[dict]:
    """One copy of each job when lists overlap (the same id or link): the first list's, SimplifyJobs'."""
    seen, out = set(), []
    for j in listings:
        keys = {("id", j.get("id")), ("url", j.get("url"))}
        if not keys & seen:
            out.append(j)
        seen |= keys
    return out


def ats_of(url: str) -> str:
    host = re.sub(r"^https?://([^/?#]+).*$", r"\1", url or "").lower()
    return next((name for name, part in ATS_HOSTS if part in host), "other")


def pick_resume(title: str, category: str = "") -> str:
    """'ai' or 'swe'. The title decides; the list's category only when the title says nothing either way."""
    if AI_TITLE.search(title):
        return "ai"
    if SWE_TITLE.search(title):
        return "swe"
    return "ai" if category == "AI/ML/Data" else "swe"


def why_not(job: dict, profile: dict, now: float) -> str | None:
    """None if the job passes the profile's hard filters, else the reason it doesn't."""
    if not job.get("active") or not job.get("is_visible", True):
        return "closed"
    cats = items(profile.get("categories"))
    if cats and job.get("category") not in cats:
        return f"category {job.get('category')}"
    local = favored(job.get("locations") or [], profile)
    days = profile.get("favor_posted_within_days" if local else "posted_within_days", "") or profile.get("posted_within_days", "")
    if days.isdigit() and now - (job.get("date_posted") or 0) > int(days) * 86400:
        return "too old"
    title = job.get("title", "")
    for word in items(profile.get("skip_titles")):
        if re.search(rf"\b{re.escape(word)}\b", title, re.IGNORECASE):
            return f"title has '{word}'"
    degrees = job.get("degrees") or []
    if degrees and all(d == "PhD" for d in degrees):
        return "PhD only"
    company = job.get("company_name", "")
    if company.lower() in {c.lower() for c in items(profile.get("skip_companies"))}:
        return "company on skip list"
    if job.get("sponsorship") == "U.S. Citizenship is Required" and profile.get("us_citizen", "").lower() != "yes":
        return "needs U.S. citizenship"
    if job.get("sponsorship") == "Does Not Offer Sponsorship" and profile.get("need_sponsorship_now", "").lower() == "yes":
        return "no sponsorship"
    places = items(profile.get("locations"))
    if (places and "any" not in {p.lower() for p in places} and not local
            and not any(place_matches(p, loc) for p in places for loc in job.get("locations") or [])):
        return "location"
    return None


STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
          "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
          "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
          "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
          "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
          "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
          "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
          "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
          "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
          "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming"}
## Short forms the list uses for a whole location
CITY_STATE = {"NYC": "NY", "SF": "CA", "South SF": "CA", "LA": "CA"}


def place_matches(place: str, loc: str) -> bool:
    """One profile place against one of the job's locations, as the list writes them: "Gainesville, FL", "Florida",
    "NYC", "Remote in USA", "Toronto, ON, Canada". A state code matches only as the state ("FL" isn't
    "Flower Mound, TX"); "remote" only means remote in the US."""
    loc = loc.strip()
    if place.lower() == "remote":
        return bool(re.fullmatch(r"remote(\s+in\s+(the\s+)?(usa|us|united states))?", loc, re.IGNORECASE))
    code = place.upper()
    if code in STATES:
        return (bool(re.search(rf",\s*{code}(,\s*(USA|US|United States))?$", loc))
                or loc.lower() == STATES[code].lower() or CITY_STATE.get(loc) == code)
    return bool(re.search(rf"(?<![a-z]){re.escape(place)}(?![a-z])", loc, re.IGNORECASE))   ## "Shelbyville" isn't "Shelbyvilleton, OH"


def favored(locations: list[str] | str, profile: dict) -> bool:
    """Whether any of a job's locations is one of the profile's favored places (favor_locations: "Shelbyville",
    "Springfield, IL"). Those jobs rank higher, get favor_bonus toward min_fit, and may be older
    (favor_posted_within_days); job_boards.py looks for them on local employers' own boards."""
    places = items(profile.get("favor_locations"))
    if isinstance(locations, str):
        locations = locations.split(";")
    return any(place_matches(p, loc) for p in places for loc in locations if loc.strip())


def weighted_fit(row: dict, profile: dict) -> float:
    """The fit a job is ranked and judged by: its rating, plus favor_bonus in a favored place."""
    try:
        fit = float(row.get("fit") or 0)
    except ValueError:
        fit = 0.0
    if fit and favored(row.get("locations") or "", profile):
        try:
            fit += float(profile.get("favor_bonus") or 0)
        except ValueError:
            pass
    return fit


def row(job: dict, now: float) -> dict:
    return {"id": job["id"], "found": datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d"),
            "posted": datetime.fromtimestamp(job.get("date_posted") or 0, UTC).strftime("%Y-%m-%d"),
            "company": job.get("company_name", ""), "title": job.get("title", ""),
            "locations": "; ".join(job.get("locations") or []), "category": job.get("category", ""),
            "url": job.get("url", ""), "ats": ats_of(job.get("url", "")),
            "resume": pick_resume(job.get("title", ""), job.get("category", "")), "fit": "", "status": "new", "note": ""}


def read_queue(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_queue(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.stem + ".", suffix=".tmp")   ## Unique: two writers can't collide
    tmp = Path(name)
    try:
        with open(fd, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def update(listings: list[dict], profile: dict, queue: list[dict], now: float) -> tuple[list[dict], Counter, int]:
    """Adds jobs that pass and aren't queued yet. Queued jobs are never dropped (their status is the user's
    history), but one not yet applied to (new, ready, low fit) that no longer passes (closed, or the profile
    changed) is marked "skipped" with the reason, in place. Returns the new rows, why the others were left out, and how many
    queued jobs were skipped."""
    by_id = {j.get("id"): j for j in listings}
    skipped = 0
    for r in queue:
        if r["status"] == "new":
            r["ats"] = ats_of(r["url"])  ## Picks up systems added to ATS_HOSTS since it was queued
        job = by_id.get(r["id"])
        if r["status"] in ("new", "ready", "low fit") and job and (reason := why_not(job, profile, now)) and reason != "too old":
            ## Not "too old": a job found in time stays a candidate while it's open
            r["status"], r["note"] = "skipped", reason
            skipped += 1
    ## One posting can be listed twice (two ids, two links, often one per city): same company and title = same
    ## job, applied to once. The first one queued is the one kept
    seen = {}
    for r in queue:
        key = same_job(r["company"], r["title"])
        if key in seen and r["status"] in ("new", "ready", "low fit"):  ## Not one already sent
            r["status"], r["note"] = "skipped", f"duplicate of {seen[key]}"
            skipped += 1
        seen.setdefault(key, r["id"])
    known = {r["id"] for r in queue}
    known_urls = {r["url"] for r in queue}
    new, left_out = [], Counter()
    for job in listings:
        if job.get("id") in known or job.get("url") in known_urls:
            continue
        reason = why_not(job, profile, now)
        if not reason and same_job(job.get("company_name", ""), job.get("title", "")) in seen:
            reason = "duplicate"
        if reason:
            left_out[reason.split(" '")[0]] += 1
            continue
        new.append(row(job, now))
        known_urls.add(job.get("url"))
        seen[same_job(job.get("company_name", ""), job.get("title", ""))] = job.get("id")
    return new, left_out, skipped


def same_job(company: str, title: str) -> tuple[str, str]:
    return re.sub(r"\W+", " ", company).strip().lower(), re.sub(r"\W+", " ", title).strip().lower()


## A pay range in a job posting: "$103,000 - $141,000", "$103K-$141K/yr", "$40.00 to $50.00 per hour"
PAY_RANGE = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*([kK])?(?:\s*(?:/\s*yr|/\s*year|per year|USD|/\s*hr|/\s*hour))?"
                       r"\s*(?:-|\u2013|\u2014|to)\s*\$?\s?(\d[\d,]*(?:\.\d+)?)\s*([kK])?")


def salary_answer(posting: str, profile: dict) -> tuple[float, str]:
    """What to put for expected salary: (amount, "year" or "hour"). With a pay range in the posting, a little above
    its midpoint (salary_above_mid_pct), never above the top; without one, salary_default a year."""
    pct = float(profile.get("salary_above_mid_pct") or 0)
    for m in PAY_RANGE.finditer(posting or ""):
        lo, hi = (float(m.group(i).replace(",", "")) * (1000 if m.group(i + 1) else 1) for i in (1, 3))
        if not 0 < lo <= hi:
            continue
        if hi < 500:      ## Hourly
            return min(round(((lo + hi) / 2) * (1 + pct / 100) * 2) / 2, hi), "hour"
        if 20_000 <= lo and hi <= 1_000_000:
            return min(round(((lo + hi) / 2) * (1 + pct / 100), -3), hi), "year"
    return float(profile.get("salary_default") or 0), "year"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--offline", action="store_true", help="use the last downloaded list")
    p.add_argument("--dry-run", action="store_true", help="show what would be added; don't write jobs.csv")
    p.add_argument("--no-boards", action="store_true", help="skip the local employers' job boards")
    args = p.parse_args()
    profile = load_profile()
    listings = fetch_listings(args.offline)
    for url, name in MORE_LISTINGS:
        try:
            listings += [same_categories(j) for j in fetch_listings(args.offline, DATA / name, url)]
        except (OSError, ValueError, SystemExit) as e:
            print(f"  {name}: not read ({type(e).__name__}), skipped.")
    if not args.no_boards and not args.offline:
        import job_boards
        boards = job_boards.read_boards()
        if boards:
            print(f"Checking {len(boards)} local job boards...")
            listings += job_boards.fetch(boards, profile, log=lambda m: print(m))
    listings = first_of_each(listings)
    queue_path = DATA / "jobs.csv"
    queue = read_queue(queue_path)
    now = time.time()
    new, left_out, skipped = update(listings, profile, queue, now)
    for r in new + queue:
        if r["status"] == "new" and (url := expand_link(r["url"])) != r["url"]:
            r["url"], r["ats"] = url, ats_of(url)
    if not args.dry_run:
        write_queue(queue_path, queue + new)

    print(f"{len(listings)} jobs on the list, {len(new)} new matches "
          + (f"(dry run: {queue_path.name} unchanged)." if args.dry_run
             else f"added to {queue_path.name} ({len(queue) + len(new)} in it now)."))
    if new:
        ats = Counter(r["ats"] for r in new)
        fill = sum(n for a, n in ats.items() if a in FILLABLE)
        print(f"  Coco can fill {fill} (Greenhouse/Lever/Ashby); {len(new) - fill} need you "
              f"({', '.join(f'{a} {n}' for a, n in ats.most_common() if a not in FILLABLE)}).")
        print(f"  Resume: AI {sum(r['resume'] == 'ai' for r in new)}, SWE {sum(r['resume'] == 'swe' for r in new)}.")
    if skipped:
        print(f"  {skipped} queued job(s) no longer match (closed, or the profile changed): marked skipped.")
    print("  Left out: " + ", ".join(f"{k} {v}" for k, v in left_out.most_common()))
    unanswered = [k for k in ("locations", "authorized_to_work_in_us", "need_sponsorship_now", "us_citizen")
                  if profile.get(k, UNANSWERED) == UNANSWERED]
    if unanswered:
        print(f"  Not filtered yet (unanswered in profile.md): {', '.join(unanswered)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
