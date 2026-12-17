# Phase 11: Coco applies to jobs

Status: **step 1 drafted, step 2 built.** Asked 2026-12-12: have Coco apply to relevant new-grad jobs from
newgrad-jobs.com and jobright.ai/jobs/recommend, automated. Decided 2026-12-12: two fixed resumes (AI
Engineer, SWE), picked per job by title; never rewritten. Profile answered 2026-12-12; your answers live
only in the git-ignored `src/loop/job_data/profile.md`, never in code, tests or docs. Entry level / new grad
only. Expected salary: `salary_default` when the posting gives no range, else `salary_above_mid_pct` above
the range's midpoint, capped at its top (`job_finder.salary_answer`). Submitting: **Coco submits complete forms herself
since 2026-12-16** (§1d); anything only you can answer waits on your "needs you" list.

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

## 1d. Step 6: she applies on her own, and everything is tracked (2026-12-16)

Asked 2026-12-16: "she doesn't auto apply to the jobs that she can", and "even when I apply manually it doesn't keep
track". Found: the job server had never run (nothing started it) and the extension wasn't installed, so nothing could
be logged; Workday applications had no way to be logged at all.

**Tracking.** Coco's app starts the job server (`job_apply_server.serve_in_background`). The Jobs panel shows the
extension's set-up steps (with the key) until the extension first connects, an **I applied** button on every job
(Workday too), and a **Needs you** list. Coco has job tools when you talk about jobs (`servers/jobs_server.py`, tool
group `jobs`): what was sent, record "I applied to X", start applying. Each sent application's answers are saved in
`job_data/sent/` for interviews.

**Applying.** Three profile settings, each `yes` by your choice and each can go back to `no`:
- `auto_submit`: in a tab Coco opened ("Start applying", the popup, or her `start_applying` tool; the link carries
  `#coco-auto`), the extension fills the form and, if no required question is left, clicks the form's own Submit
  once, waits for the confirmation, logs it, and opens the next job in the same tab within the limits. Tabs you opened
  yourself are only filled.
- `attest_standard`: the standard statements are ticked (the information is accurate; you've read the privacy policy,
  notice or terms). Never a background or drug check, arbitration, a non-compete, texts or calls, or a signature.
- `consent_background_check`: a box consenting to a background or drug check is ticked, but not if it also agrees
  to arbitration, texts or calls, a non-compete or a signature.
- `draft_written`: required written questions ("Why do you want to work here?") are drafted by Claude (Claude Code CLI,
  Sonnet, `job_writer.py`) from your resume and the posting only. If the resume can't answer it honestly, nothing comes
  back and it stays yours. Facts about you are never drafted. This sends the resume and posting to Anthropic.

**Never:** a CAPTCHA is never solved or worked around (a visible one puts the job on "needs you"). Pacing, by your
choice (2026-12-16): up to 20 a day, a random 1 to 5 minutes between applications (`min_minutes_between`,
`max_minutes_between`), and a short uneven pause (0.15 to 0.6 s) between fields while she fills a form. These limits
are our own guesses; no site publishes a safe rate. A form that doesn't confirm within 45 s goes to "needs you" as
"check whether it went through".

**On the 18 real ready forms (read only, 2026-12-16):** 5 would go through on their own (FullStory, Eyebot, Machina
Cognita, Baba, DHI Group); 12 need you, mostly company-specific questions and 4 profile gaps (pronouns, address, zip,
highest education) that are asked once and then remembered; 1 page showed no form. Tests: 25 answer, 21 server, 13
browser (5 auto-submit), 2 job-tool tests.

## 1e. Questions she can't answer: Claude decides, or you're told (2026-12-16)

Asked 2026-12-16: "she should flag it, send the request to you, and then you evaluate it. If you can make a
determination do it, and save that determination for further uses. If not, have a way for her to alert me."

