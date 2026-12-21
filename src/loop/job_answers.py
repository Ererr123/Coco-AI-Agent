"""
What to put in each field of a job application (docs/phase-11-job-applications.md, step 4).

The Chrome extension reads the form's fields (label, kind, options) and asks job_apply_server.py; this decides
each answer from job_data/profile.md, the answers you gave before (job_data/answers.md), and the job's
description (for the pay range). A field it can't answer from those comes back empty with a reason: it is
never guessed. Two things are yours to allow in profile.md: `attest_standard: yes` lets the standard statements
be ticked (the info is accurate; you've read the privacy policy or terms), `consent_background_check: yes` lets a
background or drug check consent be ticked, and written questions ("Why do you want
to work here?") are marked `write` so the server can have them drafted from your resume (job_writer.py).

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
ATTESTATION = re.compile(r"\b(acknowledg|certif|attest|agree|consent|i have read|i understand|accurate|true and complete|lie detector"
                         r"|privacy (policy|notice)|terms)\w*", re.IGNORECASE)
## The statements you allowed with `attest_standard: yes`: the application is accurate, you've read the
## privacy policy / notice / terms. Anything else that asks you to agree (a background or drug check, arbitration,
## a non-compete, texts or calls, a signature) stays yours.
STANDARD_ATTEST = re.compile(r"accurate|true(,)? (and|&) (complete|correct)|truthful|certif\w* .*(information|answers|application)"
                             r"|privacy (policy|notice|statement)|data (privacy|protection|processing)|terms (of|and)|"
                             r"^i acknowledge$|^acknowledge(d)?$|have read and (understand|agree|acknowledge)"
                             r"|lie detector test", re.IGNORECASE)   ## The Massachusetts notice the law requires on every form
NOT_STANDARD = re.compile(r"background|drug|arbitrat|non.?compet|non.?solicit|text messag|\bsms\b|phone call|marketing"
                          r"|signature|\be-?sign|electronic(ally)? sign|sign (here|below)|type your (full )?name|relocat|employee of|felony|convict"
                          r"|promotional|jury|waiv\w*|confidential|\bnda\b|non.?disclosure"
                          r"|criminal|arrest|misdemeanor|offen[cs]e|pled guilty|plead guilty", re.IGNORECASE)
## A field that asks for your signature (also "type your full name to/as ..."): never typed for you, never remembered
SIGNATURE = re.compile(r"signature|\be[- ]?sign\w*|electronic(ally)? sign\w*|\bsign (here|below)\b"
                       r"|type (in )?your (full |legal )*name (to|as)\b|\bsign (your )?(full |legal )*name\b"
                       r"|type (in )?your (full |legal )*name (below|here)\b", re.IGNORECASE)
## Questions about a criminal record: the server keeps these away from Claude (the rules never answer them)
CRIMINAL = re.compile(r"felon|convict|criminal|arrest|misdemeanor|offen[cs]e|pled guilty|plead guilty", re.IGNORECASE)
## "not", "never", "no longer", "isn't": a question that flips the meaning of the standing yes/no answers
NEGATION = re.compile(r"\b(not|never|no longer)\b|n['\u2019]t\b", re.IGNORECASE)
## Countries other than the US: a work-authorization answer in the profile is about the US only
OTHER_COUNTRY = re.compile(r"\b(canada|canadian|mexico|mexican|uk|u k|united kingdom|britain|england|scotland|ireland|europe|european|eu|"
                           r"germany|france|spain|italy|netherlands|poland|india|china|japan|korea|singapore|australia|new zealand|"
                           r"brazil|argentina|colombia|israel|uae|emirates|philippines|pakistan|nigeria|south africa|switzerland|"
                           r"sweden|norway|denmark|portugal|romania|ukraine|turkey|vietnam|taiwan|hong kong)\b", re.IGNORECASE)
## Consent to a background or drug check: ticked when you allow it with `consent_background_check: yes`,
## but only if the box agrees to nothing else on the NOT_STANDARD list (arbitration, texts, a signature...)
BACKGROUND_CONSENT = re.compile(r"background (check|screen\w*|investigation|report)|drug (test\w*|screen\w*)|consumer report", re.IGNORECASE)
AGREE = re.compile(r"^(yes|i agree|agree|i acknowledge|acknowledge(d)?|i accept|accept|i certify|i do|i have read)\b", re.IGNORECASE)
## Questions that want a few sentences, not a fact: drafted from your resume if you allow it (job_writer.py)
WRITTEN = re.compile(r"\bwhy\b|tell us|describe|explain|share (a|an|about|with)|what (excites|interests|draws|attracts|motivates)"
                     r"|cover letter|project you|proud of|example of|walk us through|in (a few|\d+) (sentences|words)", re.IGNORECASE)
DECLINE = re.compile(r"decline|don.?t wish|do not wish|prefer not|not to (self[- ]?)?identify|choose not|rather not"
                     r"|not to answer|not specified", re.IGNORECASE)
YES, NO = "Yes", "No"
## Questions about you that use agreement words ("Are you subject to a non-compete agreement?", "I'd like to receive
## texts"): asked before the statements, so they get your standing answer instead of "yours to tick"
OPT_IN = re.compile(r"\b(receive|get|sign up for|subscribe to|opt.?in to)\b.*\b(text|sms|updates|newsletter|marketing"
                    r"|promotional|news|job alerts|communications|emails?)\b|\bopt.?in\b", re.IGNORECASE)
AGREEMENT = re.compile(r"non.?compet|non.?solicit|restrictive covenant|(subject to|bound by|party to|have) (any |an? )?"
                       r"(existing |current |prior )?(\w+ )?(agreement|contract|obligation)s?\b.*(employer|compan|prohibit|restrict|limit)", re.IGNORECASE)
APPLIED_BEFORE = re.compile(r"\b(have you|did you)\b.*\b(applied|submitted an application)\b|previously applied|prior application", re.IGNORECASE)
QUESTION = re.compile(r"^\s*(are|do|did|have|has|were|is|will|would you)\b|\?\s*\*?\s*$", re.IGNORECASE)


def norm(label: str) -> str:
    """A question's wording without the decoration forms add: asterisks, "(required)", spacing, case."""
    label = re.sub(r"[*✱]|\(required\)|\(optional\)", " ", label or "", flags=re.IGNORECASE)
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


