"""
What to put in each field of a job application (docs/phase-11-job-applications.md, step 4).

The Chrome extension reads the form's fields (label, kind, options) and asks job_apply_server.py; this decides
each answer from job_data/profile.md, the answers you gave before (job_data/answers.md), and the job's
description (for the pay range). A field it can't answer from those comes back empty with a reason: it is
never guessed, and nothing is written by a model.

A field is a dict: {"key", "label", "kind", "options", "required"}, kind one of text, textarea, select,
radio, checkbox, combobox, file. An answer is {"key", "value" or None, "why"}; for select/radio/checkbox
the value is one of the options exactly; for combobox it is the text to type and pick.
"""
import re
from pathlib import Path

import job_finder as jf

ANSWERS = jf.DATA / "answers.md"   ## "question => answer" lines you gave once; matched by the question's wording

## Checkboxes you tick to agree, certify or acknowledge: always yours to tick, and never remembered,
## even after you ticked one once (each is a statement about that application)
ATTESTATION = re.compile(r"\b(acknowledg|certif|attest|agree|consent|i have read|i understand|accurate|true and complete"
                         r"|privacy (policy|notice)|terms)\w*", re.I)
DECLINE = re.compile(r"decline|don.?t wish|do not wish|prefer not|not to (self[- ]?)?identify|choose not|rather not"
                     r"|not to answer|not specified", re.I)
YES, NO = "Yes", "No"


def norm(label: str) -> str:
    """A question's wording without the decoration forms add: asterisks, "(required)", spacing, case."""
    label = re.sub(r"[*✱]|\(required\)|\(optional\)", " ", label or "", flags=re.I)
    return re.sub(r"[^a-z0-9]+", " ", label.lower()).strip()


def load_answers(path: Path = ANSWERS) -> dict[str, str]:
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=>" in line and not line.lstrip().startswith("#"):
            q, _, a = line.partition("=>")   ## Not ":": questions and answers ("3:1", "9:00") both hold colons
            if q.strip() and a.strip():
                out[norm(q)] = a.strip()
    return out


def remember(label: str, value: str, path: Path = ANSWERS) -> bool:
    """Saves an answer you gave to a new question, for the next form that asks it. Not attestations."""
    label, value = " ".join((label or "").split()), " ".join((value or "").split())
    if not label or not value or ATTESTATION.search(label) or "=>" in label:
        return False
    if norm(label) in load_answers(path):
        return False
    if not path.exists():
        path.write_text("# Answers you gave to application questions, reused when a form asks the same thing.\n"
                        "# One `question => answer` per line; edit or delete freely.\n", encoding="utf-8")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{label} => {value}\n")
    return True


def yes_no(value: str | None) -> str | None:
    v = (value or "").strip().lower()
    return YES if v in ("yes", "y", "true") else NO if v in ("no", "n", "false", "none") else None


def known(profile: dict, key: str) -> str | None:
    v = (profile.get(key) or "").strip()
    return None if not v or v == jf.UNANSWERED else v


def major(profile: dict) -> str | None:
    m = re.search(r"\bin\s+(.+)$", profile.get("degree", ""))
    return m.group(1).strip() if m else None


def salary_text(profile: dict, description: str) -> str:
    amount, unit = jf.salary_answer(description, profile)
    return f"${amount:,.2f} per hour" if unit == "hour" else f"${amount:,.0f}"


