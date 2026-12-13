# Phase 11: Coco applies to jobs

Status: **step 1 drafted, step 2 built.** Asked 2026-12-12: have Coco apply to relevant new-grad jobs from
newgrad-jobs.com and jobright.ai/jobs/recommend, automated. Decided 2026-12-12: two fixed resumes (AI
Engineer, SWE), picked per job by title; never rewritten. Profile answered 2026-12-12; your answers live
only in the git-ignored `src/loop/job_data/profile.md`, never in code, tests or docs. Entry level / new grad
only. Expected salary: `salary_default` when the posting gives no range, else `salary_above_mid_pct` above
the range's midpoint, capped at its top (`job_finder.salary_answer`). Submitting: Coco, after a dry run of ~5 (§D1).

- Step 1: `src/loop/job_data/profile.md` (git-ignored), filled from the resume; `?` marks what you still answer.
- Step 2: `src/loop/job_finder.py` pulls the SimplifyJobs list into `job_data/jobs.csv` with the
  resume and application system for each job. First pull (2026-12-12, before any location filter):
  3,055 open jobs, **285 match** (Software + AI/ML/Data, last 14 days, no senior/PhD/intern). Coco can fill
  **57** (Greenhouse/Lever/Ashby, 20%); Workday 111, other systems 117. Resume: AI 129, SWE 156.

Same rules as every phase:
- **Free and local.** No paid APIs; your resume and answers stay on the PC.
- **No quality loss.** The full eval suite, voice and picture evals don't regress.
- **She sounds human.** She tells you what she found and what she sent in her own voice.
- **Hard lines in code.** What she can submit, and when, is enforced by the server, not the prompt.

---

## 0. What the two sites are (checked 2026-12-12)

| | newgrad-jobs.com | jobright.ai/jobs/recommend |
|---|---|---|
| Who runs it | Jobright. The job table is a Jobright page in an iframe (`jobright.ai/minisites-jobs/newgrad/us/swe`) | Jobright |
| Login | No | Yes: your personal feed |
| A listing has | Title, date, work model, location, company, salary, size, industry, qualifications, H-1B sponsored, new grad | The same, ranked for your profile |
| Apply link | Goes to a Jobright job page; the employer's own link is behind an "APPLY NOW" button (script, no plain link) | Same |
| Automation | robots.txt allows newgrad-jobs.com | **Terms forbid it** (below); robots.txt disallows `/jobs/recommend` for every crawler |

Jobright's Terms of Service (jobright.ai/legal/service, updated 2026-07-29):
- §3: "you will not access the Services through automated or non-human means, whether through a bot, script or otherwise"
- §9: no "data mining, robots, or similar data gathering and extraction tools", no "systematically retriev[ing] data ... to create or compile ... a collection"
- §18: they may delete your account "at any time, without warning", and block IP addresses.