- **Rules first** (`job_answers.py`): new wordings learned the same day: "Are you an employee of X / employed by X?"
  is `previously_worked_here` (always No); "open to working out of the X office?" is `willing_to_relocate` (Yes).
  "Are you currently employed?" (no company) and "can you currently commute" stay out of these rules.
- **Then Claude** (`job_resolver.py`, `resolve_with_claude: yes`): each required question the rules left empty (not a
  statement, not a written one, not an upload) goes to Claude (Sonnet, Claude Code CLI) with the profile (contact
  details removed), earlier answers and resume. It answers only when the facts settle it (a re-wording, something
  worked out from them like commuting distance from your city) and otherwise says why it's yours: preferences,
  consents, agreements, relationships, past applications, anything you sign. Its answers go into `answers.md` with
  a `# Claude decided (date): reason` line above, so they're reused and you can check or delete each one.
- **Then you:** the job goes on "needs you", Coco says so in the chat (which job, which questions), and the Jobs
  panel lists each question once with a box or the form's own choices. Your answer is saved (`# You answered`) for
  every later form, and a job that was waiting only on answers goes back in her queue. A statement you sign can't be
  answered ahead: that job stays yours to open and send.

**Dry run on the 18 real forms (nothing saved or sent):** 8 would now go through on their own (5 before the label
fix and these rules). Claude decided 7 questions (US residence, distance from offices, commuting, school, education,
work authorization) and left 15 to you (drug test, onsite days, past applications, relatives, pronouns, address,
"top technical strength", travel, a vehicle).

## 1f. Your "normally no", and a review of the whole pipeline (2026-12-16)

You said: highest completed education is the B.S. (the M.S. is nearly done), no non-compete, no opt-ins, and "when it
asks for those kinds of personal questions the answer is normally no".
- **Profile:** `highest_education`, `bound_by_agreement: No`, `opt_in_updates: No`, `personal_questions_default: No`.
- **Rules** (`job_answers.personal_answer`, asked before the statements because these use words like "agreement"):
  agreements with an employer get No; an opt-in box is left unticked and an opt-in question gets No; "have you
  applied here before?" is answered from her own log (`applied_here`, filled in by the server per company).
- **Claude** applies `personal_questions_default` to the rest of the yes/no questions about your circumstances
  (conflicts of interest, outside work, government ties...). Criminal history and anything you sign stay yours.
- The Massachusetts lie-detector notice is a standard statement; Greenhouse's education dates ("End date month") are
  your graduation month and year.

**Review** (four Sonnet reviewers, then fixes, each with tests):
- Answers: "authorized to work without sponsorship" now gets your authorization (it got the sponsorship answer);
  "ever worked with Python" is no longer "worked at this company"; "able to obtain a clearance", "failed a drug test",
  "current salary", "mobile development" and a free-text "Citizenship" are no longer answered from the wrong key; a
  choice "No" no longer picks "Not sure".
- Server: one lock per data folder (the app and its server had separate ones); typed written answers aren't reused
  at other companies; Greenhouse embeds with a job id in the link are told apart; a bad profile number or log row no
  longer breaks it; manual applications aren't logged twice; skipped and sent jobs leave the "needs you" list.
- Extension: a "thanks" page that loads after Submit is logged (it used to be lost and stall the run); Fill pressed
  twice submits once; only the page itself acts, never a frame in it; one wait timer at a time; required fields are
  read back before Submit; a `#coco-auto` link only submits for a ready job on your list; a page with no form goes on
  "needs you" instead of stalling.