## (pattern on the normalized question, how to answer). First match wins, so specific before general.
## Each answer function gets (profile, job context) and returns the answer in plain words, or None.
RULES = [
    ## Names
    (r"^(legal )?first name|^given name", lambda p, c: known(p, "first_name")),
    (r"^(legal )?last name|^family name|^surname", lambda p, c: known(p, "last_name")),
    (r"preferred (first )?name|^nickname", lambda p, c: known(p, "preferred_name")),
    (r"^(full |legal )?name$|^your name$|(legal )?first and last name|full (legal )?name",
     lambda p, c: " ".join(filter(None, [known(p, "first_name"), known(p, "last_name")])) or None),
    (r"pronoun", lambda p, c: known(p, "pronouns")),
    ## Contact
    (r"\bemail\b", lambda p, c: known(p, "email")),
    (r"\b(phone|mobile|cell)\b", lambda p, c: known(p, "phone")),
    (r"^country\b", lambda p, c: known(p, "country")),
    (r"^(current )?(location|city)\b|where are you (currently )?(located|based)", lambda p, c: ", ".join(
        filter(None, [known(p, "city"), known(p, "state")])) or None),
    (r"^state\b|^province\b|state .*(reside|live)|(reside|live) in .*state|state of residence",
     lambda p, c: jf.STATES.get(known(p, "state") or "", known(p, "state"))),
    (r"\b(street )?address\b", lambda p, c: known(p, "address")),
    (r"\b(zip|postal) ?code\b", lambda p, c: known(p, "zip")),
    (r"linkedin", lambda p, c: known(p, "linkedin")),
    (r"github", lambda p, c: known(p, "github")),
    (r"\b(website|portfolio|personal site|blog)\b", lambda p, c: known(p, "website")),
    ## Work authorization: the legal ones. Sponsorship before authorization ("authorized ... without sponsorship")
    (r"sponsor", lambda p, c: sponsorship(p, c["q"])),
    (r"(legally |currently )?(authori[sz]ed|eligible|permitted) to work|authori[sz]ation to work",
     lambda p, c: yes_no(known(p, "authorized_to_work_in_us"))),
    ## Visa status: a citizen holds none (after sponsorship, which some of these questions also ask)
    (r"(?:^|\b)(?:are you|do you|currently)\b.*(?:\bf ?1\b|\bopt\b|nonimmigrant|visa holder|h ?1 ?b)\b(?!.*(?:expir|date|type|specify|which))",
     lambda p, c: NO if yes_no(known(p, "us_citizen")) == YES else None),
    (r"(over|at least) (the age of )?18|18 years (of age|old)", lambda p, c: yes_no(known(p, "over_18"))),
    (r"^(?!.*\bcountry\b).*(?:\b(u ?s|united states) citizen|citizenship)", lambda p, c: yes_no(known(p, "us_citizen"))),
    (r"clearance", lambda p, c: NO if (known(p, "security_clearance") or "").lower() in ("none", "no") else None),
    ## History and plans
    (r"(previously|ever|before) (been )?(work|employ)\w*|(worked|employed) (for|at|by) .* (before|previously)"
     r"|are you (a |an )?(current|former|previous) (or (former|previous) )?(\w+ )?employee",
     ## "Are you related to any current employee?" is about someone else: yours to answer
     lambda p, c: None if re.search(r"relat|family|friend|know|refer|\b(competitor|government|defense|public sector|agency|another|other)\b", c["q"]) else yes_no(known(p, "previously_worked_here"))),
    (r"relocat", lambda p, c: yes_no(known(p, "willing_to_relocate"))),
    (r"(open to|comfortable with|able to work) .*remote|remote work", lambda p, c: yes_no(known(p, "remote_ok"))),
    (r"(earliest|available|availability|when can you|desired) .*(start|begin)|^start date", lambda p, c: known(p, "earliest_start")),
    (r"how did you (first )?(hear|find|learn)|where did you (first )?(hear|find|see|learn)|^source\b|referral source",
     lambda p, c: known(p, "how_did_you_hear")),
    (r"salary|compensation|pay (expectation|range|requirement)|desired pay|expected pay",
     lambda p, c: salary_text(p, c["description"])),
    ## Education
    (r"highest (level of )?(education|degree)", lambda p, c: known(p, "highest_education")),
    (r"^(school|university|college|institution)|school name|university name|what (school|university|college)"
     r"|which (school|university|college)|(university|school|college) (are|do) you .*(enrolled|attend)"
     r"|enrolled (at|in)", lambda p, c: known(p, "school")),
    (r"\b(major|discipline|field of study|area of study)\b", lambda p, c: major(p)),
    (r"undergrad\w* (gpa|grade point)|(gpa|grade point) .*(undergrad|bachelor)", lambda p, c: known(p, "undergrad_gpa")),
    (r"\bgpa\b|grade point", lambda p, c: known(p, "gpa")),
    (r"graduat\w* (year|date)|(year|date) of graduation|when (will|did|do) you (expect to )?graduate|expected graduation"
     r"|expect to graduate",
     lambda p, c: known(p, "graduation")),
    (r"^degree\b", lambda p, c: known(p, "degree")),
    ## Voluntary self-identification: the profile's choice, "Decline to answer" unless changed
    (r"\bgender\b|\bsex\b", lambda p, c: known(p, "gender")),
    (r"hispanic|latino", lambda p, c: known(p, "race_ethnicity")),
    (r"\brace\b|ethnic", lambda p, c: known(p, "race_ethnicity")),
    (r"veteran", lambda p, c: known(p, "veteran_status")),
    (r"disabilit", lambda p, c: known(p, "disability_status")),
]
RULES = [(re.compile(pattern), fn) for pattern, fn in RULES]