So **Coco can't drive either site** without risking your Jobright account, and the newgrad-jobs table is
the same Jobright data under the same terms. Jobright sells this exact feature itself ("Apply With
Autofill" on every job page): for jobs you find there, that is the allowed route.

## 1. The plan: same goal, sources that allow it

```
 Find (allowed sources)        Match                 Fill                    You            Track
 ------------------------      -----------------     --------------------    -----------    ---------------------
 SimplifyJobs new-grad list -> hard filters (code) -> open the employer's -> you check  -> applications.csv;
 (GitHub, via the github       + fit score (local     form in a visible      and press     Gmail server reads
 server she already has)       model) vs your         browser, fill from     Submit        "thanks for applying"
 Greenhouse / Lever / Ashby    profile                your profile                         and rejections
 public job APIs for                                                                       
 companies you pick           Jobright link you paste -----------^
```

- **Finding:** two free sources built for this.
  - **SimplifyJobs/New-Grad-Positions** on GitHub: a community-kept table of new-grad roles (company,
    role, location, sponsorship notes, a direct employer link), updated daily. Coco already has the
    read-only GitHub server.
  - **Employer job-board APIs:** Greenhouse (`boards-api.greenhouse.io/v1/boards/<company>/jobs`),
    Lever (`api.lever.co/v0/postings/<company>`) and Ashby publish every open job as public JSON, for
    exactly this kind of use. You give Coco a list of companies; she checks them daily.
  - **Jobright, by hand:** you keep browsing Jobright. When you like a job, click through to the
    employer and paste that link to Coco ("apply to this one"). She never opens Jobright.
- **Which systems:** in the first pull, Workday is 39% of matches and Greenhouse/Lever/Ashby 20%.
  Workday needs an account per company, so it's yours at first; if that list stays long, a later step can
  fill Workday forms in accounts you create (she still never makes accounts).
- **Matching:** hard filters in code first (role type, new grad / 0–2 years, location or remote,
  sponsorship if you need it, posted within N days, not already applied, not on your skip list). Then the
  local model scores fit against your resume (skills, degree, stated requirements), and **says why**.
  It's the same pattern as the coding worker: a plain prompt in its own context, so Coco's chat cache stays intact.
- **Filling and submitting: a Chrome extension in your own browser** (decided 2026-12-12; §1c). Coco prepares
  every answer; the extension fills the form; **you check it and press Submit**. Free-text questions are never
  written for you (yet), and anything not in your profile is left and highlighted.
- **Tracking:** `applications.csv` (date, company, role, link, source, fit, status). The Gmail server
  she already has matches "Thanks for applying" and rejection emails to update the status. Ask her
  "what did I apply to this week?"

## 1b. Step 3, the fit check: how it works and what it found (2026-12-12)

`src/loop/job_fit.py`. For each queued job:
- **Description:** fetched from public job data (Greenhouse, Lever, Ashby, Workday, SmartRecruiters), or
  the page in a headless browser for the rest. 125 of 136 were read; the 11 that weren't are capped at 6.
- **The model reads, code scores.** The local model lists the duties, the required qualifications (each
  met / partly / not met against the chosen resume), how much of the job is coding, the years
  required and any clearance. The score is computed: the coding share sets the ceiling (most 10, some 7,
  little 3), the share of requirements met scales it.
- **Hard lines in code:** 3+ years required, or an active clearance required: skipped.

What went wrong on the way:
| Try | Problem | Fix |
|---|---|---|
| Model gives the score | Excused every gap ("but they can learn"): a drone-pilot job missing all its requirements got 7, a financial-reporting analyst 8 | Score computed from the requirements |
| Model picks a job category first | "AI/ML engineering or data science" for all 116 jobs | Duties first, then "how much is coding" |
| Duties-based coding share | "Junior Full Stack Developer", FullStory "Data Engineer" judged "some coding" | A plain dev title counts as mostly coding (11 jobs to re-rate) |
| One job listed per city | Bank of Montreal 4 times, 11 duplicates in all | Same company + title = one job |

**First full run** (new-grad Software + AI/ML/Data jobs from the last 14 days, in your states or remote): 136 queued → 52 ready, 58 low fit, 26
skipped (11 duplicates, 11 active clearance, 2 years, 2 newly filtered titles). **13 ready ones Coco can
fill** (Greenhouse 7, Ashby 5, Lever 1); the rest are Workday (24) and other systems.
Raw ratings are saved from now on (`job_data/ratings/`), so `job_fit.py --recompute` rescores after a
scoring or profile change without the model.

**Re-rated 2026-12-12** (raw ratings saved, "some coding" ceiling 7, MetroStar and Gruve read from
Greenhouse): 136 → **71 ready, 38 low fit, 27 skipped** (13 active clearance, 10 duplicates, 2 years, 2 titles).
**18 ready ones Coco can fill** (Greenhouse 11, Ashby 5, Lever 2); 31 Workday. 10 pages answered "429 Too Many
Requests" (mostly Workday) and were rated without a description (capped at 6); the next `--rescore` retries them.
Bug found and fixed: `--rescore` and `--recompute` re-decided every skipped job, which brought duplicates and
filtered titles back into the queue. They now only touch jobs whose status the fit check set (`fit_decided`).

### Fit check benchmark: Coco vs Claude vs you (`src/loop/evals/fit_bench.py`)

30 queued jobs (fixed seed): 11 ready, 13 low fit (all 10 the dev-title rule moves), 6 skipped for years or
clearance; 12 AI resume, 18 SWE. You label each "would apply / wouldn't" from a plain one-line summary
(`job_data/fit_bench/label_me.md`). Coco and Claude (Opus 5.5, via the Claude Code CLI) get the same
prompt, resume, description and schema, and are scored by the same code, so only the reader differs.
`fit_bench.py report` gives each one's agreement with you and the jobs they get wrong.
Found while building it: some saved "descriptions" were only the careers page's menus and footer (MetroStar:
1,096 characters, no job text), which passed the 400-character minimum and got rated as if read. **Fixed:** a
careers page with `?gh_jid=` is read from Greenhouse's embed page (MetroStar, Gruve), and only lines of 8+
words count toward the minimum, so a page of menus no longer passes. (A keyword check was tried and dropped:
it threw out real postings from Raptor Maps, Touro and Varsity.)