def remember(label: str, value: str, path: Path = ANSWERS, note: str = "") -> bool:
    """Saves an answer to a new question, for the next form that asks it. Not attestations. note goes on a comment
    line above it (who decided it and why, when Claude did)."""
    label, value = " ".join((label or "").split()), " ".join((value or "").split())
    if not label or not value or ATTESTATION.search(label) or SIGNATURE.search(label) or "=>" in label:
        return False
    if norm(label) in load_answers(path):
        return False
    if not path.exists():
        path.write_text("# Answers you gave to application questions, reused when a form asks the same thing.\n"
                        "# One `question => answer` per line; edit or delete freely.\n", encoding="utf-8")
    with path.open("a", encoding="utf-8") as f:
        if path.stat().st_size and not path.read_text(encoding="utf-8").endswith("\n"):
            f.write("\n")   ## A hand-edited file may end without a newline
        if note:
            f.write(f"# {' '.join(note.split())}\n")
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


def grad_part(profile: dict, part: str, key: str = "graduation") -> str | None:
    """"May" or "2027" from graduation: May 2027 (or another date: education_start). A date with only a year
    ("2025") gives its year, and no month: that one is yours."""
    m = re.fullmatch(r"(?:([A-Za-z]+)\.?\s+)?(\d{4})", known(profile, key) or "")
    return (m.group(1) if part == "month" else m.group(2)) if m else None