def sponsorship(profile: dict, q: str) -> str | None:
    now, future = yes_no(known(profile, "need_sponsorship_now")), yes_no(known(profile, "need_sponsorship_future"))
    if "future" in q or "will you" in q:
        if now is None or future is None:
            return None
        return YES if YES in (now, future) else NO
    return now


def pick_option(answer: str, options: list[str]) -> str | None:
    """The option that says the answer: exact, then starts with it, then contains it as a word. "Decline to
    answer" matches whichever option declines ("I don't wish to answer", "Decline to self-identify")."""
    number = re.fullmatch(r"\d+(\.\d+)?", (answer or "").strip())
    if number:
        x = float(answer)
        for o in options:
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|\u2013|to)\s*(\d+(?:\.\d+)?)", o)
            if m and float(m.group(1)) <= x <= float(m.group(2)):
                return o
            m = re.search(r"(\d+(?:\.\d+)?)\s*\+|(?:above|over|at least)\s*(\d+(?:\.\d+)?)", o, re.I)
            if m and x >= float(m.group(1) or m.group(2)):
                return o
    clean = [(o, norm(o)) for o in options if norm(o) and not re.fullmatch(r"select|select\s*\.*|choose|please select|--+", norm(o))]
    a = norm(answer)
    if DECLINE.search(answer):
        return next((o for o, _ in clean if DECLINE.search(o)), None)
    for test in (lambda n: n == a, lambda n: n.startswith(a + " ") or n.startswith(a),
                 lambda n: re.search(rf"\b{re.escape(a)}\b", n)):
        hits = [o for o, n in clean if test(n)]
        if len(hits) == 1:
            return hits[0]
    return None


def answer_field(field: dict, profile: dict, saved: dict, description: str = "") -> dict:
    key, label, kind = field.get("key"), field.get("label") or "", field.get("kind") or "text"
    q = norm(label)
    out = {"key": key, "value": None, "why": ""}
    if kind == "file":
        if re.search(r"resume|\bcv\b|curriculum", q) or (not q and field.get("required")):
            out.update(value="resume", why="your resume for this job")
        else:
            out["why"] = "not your resume (cover letter or other file): left empty"
        return out
    if ATTESTATION.search(label) and kind in ("checkbox", "radio", "select", "combobox", "text"):
        out["why"] = "a statement you agree to: yours to tick"
        return out
    if not q:
        out["why"] = "no question text"
        return out

    value, source = saved.get(q), "your earlier answer"
    if value is None:
        for pattern, fn in RULES:
            if pattern.search(q):
                value, source = fn(profile, {"q": q, "description": description}), "your profile"
                break
    if value is None:
        out["why"] = "not in your profile: you answer it" if field.get("required") else "optional, not in your profile"
        return out
    options = field.get("options") or []
    if kind in ("select", "radio", "checkbox") and options:
        choice = pick_option(value, options)
        if choice is None:
            out["why"] = f"your answer \"{value}\" isn't one of the choices: you pick"
            return out
        value = choice
    out.update(value=value, why=source)
    return out


def answer_form(fields: list[dict], profile: dict, description: str = "", saved: dict | None = None) -> list[dict]:
    saved = load_answers() if saved is None else saved
    return [answer_field(f, profile, saved, description) for f in fields]
