"""
Jobs straight from employers' own job boards, for the places you favor (favor_locations in profile.md).

The GitHub new-grad lists are mostly big national companies: a city's local employers barely show up on them. So
this finds the companies that have ever posted a job in a favored place on those lists (new grad and internships),
reads which job board each one uses from its posting links, and checks those boards for openings there.

Boards are read the way their own career pages read them, once per run, with an honest User-Agent:
    greenhouse  boards-api.greenhouse.io (public job board API)
    lever       api.lever.co/v0/postings (public postings API)
    ashby       api.ashbyhq.com/posting-api/job-board (public job board API)
    workday     the career site's own job search (filtered to the favored places)

job_data/boards.txt (git-ignored) holds one board per line, `kind:ref  # Company`. `--discover` adds the boards it
finds; lines you add or comment out by hand stay as they are.

    python job_boards.py --discover     find local employers' boards, add them to boards.txt
    python job_boards.py                list what those boards have open now (changes nothing)
"""
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import job_finder as jf

BOARDS = jf.DATA / "boards.txt"
INTERN_LISTINGS_URL = "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json"
WORKDAY_PAGE = 20
WORKDAY_MAX = 200           ## Postings read per Workday site, at most (newest first)
PAUSE_S = 0.5               ## Between requests to one site

## Where a posting link says which board it's on
LINKS = [(re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)", re.IGNORECASE), "greenhouse"),
         (re.compile(r"jobs\.lever\.co/([\w.-]+)", re.IGNORECASE), "lever"),
         (re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)", re.IGNORECASE), "ashby"),
         (re.compile(r"(https://[\w-]+\.wd\d+\.myworkday(?:jobs|site)\.com)/(?:[a-z]{2}-[A-Z]{2}/)?(?:recruiting/[\w-]+/)?([\w-]+)", re.IGNORECASE), "workday")]


favored = jf.favored


def board_of(url: str) -> str | None:
    for rx, kind in LINKS:
        m = rx.search(url or "")
        if m:
            if kind == "workday":
                if m.group(2).lower() in ("job", "details", "wday"):
                    return None
                return f"workday:{m.group(1)}/{m.group(2)}"
            return f"{kind}:{m.group(1).lower()}"
    return None


def discover(listings: list[dict], profile: dict) -> dict[str, str]:
    """{board: company} for every company with a posting in a favored place (open or not: the board is what counts)."""
    found = {}
    for job in listings:
        if favored(job.get("locations") or [], profile) and (b := board_of(job.get("url", ""))):
            found.setdefault(b, job.get("company_name", ""))
    return found


def read_boards(path: Path = BOARDS) -> list[tuple[str, str]]:
    """[(board, company)], skipping blank and commented-out lines."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        spec, _, company = line.partition("#")
        if spec.strip():
            out.append((spec.strip(), company.strip()))
    return out


def add_boards(found: dict[str, str], path: Path = BOARDS) -> int:
    """Appends boards not in the file yet, commented out or not. Returns how many were added."""
    text = path.read_text(encoding="utf-8") if path.exists() else (
        "# Job boards Coco checks for jobs in your favored places (job_boards.py). One per line: kind:ref  # Company\n"
        "# Put a # in front of a line to stop checking that board.\n")
    known = {re.sub(r"^#\s*", "", l).split("#")[0].strip() for l in text.splitlines()}
    new = [f"{b}  # {c}" for b, c in sorted(found.items(), key=lambda x: x[1].lower()) if b not in known]
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.rstrip("\n") + "\n" + "\n".join(new) + "\n", encoding="utf-8")
    return len(new)


## ---------- Reading a board ----------

def http_json(url: str, body: dict | None = None, pause=time.sleep):
    """GET (or POST body) for JSON. A site that says "too many requests" is given the time it asks for, once."""
    import urllib.error
    headers = {"User-Agent": "job-finder", "Accept": "application/json"}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 2:
                raise
            wait = e.headers.get("Retry-After", "")
            pause(min(int(wait), 120) if wait.isdigit() else 30)


def category(title: str) -> str:
    """The list's categories, from the title alone: a board doesn't say. "" for jobs that aren't either."""
    if jf.AI_TITLE.search(title):
        return "AI/ML/Data"
    if jf.SWE_TITLE.search(title) or re.search(r"\b(developer|programmer)\b", title, re.IGNORECASE):
        return "Software"
    return ""


def listing(board: str, job_id: str, company: str, title: str, locations: list[str], url: str, posted: float) -> dict:
    """A board's job in the shape of the GitHub list's jobs, so job_finder filters both the same way."""
    return {"id": f"{board.split(':')[0]}-{re.sub(r'[^A-Za-z0-9]+', '-', board.split(':', 1)[1])[-40:]}-{job_id}",
            "company_name": company, "title": title.strip(), "locations": [l.strip() for l in locations if l and l.strip()],
            "url": url, "date_posted": posted, "active": True, "is_visible": True, "category": category(title),
            "sponsorship": "", "degrees": [], "source": board}