- Coco: the jobs tools load for job talk only ("cron job" and "apply the patch" don't count any more); the start-up
  tool check now runs with thinking off, like her real replies.
- Found on the real forms: Greenhouse puts a hidden "required" twin under each dropdown, and a heading above one made
  it look like a question on one company's form: such twins are ignored. A closed posting redirects to the company's board ("no
  longer open"): it's skipped and the run goes on, instead of filling the job-alert box.

**Antigravity review** (two rounds, `.claude/skills/antigravity`): round 1 found 13 problems and all were fixed. Among
them: signature fields typed for you, consents bundled with waivers or promotions ticked, "work in the US without
sponsorship" answered No, a page able to forge the extension's "submitted" note, and a race between processes on the
job files. Round 2 confirmed 11 fixes and found 7 smaller gaps (more signature and consent wordings, office-days read
as relocation, "require remote", a late-rendering thanks page, a tab left in auto mode), all fixed. Tests: 563 pass.

**Dry run on the 18 real forms (nothing saved or sent):** 17 would now go through on their own; the 18th (Alarm.com)
has closed and would be skipped. Claude decided 11 questions, among them "top technical strength" (Python) and
"previously employed at Affirm" (No). Tests: 545 pass.

## 1g. The first real run: Greenhouse's dropdowns (2026-12-16)

You started applying and she "went through the same one over and over, and didn't fill them in". Found:
- Chrome was still running the old extension: Chrome doesn't reload an unpacked extension when its files change.
- Every Greenhouse dropdown was left empty, on the old and the new code alike. Those dropdowns open only for real key
  presses. They ignore events a script sends, though plain text boxes take those fine. The test pages imitated them
  too kindly, and the read-only dry run never filled anything.

**Fix** (extension 0.3.0):
- The extension types into the dropdowns, and picks from them, as real input through Chrome's debugger: the new
  `debugger` permission, on that tab only, released after each form. While it's attached, Chrome shows "Coco job
  applications started debugging this browser".
- Before asking Coco, she opens each dropdown to read its choices, so the answer is one of them ("Master's Degree",
  not "M.S. in Computer Science").
- An option is picked with the arrow keys and Enter; a click on it didn't always take.
- A city search ("Springfield, IL") matches "Springfield, Illinois, United States".
- On a real Greenhouse form (filled in a test browser, never submitted), all 13 dropdowns and every required field filled.

The two jobs at that company went back to "ready". A campus posting from the same company was skipped: it was only
for one university's students, and it would have used the second application that company allows in 30 days.

## 1h. She wasn't submitting: the page redrew itself, and Claude now fixes her first (2026-12-16)

Two companies' Greenhouse forms came back "required fields still empty after filling", with every dropdown empty, though
the same code filled them in a test browser. Found by running the real extension (its background and Chrome's
debugger) in a test Chrome:
- Greenhouse's page is drawn twice: once as sent, then again by React when its scripts start. If anything was added
  to the page before then, the second draw doesn't match, and React throws the whole page away and draws it again
  (React error #418). The extension's panel counted as an addition. So whatever she filled before the redraw was
  gone, and the read-back found the fields empty.

**Fix** (extension 0.4.0):
- She waits for the page to settle before touching it: loaded, then nothing changing for a second, capped at 10.
- If a page redraws itself anyway, the panel goes back. A fill that was running starts over on the new page, and
  only that one is ever submitted.
- On the same real form, with the real extension: 25 filled, all 13 dropdowns and the resume. Only 3 optional fields
  were left, so with `auto_submit: yes` she'd have sent it.

**Claude looks first** (`job_fixer.py`, `fix_with_claude: yes`). You asked: "if she runs into an issue, she
defaults to you and you try to find and fix the issue, if not it should report to me".
- **Which stops count.** Only those that look like her own bug: an answer she had that the page wouldn't take,
  required fields still empty after filling, or no Submit button found. Questions only you can answer, CAPTCHAs,
  closed postings and an unconfirmed Submit (it may have gone through) still come straight to you.
- **What goes to Claude.** The extension sends a snapshot of the failed fields: their markup, the options, and
  what she picked. Your typed answers stay in the browser. Your contact details and demographics are blanked on
  this PC before anything is sent.
- **Where Claude works.** Claude Code (Sonnet, at most $2 a look) gets a throwaway copy of the repo with no
  git-ignored files in it. It can read the copy, edit only the copy's `src/loop`, and check syntax. It has no
  web, no MCP servers and no other commands.
- **When a change is kept.** All four must hold:
  - it only touches `extension/content.js`, `job_answers.py` and the tests
  - its added lines bring in nothing that reaches out: imports, network, files, URLs, `chrome.*`, eval
  - it's 300 lines or fewer, and the whole test suite passes in the copy
  - it applies cleanly to your working tree, where it stays uncommitted for you to see in git
- **What happens next.** If the change is kept, the job goes back on the list and you get a chat notice saying
  what changed. A fix to `job_answers.py` takes effect at once. A fix to the extension makes it reload itself at
  its next "next job". If the change isn't kept, the job is yours as before, with Claude's diagnosis in the
  notice, and any change it made is saved in `job_data/issues/`.
- **Limits.** One look per job, 3 a day, one at a time.
- **Tested.** A live run on a throwaway repo with a planted dropdown bug took 14 s and $0.04; Claude found the
  bug, and its fix passed the checks and was applied. That run also caught a real problem: a relative edit rule
  doesn't match Windows paths, so the rule is now the copy's absolute path.

Also: education start dates (`education_start`; the B.S. ran Aug 2022 to Jan 2025), and "who referred you?" gets
"N/A" (`referred_by` if someone ever does).

## 1i. The second real run: Lever sent, Greenhouse didn't, and windows everywhere (2026-12-16)

Global Lending Services (Lever) went through, her first. The Greenhouse forms stopped again, and the app opened
console windows over and over. Found, in order:
- **The check before Submit read Greenhouse's dropdowns wrong.** A picked choice shows beside the search box, and
  the box itself is empty again, so every filled dropdown read as empty. Claude's first look (job_fixer) found this
  from the snapshot your run sent, and its fix was right. The test forms' dropdowns now behave the same way, with a
  test that fails without the fix.
- **The windows.** Inside Coco's app, Python runs as `pythonw.exe`, which has no console. Every command the fixer
  ran (git, Claude Code, the test suite and everything the tests start) opened a window of its own. All of them now
  run hidden, and the fixer's test run uses `python.exe`, whose hidden console its children share. Closing the app
  had killed the fixer mid-way: a look cut short now starts again when the app starts.
- **Her panel sat over Greenhouse's Submit button** (both at the bottom right), so her real click hit the panel.
  Nothing happened, and she waited on "Submitting..." for good. The panel is now hidden during a real click, she
  clicks only when the button is what's under the point, and a Submit click that doesn't register is made again
  directly. A message to the extension that gets no answer stops waiting after 20 s.
- **A city search can take seconds:** she now waits up to 6 s for suggestions (2.5 s before).
- **Tracking:** each application that goes through now shows in the chat ("Sent: ... (n today)"), refreshes the
  Jobs panel's Sent list, and goes in the activity log. jobs.csv and applications.csv already recorded it.

Checked on the same real form with the real extension and auto-submit on. Everything filled, Claude settled the
judgment questions, and she clicked Submit. The test browser blocked the application's POST to Greenhouse inside
the page, so nothing was sent.

## 1j. The third run: an old extension, and Greenhouse's emailed code (2026-12-17)

Both of that company's forms stopped again with every dropdown "still empty", and each dropdown came to you as a question, though
they were filled on screen. That is exactly what the extension did before §1i's read-back fix. The same form filled,
read back and reached Submit in a visible test window with the current code, so your Chrome was most likely still
running the old files. Chrome keeps running an unpacked extension's old files until it's reloaded, and nothing told
it to. Found and fixed:
- **She reloads herself.** The extension sends its version with each GET /next. A version that isn't the one in
  `extension/manifest.json` gets `{"reload": true}` (once per version per run, so there's no reload loop), and an old
  one that sends no version gets the same. A newer extension still works with an older server.
- **Every stop keeps what she saw.** The snapshot goes to `job_data/stuck/<job id>.json` even when Claude doesn't
  look. The last run's snapshot had been dropped, because Claude had already looked at those two jobs.
- **Antigravity's review** (Gemini, an independent read of the code) found four more things worth fixing:
  - The debugger was detached after filling and attached again for the Submit click. Chrome's "started debugging"
    bar came back and pushed the page down under a click already aimed. It now stays attached until after Submit.
  - One slow reply from a throttled background tab switched real input off for the rest of the page. Now only an
    error from the debugger does.
  - The page now acts as focused while the debugger is attached (`Emulation.setFocusEmulationEnabled`), for a Chrome
    window that isn't in front.
  - A form redrawn under her panel left her reading fields no longer on the page. They still read as filled, and she
    clicked a Submit button that was gone. Now she fills it again (twice at most) and finds the button again. A test
    showed the hang before the fix.
- **Greenhouse's emailed code.** A real submission from the test browser (a visible window driven by Playwright) got
  as far as Greenhouse's own check. It emailed a code "to confirm you're a human" and wanted it typed in. She never
  types it: that is a human check, so it's yours, like a CAPTCHA. She used to call this "submit wasn't confirmed" and
  move that tab on to the next job, throwing the code box away. Now she tells you, leaves that tab open for you, and
  goes on in a new tab. Your Submit with the code is logged as sent. Your own Chrome, with your history, should be
  asked less often than a browser driven by a test tool, so real submissions happen only from your Chrome.
- **Who may apply.** Netic's "Software Engineer" got a 9 and was next in line, but it's a gap-year program for enrolled
  undergraduates. The fit check now also notes who a posting is only for (`only_for`) and whether the resume puts you in
  that group. If it doesn't, the job is skipped ("only for ..."). Rating had also been failing outright: the local
  Qwen4 thought until it ran out of tokens, so thinking is now off for ratings, as it is for her chat replies.

## 1k. Finding and tracking first: your area, local job boards, and your email (2026-12-17)

You asked to pause applying and focus on finding jobs and keeping track of them. Three changes:

**Your favored places count more.** `favor_locations` in profile.md lists the cities to weigh more (made-up example:
`favor_locations: Springfield, IL; Shelbyville`). Write "City, ST" when a city name is shared, and names match as
whole words, so "Shelbyville" isn't "Shelbyvilleton". A job in one of those places:
- ranks `favor_bonus` (default 0) higher: in what she opens next, and in the Jobs panel, tagged "your area";
- counts the same bonus toward `min_fit`, so a 5 with a bonus of 2 is "ready". The hard lines don't move: 3+ years,
  a clearance, and "only for" still skip it everywhere;
- passes the location filter even outside `locations`, and may be older (`favor_posted_within_days`, else
  `posted_within_days`): local openings are few, so an older one is still worth seeing.

**More places to look.**
- *A second GitHub list.* vanshb03/New-Grad-2027 is in SimplifyJobs' format, so it's read the same way. Its
  categories are mapped to Simplify's, a job on both lists is kept once (Simplify's copy), and its `go.vansh.nyc`
  short links are expanded to the real posting so the application system shows. Other lists looked at:
  speedyapply/2027-SWE-College-Jobs (Markdown tables only, no data file), and jobright-ai (not used, as above).
  Lists like these add more jobs everywhere, but few in any one city: of 3,055 open jobs on Simplify's list, a
  metro area might have 18.
- *Local employers' own job boards* (`job_boards.py`). `--discover` takes every company that has ever posted a
  job in a favored place on Simplify's new-grad and internship lists. It reads from the posting link which job
  board each company uses, and writes `job_data/boards.txt` (git-ignored), one board per line. You can add
  companies or comment lines out. Then every `job_finder.py` run reads those boards and keeps the jobs in your
  favored places, and they go through the same filters and fit check as the list's. Boards are read the way
  their own career pages read them, once per run, with the finder's honest User-Agent:
  - Greenhouse, Lever and Ashby through their public job-board APIs;
  - Workday through the career site's own job search, filtered by its location facets to your places. Only
    titles that pass are opened for their full location list.
  A site that answers "too many requests" gets the wait it asks for, once. A board that fails is named and
  skipped. Big employers that run their own career sites (not one of these four) aren't covered. For those,
  browse Built In or TrueUp for your city yourself: both are worth a look, and neither is read automatically.

**She looks every day.** Until now the job list changed only when someone ran `job_finder.py` and `job_fit.py` by
hand. Now the window runs both once every 24 hours while it's open (`FIND_JOBS_HOURS`):
- **When:** checked hourly, the first time 10 minutes after she starts, so her model has loaded and the email check
  has gone first. The time of the last run is in `job_data/last_find.txt`.
- **How:** each script runs in its own process without a console window, so the window stays quick. A rating
  shares her model with the chat, so she answers more slowly while it runs.
- **What she says:** how many new jobs are ready, how many are in your area, and the best three.

**Where every application stands** (`job_tracker.py`, Jobs → Applied).
- **The list:** every application she logged (applications.csv), plus the ones you sent elsewhere that your
  email confirms (Indeed, LinkedIn, a company's own site). It used to show only the last 20 she sent.
- **Stages:** applied, assessment, interview, offer, rejected, withdrawn.
  - Emails move an application along. A late "thanks for applying" never undoes a later step.
  - You can set a stage yourself, and a later email still counts.
  - Anything still "applied" after 30 days is marked "no reply yet".
- **How email is read:** with her existing read-only Gmail access (`servers/gmail_server.py`, gmail.readonly),
  through one Gmail search for application words and application systems.
  - Each new email is classified by the local model: about an application or not, the company, the role, the
    stage. Nothing leaves the computer.
  - Each email is looked at once. One the model couldn't classify is tried again next time.
  - Emails with a security or login code are never read: those codes are yours (§1j).
- **When:** the window checks 3 minutes after it starts and every 3 hours while it runs. "Check email" checks now.
  - The first check looks back 60 days, 200 emails at a time.
  - She tells you what moved ("From your email: Palmtree Labs: Software Engineer → interview").
  - Her `job_applications` chat tool reports stages too.
- **Gmail's quota:** Gmail has a per-minute quota on searches. The tracker reads Gmail through its own client, which
  waits and retries when the quota is used up. The Gmail server reported that as "access expired".

## 2. What she must never do (enforced in code)

| Rule | Why |
|---|---|
| Never invent an answer. A question the profile doesn't answer → she stops and asks you, and the answer is saved for next time | Applications carry legal statements (work authorization, "I certify this is accurate") |
| Never change facts on your resume. Tailoring, if you want it (§D3), only reorders and picks from what's true | A fabricated skill gets found in the interview |
| Never solve or get around a CAPTCHA, and never use a site whose terms ban bots | Your accounts, and it's their rule |
| Submit only in a tab Coco opened, only with `auto_submit: yes`, only with no required question left (§1d) | You decided 2026-12-16; anything uncertain waits for you |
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
| 6 | Auto-submit, tracking (§1d) | **Built 2026-12-16.** On your say-so, after the dry run on the real forms |

Evals never press Submit on a real site. Fixture forms are our own HTML copies of the standard
layouts, scored field by field.

## D. Decisions for you

1. ~~Who presses Submit?~~ Decided 2026-12-16: Coco, when nothing required is left; written answers drafted by
   Claude from the resume; standard statements ticked (§1d).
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
- vanshb03 New-Grad-2027: https://github.com/vanshb03/New-Grad-2027
- speedyapply 2027-SWE-College-Jobs: https://github.com/speedyapply/2027-SWE-College-Jobs
- Open-source trackers that read Gmail (looked at, not used): https://github.com/coolbrother/apply-potato, https://github.com/zichengalexzhao/job-app-tracker
- Playwright for Python: https://playwright.dev/python/