def previously_worked_here(profile: dict, c: dict) -> str | None:
    ## "Are you related to any current employee?" is about someone else, "worked for a competitor / a startup": yours to answer
    if re.search(r"relat|family|friend|know|refer|\b(competitor|government|defense|public sector|agency|another|other)\b"
                 r"|\b(for|at|by) (a|an|any) ", c["q"]):
        return None
    return yes_no(known(profile, "previously_worked_here"))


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
    ## A phone number field: not "Phone type", "Phone country code", or "experience with mobile development"
    (r"^(?!.*\b(type|country|code|ext|extension|experience|develop\w*|apps?|devices?|os|do you|are you|have you|will you)\b)"
     r"(?:\w+ ){0,4}(phone|mobile|cell|telephone)\b(?: \w+){0,3}$", lambda p, c: known(p, "phone")),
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
     lambda p, c: None if OTHER_COUNTRY.search(c["q"]) else yes_no(known(p, "authorized_to_work_in_us"))),
    ## Visa status: a citizen holds none (after sponsorship, which some of these questions also ask)
    (r"(?:^|\b)(?:are you|do you|currently)\b.*(?:\bf ?1\b|\bopt\b|nonimmigrant|visa holder|h ?1 ?b)\b(?!.*(?:expir|date|type|specify|which))",
     lambda p, c: NO if yes_no(known(p, "us_citizen")) == YES else None),
    (r"(over|at least) (the age of )?18|18 years (of age|old)", lambda p, c: yes_no(known(p, "over_18"))),
    (r"^(?!.*\bcountry\b).*(?:\b(u ?s|united states) citizen|citizenship)",
     ## Only a yes/no question gets yes/no: a free text "Citizenship" field wants a country
     lambda p, c: yes_no(known(p, "us_citizen")) if re.match(r"(are|is|do|does|have|were|can|will) ", c["q"]) else None),
    ## Holding a clearance now, not being able or willing to get one
    (r"^(?!.*\b(obtain|get|willing|able|eligible|ability|apply|undergo|qualify)\b)(?:.*\b(hold|possess|active|current|currently)\b.*clearance"
     r"|.*clearance.*\b(active|current)\b|.*\bhave (a|an|any) (\w+ ){0,2}clearance)",
     lambda p, c: NO if (known(p, "security_clearance") or "").lower() in ("none", "no") else None),
    ## Standing answers from profile.md. Before the history rules: "related to ... a current
    ## employee" mentions employees too
    (r"\brelat(ed|ive|ives)\b.*\b(employ|work|staff)|close (personal )?relationship|family member\w* .*(employ|work)",
     lambda p, c: yes_no(known(p, "related_to_employee"))),
    ## Only willingness wording: "Have you ever failed a drug test?" is a different question
    (r"^(?=.*\b(willing|submit|undergo|consent|able to pass|comfortable|okay|ok|agree|authori[sz]e)\b)(?=.*(drug (test|screen)|background (check|screen|investigation)))",
     lambda p, c: yes_no(known(p, "drug_test_ok"))),
    (r"^(?!.*\b(commute|currently|located|live|reside|interview\w*)\b).*\b(on ?site|in ?office|in the office|in person)\b"
     r".*\b(work\w*|role|position|job|requirement\w*|days?|full ?time|hybrid|schedule)\b"
     r"|^(?!.*\b(commute|currently|located|live|reside|interview\w*)\b).*\b(work\w*|role|position|job|requirement\w*|days?|full ?time|hybrid|schedule)\b.*\b(on ?site|in ?office|in the office|in person)\b",
     lambda p, c: yes_no(known(p, "onsite_ok"))),
    (r"\b(vehicle|own (a )?car|access to a car)\b", lambda p, c: yes_no(known(p, "has_vehicle"))),
    (r"^(?!.*interview)(?:.*\b(ability|abilit|willing\w*|able|open|comfortable|availab\w*) to travel|.*travel (requirement|percentage|percent|availability)"
     r"|.*\b(percent\w*|how much|how often)\b.*\btravel)", lambda p, c: known(p, "travel")),   ## "Up to 25%": a list's own wording is picked by Claude
    ## History and plans
    (r"(previously|ever|before) (been )?(work|employ)\w* (for|at|by|here|with (us|the company|this company))\b"
     r"|(worked|employed) (for|at|by) .* (before|previously)|\b(worked|been employed) (here|for us|with us)\b"
     r"|are you (a |an )?(current|former|previous) (or (former|previous) )?(\w+ )?employee", previously_worked_here),
    ## "Are you an employee of Flutter or a Flutter brand?", "Are you currently employed by PokerStars?": a named
    ## company, not "are you currently employed?" (whether you have a job now, which stays yours)
    (r"(are|were) you (currently |now |ever )?(an? )?(current |former )?(employee|employed|contractor|intern)\w* (of|by|at|with|for) \w"
     r"|have you (ever )?been (an? )?(employee|employed|contractor|intern)\w* (of|by|at|with|for) \w", previously_worked_here),
    (r"relocat", lambda p, c: yes_no(known(p, "willing_to_relocate"))),
    ## "Are you open to working out of the Pittsburgh office?": a place you'd move to (willing_to_relocate). Not
    ## "can you currently commute" or "are you located within 120 miles": those are facts about where you live now
    (r"^(?!.*\b(full ?time|hybrid|\d+ days|days? (a|per) week|every day|daily|in.?person)\b)"
     r".*(open|willing|able) to (work|working|be based|being based) (out of|in|from|at) (the |our |one of our )?.*\b(office|offices|location|locations|site|hq|headquarters)\b",
     lambda p, c: yes_no(known(p, "willing_to_relocate"))),
    (r"^(?!.*\b(experience|experienced|background|skills?|years|require\w*|need|only|exclusively|fully)\b)(?:.*(open to|comfortable with|able to work) .*remote|.*remote work)", lambda p, c: yes_no(known(p, "remote_ok"))),
    (r"(earliest|available|availability|when can you|desired) .*(start|begin)|^start date", lambda p, c: known(p, "earliest_start")),
    (r"how did you (first )?(hear|find|learn)|where did you (first )?(hear|find|see|learn)|^source\b|referral source",
     lambda p, c: known(p, "how_did_you_hear")),
    ## "If referred by an employee, who referred you?": Coco finds the jobs herself, so nobody did (referred_by: a name)
    (r"who referred you|referr(er|al)( s)? (full )?name|name of (the )?(employee|person|individual) who referred",
     lambda p, c: known(p, "referred_by") or "N/A"),
    (r"^(?!.*\b(current|currently|previous|last|present|prior)\b).*(salary|compensation|pay (expectation|range|requirement)|desired pay|expected pay)",
     lambda p, c: salary_text(p, c["description"])),
    ## Education
    (r"highest (level of )?(education|degree)", lambda p, c: known(p, "highest_education")),
    ## "If you selected "other" above, please write your school below": the follow-up to a school list without yours
    (r"\bother\b.*\b(write|enter|type|list|specify|name)\b.*\b(school|university|college|institution)\b", lambda p, c: known(p, "school")),
    (r"^(school|university|college|institution)|school name|university name|what (school|university|college)"
     r"|which (school|university|college)|(university|school|college) (are|do) you .*(enrolled|attend)"
     r"|enrolled (at|in)", lambda p, c: known(p, "school")),
    (r"\b(major|discipline|field of study|area of study)\b", lambda p, c: major(p)),
    (r"undergrad\w* (gpa|grade point)|(gpa|grade point) .*(undergrad|bachelor)", lambda p, c: known(p, "undergrad_gpa")),
    (r"\bgpa\b|grade point", lambda p, c: known(p, "gpa")),
    ## Greenhouse's education block ("End date month", marked "Education" by the extension): your graduation
    (r"^education (end|graduation) date month|^education end month", lambda p, c: grad_part(p, "month")),
    (r"^education (end|graduation) date year|^education end year", lambda p, c: grad_part(p, "year")),
    (r"^education start (date )?month", lambda p, c: grad_part(p, "month", "education_start")),
    (r"^education start (date )?year", lambda p, c: grad_part(p, "year", "education_start")),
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
    if OTHER_COUNTRY.search(q):   ## The profile's answers are about the US
        return None
    now, future = yes_no(known(profile, "need_sponsorship_now")), yes_no(known(profile, "need_sponsorship_future"))
    ## "Authorized to work ... without sponsorship" asks about authorization, not whether you need sponsorship
    if (re.search(r"(authori[sz]ed|eligible|permitted|able|allowed) to work|can you (legally )?work", q)
            and re.search(r"without (\w+ ){0,2}sponsor|(not|n t) (need|require) (\w+ ){0,2}sponsor|no (\w+ )?sponsor", q)):
        return yes_no(known(profile, "authorized_to_work_in_us"))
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
        for o in options:   ## A range that holds the number wins over any "N+"
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|\u2013|to)\s*(\d+(?:\.\d+)?)", o)
            if m and float(m.group(1)) <= x <= float(m.group(2)):
                return o
        met = []   ## Several "N+" the number satisfies: the highest one is the closest fit
        for o in options:
            m = re.search(r"(\d+(?:\.\d+)?)\s*\+|(?:above|over|at least)\s*(\d+(?:\.\d+)?)", o, re.IGNORECASE)
            if m and x >= float(m.group(1) or m.group(2)):
                met.append((float(m.group(1) or m.group(2)), o))
        if met:
            return max(met, key=lambda t: t[0])[1]
    clean = [(o, norm(o)) for o in options if norm(o) and not re.fullmatch(r"select|select\s*\.*|choose|please select|--+", norm(o))]
    a = norm(answer)
    if DECLINE.search(answer):
        return next((o for o, _ in clean if DECLINE.search(o)), None)
    for test in (lambda n: n == a, lambda n: n.startswith(a + " "),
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
        ## A required upload that isn't another kind of file is the resume ("or drag and drop here")
        other = re.search(r"cover|letter|transcript|portfolio|writing|sample|reference|certificat|photo", q)
        if re.search(r"resume|\bcv\b|curriculum", q) or (field.get("required") and not other):
            out.update(value="resume", why="your resume for this job")
        else:
            out["why"] = "not your resume (cover letter or other file): left empty"
        return out
    if SIGNATURE.search(label):
        out["why"] = "a signature: yours"
        return out
    personal = personal_answer(label, kind, profile, field.get("options") or [])
    if personal:
        out.update(personal)
        return out
    if ATTESTATION.search(label) and kind in ("checkbox", "radio", "select", "combobox", "text"):
        if (yes_no(known(profile, "attest_standard")) == YES and kind != "text"
                and STANDARD_ATTEST.search(label) and not NOT_STANDARD.search(label)):
            choice = agree_option(field.get("options") or [], kind, label)
            if choice:
                out.update(value=choice, why="a standard statement you allowed (attest_standard)")
                return out
        if (yes_no(known(profile, "consent_background_check")) == YES and kind != "text"
                and BACKGROUND_CONSENT.search(label)
                and not NOT_STANDARD.search(BACKGROUND_CONSENT.sub(" ", label).replace("background", " ").replace("drug", " "))):
            choice = agree_option(field.get("options") or [], kind, label)
            if choice:
                out.update(value=choice, why="a background/drug check consent you allowed (consent_background_check)")
                return out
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
                if value in (YES, NO) and is_written(field):
                    value = None   ## A written question never gets a bare yes/no
                break
    if value is None:
        if field.get("required") and is_written(field):
            out.update(why="a written question", write=True)
            return out
        out["why"] = "not in your profile: you answer it" if field.get("required") else "optional, not in your profile"
        return out
    options = field.get("options") or []
    if kind in ("select", "radio", "checkbox", "combobox") and options:   ## A dropdown whose choices were read
        choice = pick_option(value, options)
        if choice is None:
            out["why"] = f"your answer \"{value}\" isn't one of the choices: you pick"
            return out
        value = choice
    out.update(value=value, why=source)
    return out


def personal_answer(label: str, kind: str, profile: dict, options: list[str] | None = None) -> dict | None:
    """Your standing answers to questions about you that read like statements (2026-12-16): you're bound by no
    agreement with an employer, you don't opt in to texts or marketing, and you applied before only if her log says
    so (applied_here, filled in by the server for this company). An opt-in box is left unticked."""
    if kind == "file":
        return None
    if options and (where := residence_choice(options, profile)):
        return where
    result = _personal(label, kind, profile)
    if result and result["value"] and kind in ("select", "radio", "checkbox", "combobox") and options:
        choice = pick_option(result["value"], options)
        return {**result, "value": choice} if choice else None
    return result


NOT_RESIDENT = re.compile(r"\b(?:do not|don.?t|not a|am not a)\s+(?:reside|live|resident)\w*\s+(?:in|of)\s+(?:the state of\s+)?"
                          r"([A-Z][a-z]+(?: [A-Z][a-z]+)?)")


def residence_choice(options: list[str], profile: dict) -> dict | None:
    """A choice between "I reside in <state> and acknowledge ..." and "I don't reside in <state>" (the Massachusetts
    lie detector notice, 2026-12-17): a fact about where you live, from `state` in profile.md. Living there, the
    answer is an acknowledgment you sign, so it stays yours."""
    for o in options:
        m = NOT_RESIDENT.search(o.replace("\u2019", "'"))
        if m:
            home = jf.STATES.get((known(profile, "state") or "").strip().upper(), (known(profile, "state") or "").strip())
            if home and home.lower() != m.group(1).lower():
                return {"value": o, "why": f"you live in {home}, not {m.group(1)} (state in profile.md)"}
            return None
    return None


def _personal(label: str, kind: str, profile: dict) -> dict | None:
    if OPT_IN.search(label):
        if yes_no(known(profile, "opt_in_updates")) != NO:
            return None
        if kind == "checkbox":
            return {"value": None, "why": "an opt-in you don't want (opt_in_updates: No): left unticked"}
        return {"value": NO, "why": "you don't opt in (opt_in_updates)"}
    if QUESTION.search(label) and AGREEMENT.search(label) and kind != "checkbox" and not NEGATION.search(label):
        value = yes_no(known(profile, "bound_by_agreement"))
        return {"value": value, "why": "your standing answer (bound_by_agreement)"} if value else None
    if QUESTION.search(label) and APPLIED_BEFORE.search(label) and kind != "checkbox" and not NEGATION.search(label):
        value = yes_no(known(profile, "applied_here"))
        return {"value": value, "why": "from her log of your applications"} if value else None
    return None


def is_written(field: dict) -> bool:
    """A question that wants a few sentences of your own (a textarea, or a text box asking why/describe/tell us),
    not a fact about you: those are never drafted."""
    kind, label = field.get("kind"), field.get("label") or ""
    return (kind == "textarea" or (kind == "text" and WRITTEN.search(label) is not None)) and not ATTESTATION.search(label)


def agree_option(options: list[str], kind: str, label: str) -> str | None:
    """How to say "I agree" to a statement: a lone checkbox is ticked (its own label), a choice picks the agreeing
    option ("Yes", "I acknowledge"), never one that says no."""
    if kind == "checkbox" and len(options) == 1:
        return None if re.search(r"\b(not|don.?t|disagree|decline|refuse)\b", options[0], re.IGNORECASE) else options[0]
    if kind == "combobox" and not options:   ## Its choices load as you type: "Yes" is typed and picked if it's there
        return YES
    hits = [o for o in options if AGREE.search(o.strip()) and not re.search(r"\b(not|don.?t|disagree|decline)\b", o, re.IGNORECASE)]
    return hits[0] if len(hits) == 1 else None


def answer_form(fields: list[dict], profile: dict, description: str = "", saved: dict | None = None) -> list[dict]:
    saved = load_answers() if saved is None else saved
    return [answer_field(f, profile, saved, description) for f in fields]