def iso_time(value: str | None) -> float:
    try:
        return datetime.fromisoformat((value or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def greenhouse(slug: str, company: str, get) -> list[dict]:
    out = []
    for j in get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs").get("jobs", []):
        posted = iso_time(j.get("first_published") or j.get("updated_at"))
        out.append(listing(f"greenhouse:{slug}", str(j["id"]), company, j.get("title", ""),
                           (j.get("location") or {}).get("name", "").split(";"), j.get("absolute_url", ""), posted))
    return out


def lever(slug: str, company: str, get) -> list[dict]:
    out = []
    for j in get(f"https://api.lever.co/v0/postings/{slug}?mode=json"):
        cats = j.get("categories") or {}
        places = cats.get("allLocations") or [cats.get("location", "")]
        out.append(listing(f"lever:{slug}", j["id"], company, j.get("text", ""), places, j.get("hostedUrl", ""),
                           (j.get("createdAt") or 0) / 1000))
    return out


def ashby(slug: str, company: str, get) -> list[dict]:
    out = []
    for j in get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}").get("jobs", []):
        if j.get("isListed") is False:
            continue
        places = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        out.append(listing(f"ashby:{slug}", j["id"], company, j.get("title", ""), places, j.get("jobUrl", ""),
                           iso_time(j.get("publishedAt"))))
    return out


POSTED = re.compile(r"posted (today|yesterday|(\d+)\+? days? ago)", re.IGNORECASE)


def posted_ago(text: str, now: float) -> float:
    """Workday's "Posted 3 Days Ago" as a time. "30+ Days Ago" reads as 30 days."""
    m = POSTED.search(text or "")
    if not m:
        return 0
    days = 0 if m.group(1).lower() == "today" else 1 if m.group(1).lower() == "yesterday" else int(m.group(2))
    return now - days * 86400


def location_facets(facets: list[dict], profile: dict) -> dict[str, list[str]]:
    """{facetParameter: [ids]} for the site's location filters that name a favored place. Workday nests them."""
    out: dict[str, list[str]] = {}
    for f in facets:
        for v in f.get("values") or []:
            if "values" in v:   ## A group of facets (locationMainGroup -> locations)
                for k, ids in location_facets([v], profile).items():
                    out.setdefault(k, []).extend(ids)
            elif "location" in (f.get("facetParameter") or "").lower() and favored([v.get("descriptor", "")], profile):
                out.setdefault(f["facetParameter"], []).append(v["id"])
    return out


def workday(site: str, company: str, get, profile: dict, now: float, pause=time.sleep) -> list[dict]:
    """site: https://<tenant>.wdN.myworkdayjobs.com/<site>. Only postings in favored places: Workday filters them,
    and only titles that pass are opened for their full location list."""
    m = re.match(r"(https://([\w-]+)\.[^/]+)/([\w-]+)$", site)
    if not m:
        return []
    host, tenant, name = m.groups()
    api = f"{host}/wday/cxs/{tenant}/{name}"
    first = get(f"{api}/jobs", {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
    facets = location_facets(first.get("facets") or [], profile)
    if not facets:
        return []
    out, offset = [], 0
    while offset < WORKDAY_MAX:
        pause(PAUSE_S)
        page = get(f"{api}/jobs", {"appliedFacets": facets, "limit": WORKDAY_PAGE, "offset": offset, "searchText": ""})
        posts = page.get("jobPostings") or []
        for p in posts:
            title = p.get("title", "")
            if not category(title) or any(re.search(rf"\b{re.escape(w)}\b", title, re.IGNORECASE)
                                          for w in jf.items(profile.get("skip_titles"))):
                continue
            pause(PAUSE_S)
            info = get(f"{api}{p['externalPath']}").get("jobPostingInfo") or {}
            places = [info.get("location", "")] + list(info.get("additionalLocations") or [])
            posted = iso_time(info.get("startDate")) or posted_ago(p.get("postedOn", ""), now)
            out.append(listing(f"workday:{site}", info.get("jobReqId") or p["externalPath"].rsplit("_", 1)[-1],
                               company, title, places, info.get("externalUrl") or f"{host}/{name}{p['externalPath']}", posted))
        offset += WORKDAY_PAGE
        if len(posts) < WORKDAY_PAGE or offset >= (page.get("total") or 0):
            break
    return out


def fetch(boards: list[tuple[str, str]], profile: dict, get=http_json, now: float | None = None,
          log=print) -> list[dict]:
    """Every board's jobs in a favored place, as list-shaped jobs. A board that fails is reported and skipped."""
    now = now or time.time()
    out = []
    for board, company in boards:
        kind, _, ref = board.partition(":")
        try:
            if kind == "greenhouse":
                jobs = greenhouse(ref, company, get)
            elif kind == "lever":
                jobs = lever(ref, company, get)
            elif kind == "ashby":
                jobs = ashby(ref, company, get)
            elif kind == "workday":
                jobs = workday(ref, company, get, profile, now)
            else:
                log(f"  {board}: unknown kind of board")
                continue
        except Exception as e:
            log(f"  {company or board}: board not read ({type(e).__name__})")
            continue
        out.extend(j for j in jobs if favored(j["locations"], profile))
    return out


def main() -> int:
    import argparse
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--discover", action="store_true", help="find local employers' boards and add them to boards.txt")
    args = p.parse_args()
    profile = jf.load_profile()
    if not jf.items(profile.get("favor_locations")):
        raise SystemExit("No favor_locations in profile.md: nothing to look for.")
    if args.discover:
        listings = jf.fetch_listings()
        try:
            listings += http_json(INTERN_LISTINGS_URL)
        except Exception as e:
            print(f"Internship list not read ({type(e).__name__}): using the new-grad list only.")
        found = discover(listings, profile)
        added = add_boards(found)
        print(f"{len(found)} boards with jobs in your favored places; {added} new in {BOARDS.name}.")
        return 0
    jobs = fetch(read_boards(), profile)
    for j in sorted(jobs, key=lambda j: -j["date_posted"]):
        print(f"  {datetime.fromtimestamp(j['date_posted'] or 0, UTC):%Y-%m-%d}  {j['company_name'][:22]:22} "
              f"| {j['title'][:60]} | {'; '.join(j['locations'])[:40]}")
    print(f"{len(jobs)} open in your favored places.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