**Results (your 30 labels, 2026-12-12):**

| "Some coding" ceiling | Coco agrees | Claude agrees |
|---|---|---|
| 6 (first version) | 23/30 | 21/30 |
| **7 (now)** | **25/30** (3 apply that you wouldn't, 2 skip that you would) | 22/30 |
| 8 | 25/30 (one more you'd skip, neurohire, gets through) | 23/30 |
| 9 | 25/30 | 24/30 |

- **Coco reads these postings better than Claude does** at every setting that matters, and she is the one
  doing the work, so 7 was picked for her. At 6, jobs that are part coding were capped below the bar even
  with every requirement met (Booz Allen, Eyebot, CVS, Tandem). At 7 they pass only when nearly all
  requirements are met.
- **Her 5 left:** MetroStar (she read only its menus, fixed above, re-rated in the next run), Tandem
  Analytics Engineer (you'd apply; she found it short), and Peraton, Global Lending's Data Developer and
  Duly's Data Scientist (she'd apply; you wouldn't). Those last three aren't tuned for: only 30 jobs, and
  a rule written for 3 of them would be fit to this sample, not to your taste.
- Clearance (your answer "b"): only an **active** clearance you'd need to already hold is a skip, which is
  how the code already worked. Your two Microsoft labels were corrected to "wouldn't".

## 1c. Step 4: why a Chrome extension, and how to use it (2026-12-12)

All three systems check for bots on Submit, read from the real forms of the ready jobs: **Greenhouse and Ashby
run invisible reCAPTCHA Enterprise, Lever runs hCaptcha.** An automated browser (Playwright) is easy for those
to spot even if you press Submit yourself, and a low score doesn't show an error: the application is quietly
marked as spam. Hiding the automation is exactly what they look for, and we won't. So the filling happens in
your own Chrome, the way Simplify's and Jobright's autofill work: an ordinary browser, a person submitting.

```
 job_finder.py -> job_fit.py -> jobs.csv (ready)          your Chrome
                                     |                    +--------------------------------------+
 job_apply_server.py (127.0.0.1, key) <--- /next -------- | popup: "Open the next job"           |
        |  limits: 10/day, 4 min apart,     /answers ---- | content.js: reads the questions,     |
        |  2 per company per 30 days        (+ resume)    |   fills, highlights what's left      |
        |                                   /submitted -- | you check, you press Submit; logged  |
        v                                                 |   when the page says "thank you"     |
 applications.csv, answers.md (your new answers)          +--------------------------------------+
```

- `job_answers.py`: one answer per question from `profile.md`, your earlier answers (`answers.md`) and the pay
  range in the description. Never guessed; statements you agree to ("I acknowledge", privacy policy) are always
  yours and never remembered. Rules come from the wording on the real forms.
- `job_apply_server.py`: only on 127.0.0.1, every request needs the key, no CORS (a web page can reach
  localhost, but can't read your profile from it or log fake applications).
- `extension/`: Manifest V3. Panel on the form (Fill, Next job, Skip), popup (Open the next job), options (key).
  No code path clicks Submit. An application is logged only once the page confirms it.

**Set up (once):** `python job_apply_server.py` in `src/loop` (prints the key) → Chrome → `chrome://extensions`
→ Developer mode → Load unpacked → `src/loop/extension` → the extension's Options → paste the key → Save and test.
**Each day:** start the server, click the extension → Open the next job → check the form, answer what's
highlighted, Submit → Next job.

**On the 13 real ready forms** (read only): Baba, Silna Health, Machina Cognita: nothing left for you;
Eyebot, Affirm: 1 (a free-text project question; pronouns); the rest 2–6, mostly company-specific
("Are you an employee of Flutter?", non-competes, onsite days) and profile gaps (address, zip, over 18,
highest education, pronouns), which are asked once and then remembered.

## 2. What she must never do (enforced in code)

| Rule | Why |
|---|---|
| Never invent an answer. A question the profile doesn't answer → she stops and asks you, and the answer is saved for next time | Applications carry legal statements (work authorization, "I certify this is accurate") |
| Never change facts on your resume. Tailoring, if you want it (§D3), only reorders and picks from what's true | A fabricated skill gets found in the interview |
| Never solve or get around a CAPTCHA, and never use a site whose terms ban bots | Your accounts, and it's their rule |
| Never create accounts on your behalf (Workday, iCIMS, Taleo). Those jobs go to a "do these yourself" list | Passwords and terms you agree to are yours |
| At most 10 a day, one at a time, at least 4 minutes apart, in a normal visible browser (not headless) | Bursts of submissions are what bot detection looks for |
| At most 2 applications to one company per 30 days; never the same posting twice | Recruiters see every application from you to their company; some companies cap it |
| Only jobs the fit check rates 7/10 or better | Applying to everything is what gets a candidate ignored |
| No LinkedIn, Jobright or other job-board accounts are ever automated | Those are the accounts that get restricted for bots; employer forms are the person's own application |
| Same identity every time: one email, the real resume, profile answers only | Mismatched details across applications look like spam |
| EEO / demographic questions default to "decline to answer" unless you set them | Your call, not hers |

## 3. What she needs from you

- Your **resume** (PDF). It's read with pypdf (installed), and you check the parsed profile once.
- A **profile** file (`src/loop/job_profile.md`, git-ignored): contact details, links, school, degree and
  date, GPA if you list it, work authorization and sponsorship, locations, remote OK, earliest start, salary
  floor, standard answers (how you heard about us, relocation), EEO choices.
- **Targets:** role types (SWE, data, ML...), seniority, locations, companies to watch, companies to skip.

## 4. Steps (in order, each measured)

| # | Step | Done when |
|---|---|---|
| 1 | Profile: read the resume, Coco asks for what's missing, you review the file | Profile complete, nothing guessed |
| 2 | Finder: SimplifyJobs list + Greenhouse/Lever/Ashby APIs → `jobs.csv`, no duplicates | A day's pull checked by eye against the sources |
| 3 | Matcher: filters + fit score with reasons | On 30 listings you label yes/no, it agrees on most and never passes a hard-filter fail |
| 4 | Chrome extension + `job_apply_server.py` for Greenhouse, Lever, Ashby: fills, uploads, highlights what's left, logs after your Submit | **Built 2026-12-12.** Test forms filled correctly (6 browser tests); on the 13 real ready forms (read, never typed into) it fills 5–23 fields each and leaves 0–6 required questions |
| 5 | You submit; tracker + Gmail status | 5 real applications end to end, each checked by you |
| 6 | ~~Auto-submit~~ Dropped: every form has bot detection on submit (§1c) | |

Evals never press Submit on a real site. Fixture forms are our own HTML copies of the standard
layouts, scored field by field.

## D. Decisions for you

1. **Who presses Submit?** (a) You, after Coco fills it (suggested, at least to start); (b) Coco, within
   a daily cap, only when every answer came straight from your profile; (c) Coco always.
2. **Jobright:** OK to leave it as a site you browse yourself (paste links to her, or use its own
   autofill)? Automating your Jobright account breaks its terms and risks the account, so it isn't in
   this plan.
3. ~~Resume~~ Decided: two fixed resumes, AI Engineer and SWE, chosen by job title (`job_finder.pick_resume`;
   the list's category only when the title is vague; Data Engineer gets SWE).
4. **Cover letters:** never, only when required, or always?
5. **Your targets:** roles, locations, remote, sponsorship need, salary floor, companies to watch/skip.
6. **Order:** finish phase 10 (coding steps 4–5, then window and avatar) first, or pause it and do this now?

## Sources

- Jobright Terms of Service: https://jobright.ai/legal/service; robots: https://jobright.ai/robots.txt
- newgrad-jobs.com robots: https://www.newgrad-jobs.com/robots.txt
- SimplifyJobs New-Grad-Positions: https://github.com/SimplifyJobs/New-Grad-Positions
- Greenhouse Job Board API: https://developers.greenhouse.io/job-board.html
- Lever Postings API: https://github.com/lever/postings-api
- Ashby public job postings API: https://developers.ashbyhq.com/docs/public-job-posting-api
- Playwright for Python: https://playwright.dev/python/
