"""
The link between Coco and the Chrome extension that fills job applications (docs/phase-11-job-applications.md, step 4).

The extension runs in your own Chrome. On an application page it reads the form's questions and asks this
server what to put in them, then fills the form. Then either you check it and press Submit, or, with
`auto_submit: yes` in profile.md (2026-12-16) and in a tab Coco opened, the extension submits it itself when
nothing required is left for you, and goes on to the next job within the limits. A form with questions only you can
answer goes on the "needs you" list instead. When the page confirms the application, it's logged. Coco's app starts
this server (window.py); nothing here runs in a browser.

    python job_apply_server.py          run it on its own (prints the key to paste into the extension's options once)

Only on 127.0.0.1, and every request needs the key: a web page can reach localhost too, so without the key any
site you visit could read your profile from here. No CORS headers either, so pages can't read the replies.

  GET  /next        the next job to apply to, within your limits (profile.md: max_per_day, min/max_minutes_between,
                    max_per_company_30_days), best fit first; or {"wait": why}
  POST /answers     {"url", "title", "fields": [...]} -> the answers (job_answers.py) and the resume file
  POST /submitted   {"url", "title", "typed": [{"label", "value"}]} -> logged in applications.csv; the answers you
                    typed to new questions are saved for next time (job_data/answers.md)
  POST /skip        {"url", "reason"} -> that job is marked skipped
  POST /stuck       {"url", "title", "left": [labels], "reason", "snapshot"} -> "needs you": not opened again on its
                    own, and you're told (on_needs_you); you answer its questions in Coco's Jobs panel (answer_question).
                    A stop that looks like her own bug, with a snapshot of the fields, goes to Claude first
                    (job_fixer.py, `fix_with_claude: yes`): fixed, the job goes back on the list (on_fixed) and the
                    next GET /next says {"reload": true} so the extension loads the fix; not fixed, it's yours

A question her rules can't answer goes to Claude first (job_resolver.py, `resolve_with_claude: yes`): if it follows
from what you've told her, Claude answers it and the answer is saved in answers.md for every later form.
  GET  /status      today's count and limits
"""
import argparse
import base64
import csv
import json
import math
import os
import random
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from concurrent.futures import ThreadPoolExecutor

import importlib

import job_answers as ja
import job_finder as jf
import job_fixer
import job_resolver
import job_writer

PORT = 8765
LOG_COLUMNS = ["time", "id", "company", "title", "url", "resume", "fit"]
NEEDS_YOU = "needs you"   ## A status in jobs.csv: a form only you can finish; the Jobs panel lists them
MANIFEST = Path(__file__).resolve().parent / "extension" / "manifest.json"


def extension_version() -> str:
    """The extension's version in the files on disk ("" if unreadable)."""
    try:
        return str(json.loads(MANIFEST.read_text(encoding="utf-8")).get("version", ""))
    except (OSError, ValueError):
        return ""


def url_key(url: str) -> str:
    """The same job page however it was reached: no fragment, trailing slash or /apply step. A job id in the
    query (Greenhouse embeds: ?gh_jid=123, ?token=123) stays: it is the only thing telling two jobs apart there."""
    u = urlparse(url or "")
    path = re.sub(r"/(apply|application)/?$", "", u.path.rstrip("/"))
    q = parse_qs(u.query)
    job_id = next((q[k][0] for k in ("gh_jid", "token", "jid", "job_id") if q.get(k)), "")
    return f"{u.netloc.lower()}{path}" + (f"?{job_id}" if job_id else "")


def manual_company(url: str) -> str:
    """The company in a "manual:Company:Title" url (an application sent off her list); "" for anything else."""
    parts = (url or "").split(":", 2)
    return parts[1].strip() if len(parts) > 1 and parts[0] == "manual" else ""


def num(p: dict, key: str, default: float, cast=int):
    """A number from profile.md; the default when it's missing, "?" or not a number."""
    try:
        return cast(float(str(p.get(key) or "").strip()))
    except (ValueError, OverflowError):
        return default


def flag(p: dict, key: str) -> bool:
    return ja.yes_no(ja.known(p, key)) == ja.YES


_LOCKS: dict[str, threading.Lock] = {}   ## One per data folder: the app and its server each make a Desk on the same files
LOCK_TIMEOUT_S = 30


class DeskLock:
    """The in-process lock plus a lock file in the data folder, so the app, its job server and the MCP jobs server
    (separate processes) don't read-modify-write the same CSV/JSON/markdown at once."""

    def __init__(self, thread_lock: threading.Lock, path: Path, timeout: float = LOCK_TIMEOUT_S):
        self.thread_lock, self.path, self.timeout, self.fh = thread_lock, path, timeout, None

    def __enter__(self):
        if not self.thread_lock.acquire(timeout=self.timeout):
            raise TimeoutError("job data is busy (another thread holds the lock)")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.fh = open(self.path, "a+b")
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    self._try()
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise TimeoutError("job data is busy (another process holds the lock file)") from None
                    time.sleep(0.05)
        except BaseException:
            if self.fh:
                self.fh.close()
                self.fh = None
            self.thread_lock.release()
            raise
        return self

    def _try(self) -> None:
        self.fh.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def __exit__(self, *exc):
        try:
            self.fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self.fh.close()
            self.fh = None
            self.thread_lock.release()


class Desk:
    """The job queue, the application log and your answers, under one data folder (job_data/ normally)."""

    def __init__(self, data: Path, write=job_writer.draft, resolve=job_resolver.resolve, on_needs_you=None,
                 on_fixed=None, on_applied=None):
        self.data = data
        ## The server answers on several threads, and Coco's window makes its own Desk: the CSVs aren't safe to share
        thread_lock = _LOCKS.setdefault(str(Path(data).resolve()).lower(), threading.Lock())
        self._thread_lock = thread_lock
        self.write = write             ## Drafts written questions (job_writer.draft; tests pass a stub)
        self.resolve = resolve         ## Claude's call on a question the rules can't answer (job_resolver.resolve)
        self.on_needs_you = on_needs_you   ## Tells you a job needs you (Coco's app passes one); (row, questions)
        self.on_fixed = on_fixed           ## Tells you Claude fixed what stopped her on a job; (row, result)
        self.on_applied = on_applied       ## Tells you an application went through; (company, title, sent today)
        self.fixer = None                  ## job_fixer.Fixer, when the server runs (serve_in_background)
        self.reload_extension = False      ## A fix to the extension landed: the next GET /next tells it to reload
        self.told_reload: set[str] = set()   ## Versions already told to reload (once each: no reload loop)
        self.pending: dict[str, list[dict]] = {}   ## url_key -> the questions and what was filled, for the sent record

    @property
    def lock(self) -> DeskLock:
        """A fresh context manager each time: `with self.lock:`"""
        return DeskLock(self._thread_lock, Path(self.data) / ".desk.lock")

    ## ---- files ----
    def profile(self) -> dict:
        return jf.load_profile(self.data / "profile.md")

    def queue(self) -> list[dict]:
        return jf.read_queue(self.data / "jobs.csv")

    def log(self) -> list[dict]:
        path = self.data / "applications.csv"
        if not path.exists():
            return []
        with path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        good = []
        for r in rows:   ## A row with no usable time (hand-edited) would break every count and the pacing
            try:
                datetime.fromisoformat(r["time"])
                good.append(r)
            except (KeyError, ValueError, TypeError):
                pass
        return good

    def find(self, url: str, queue: list[dict]) -> dict | None:
        key = url_key(url)
        hit = next((r for r in queue if url_key(r["url"]) == key), None)
        if hit:
            return hit
        ## A Greenhouse form embedded in a company's own careers page carries the job's number
        m = re.search(r"(?:gh_jid=|token=|/jobs/)(\d{6,})", url or "")
        if not m:
            return None
        exact = re.compile(rf"(?<!\d){m.group(1)}(?!\d)")
        return next((r for r in queue if exact.search(r["url"])), None)

    ## ---- what to do next ----
    def next_job(self, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        with self.lock:
            p, log, queue = self.profile(), self.log(), self.queue()
        times = [datetime.fromisoformat(r["time"]) for r in log]
        today = sum(t.date() == now.date() for t in times)
        cap = num(p, "max_per_day", 10)
        if today >= cap:
            return {"wait": f"{today} applications today: that's your daily limit ({cap}). More tomorrow."}
        if times:
            gap = self.gap_after(max(times), p)
            if now - max(times) < gap:
                left = math.ceil((gap - (now - max(times))).total_seconds() / 60)
                return {"wait": f"Next one in {left} minute(s): applications are spaced out (your pacing in profile.md)."}
        per_company = num(p, "max_per_company_30_days", 2)
        recent = [r["company"].lower() for r, t in zip(log, times) if now - t < timedelta(days=30)]
        min_fit = num(p, "min_fit", 7, float)
        ready = [r for r in queue if r["status"] == "ready" and r["ats"] in jf.FILLABLE
                 and jf.weighted_fit(r, p) >= min_fit and recent.count(r["company"].lower()) < per_company]
        if not ready:
            return {"wait": "No ready jobs the extension can fill right now. Coco finds more each day."}
        job = max(ready, key=lambda r: (jf.weighted_fit(r, p), r.get("posted", "")))   ## Favored places first
        return {"job": {k: job[k] for k in ("id", "company", "title", "url", "fit", "resume", "note")},
                "today": today, "cap": cap}

    @staticmethod
    def gap_after(last: datetime, p: dict) -> timedelta:
        """The wait after an application: a random time between min_minutes_between and max_minutes_between
        (you, 2026-12-16: 1 to 5). Seeded by that application's time, so every check agrees on the same wait."""
        low = num(p, "min_minutes_between", 4, float)
        high = max(low, num(p, "max_minutes_between", low, float))
        return timedelta(minutes=random.Random(last.isoformat()).uniform(low, high))

    ## ---- filling ----
    def answers(self, url: str, title: str, fields: list[dict]) -> dict:
        with self.lock:
            p = self.profile()
            row = self.find(url, self.queue())
            saved = ja.load_answers(self.data / "answers.md")
            if row:   ## "Have you applied here before?": from her log (applications you logged by hand count too)
                applied = any(r["company"].lower() == row["company"].lower() for r in self.log())
                p["applied_here"] = ja.YES if applied else ja.NO
        kind = row["resume"] if row else jf.pick_resume(title or "")
        desc_path = self.data / "descriptions" / f"{row['id']}.txt" if row else None
        description = desc_path.read_text(encoding="utf-8") if desc_path and desc_path.exists() else ""
        resume_path = self.data / p.get(f"resume_{kind}", "")
        resume = None
        if p.get(f"resume_{kind}") and resume_path.is_file():
            resume = {"name": resume_path.name, "type": "application/pdf",
                      "data": base64.b64encode(resume_path.read_bytes()).decode()}
        answers = ja.answer_form(fields, p, description, saved)
        wants = [a for a in answers if a.get("write")]
        if wants and flag(p, "draft_written"):
            text = job_writer.resume_text(p, kind, self.data)
            labels = {f.get("key"): f.get("label", "") for f in fields}
            for a in wants:
                drafted = self.write(labels.get(a["key"], ""), row["company"] if row else "", row["title"] if row else title,
                                     description, text)
                if drafted:
                    a.update(value=drafted, why="drafted by Claude from your resume", drafted=True)
                else:
                    a["why"] = "a written question your resume can't answer: you write it"
        by_key = {f.get("key"): f for f in fields}
        if flag(p, "resolve_with_claude"):
            self.decide(answers, by_key, p, kind, row, title)
        with self.lock:
            self.pending[url_key(url)] = [{"label": by_key.get(a["key"], {}).get("label", ""), "value": a.get("value"),
                                           "why": a.get("why", ""), "kind": by_key.get(a["key"], {}).get("kind", ""),
                                           "options": by_key.get(a["key"], {}).get("options") or []} for a in answers]
        return {"job": ({k: row[k] for k in ("id", "company", "title", "fit", "status")} if row else None),
                "resume_kind": kind, "resume": resume, "answers": answers,
                "auto_submit": flag(p, "auto_submit")}

    def decide(self, answers: list[dict], by_key: dict, profile: dict, kind: str, row: dict | None, title: str) -> None:
        """Required questions the rules left empty (not statements, not written ones, not uploads) go to Claude.
        What it decides is filled in and saved for next time; the rest stays yours."""
        asks = [a for a in answers if a.get("value") is None and not a.get("write")
                and by_key.get(a["key"], {}).get("required") and by_key.get(a["key"], {}).get("kind") != "file"
                and not ja.ATTESTATION.search(by_key.get(a["key"], {}).get("label", ""))
                and not any(rx and rx.search(by_key.get(a["key"], {}).get("label", ""))
                            for rx in (getattr(ja, "CRIMINAL", None), getattr(ja, "SIGNATURE", None)))]
        if not asks:
            return
        company, job_title = (row["company"], row["title"]) if row else ("", title)

        def one(a):
            f = by_key[a["key"]]
            try:
                got = self.resolve(f.get("label", ""), f.get("kind", ""), f.get("options") or [], self.data, profile,
                                   kind, company, job_title)
            except Exception as e:   ## One question failing shouldn't fail the whole form
                got = {"decided": False, "reason": f"couldn't ask Claude ({type(e).__name__})"}
            return a, f, got
        with ThreadPoolExecutor(max_workers=4) as pool:
            for a, f, got in pool.map(one, asks):
                if not got.get("decided"):
                    a["why"] = f"yours: {got.get('reason') or 'not in what you have told her'}"
                    continue
                a.update(value=got["answer"], why=f"decided by Claude: {got.get('reason', '')}", decided=True)
                with self.lock:
                    ja.remember(f.get("label", ""), got["answer"], self.data / "answers.md",
                                note=f"Claude decided ({datetime.now():%Y-%m-%d}): {got.get('reason', '')}")

    ## ---- after you press Submit ----
    def submitted(self, url: str, title: str, typed: list[dict], now: datetime | None = None) -> dict:
        now = now or datetime.now()
        with self.lock:
            queue = self.queue()
            row = self.find(url, queue)
            if row:
                if row["status"] == "applied":
                    return {"logged": False, "why": "already logged"}
                row["status"], row["note"] = "applied", f"applied {now:%Y-%m-%d %H:%M}"
                jf.write_queue(self.data / "jobs.csv", queue)
                self.drop_questions(row["id"])
            else:   ## Not on her list ("manual:company:title"): once a day per page, and it needs a company
                if (url or "").startswith("manual::"):
                    return {"logged": False, "why": "no company"}
                if any(r["url"] == url and r["time"][:10] == f"{now:%Y-%m-%d}" for r in self.log()):
                    return {"logged": False, "why": "already logged"}
            path = self.data / "applications.csv"
            new = not path.exists()
            with path.open("a", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=LOG_COLUMNS)
                if new:
                    w.writeheader()
                w.writerow({"time": now.isoformat(timespec="seconds"), "id": row["id"] if row else "",
                            "company": row["company"] if row else manual_company(url), "title": row["title"] if row else title,
                            "url": url, "resume": row["resume"] if row else "", "fit": row["fit"] if row else ""})
            kinds = {f["label"]: f["kind"] for f in self.pending.get(url_key(url), [])}
            ## Written answers are for this company only; saved ones would win over a fresh draft at the next one
            saved = [t["label"] for t in typed or []
                     if len(str(t.get("value", ""))) <= 200
                     and not ja.is_written({"label": t.get("label", ""), "kind": kinds.get(t.get("label", ""), "text")})
                     and ja.remember(t.get("label", ""), t.get("value", ""), self.data / "answers.md")]
            self.record(url, title, row, typed or [], now)
        if self.on_applied:
            try:
                today = sum(r["time"][:10] == f"{now:%Y-%m-%d}" for r in self.log())
                self.on_applied(row["company"] if row else manual_company(url), row["title"] if row else title, today)
            except Exception:
                pass
        return {"logged": True, "known_job": bool(row), "remembered": saved}

    def record(self, url: str, title: str, row: dict | None, typed: list[dict], now: datetime) -> None:
        """What was sent, question by question (job_data/sent/), so you know what you told them before an interview."""
        filled = self.pending.pop(url_key(url), [])
        if not filled and not typed:
            return
        yours = {t.get("label", ""): t.get("value", "") for t in typed}
        who = f"{row['company']}-{row['id']}" if row else f"job-{(title or url)[:40]}"
        name = re.sub(r"[^\w-]+", "-", f"{now:%Y-%m-%d}-{who}").strip("-")
        lines = [f"# {row['title'] if row else title} at {row['company'] if row else '?'}", "", f"Sent {now:%Y-%m-%d %H:%M}. {url}", ""]
        for f in filled:
            value = yours.get(f["label"]) or f["value"]
            if f["label"] and value not in (None, ""):
                lines += [f"**{f['label']}**", "", str(value), ""]
        folder = self.data / "sent"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.md").write_text("\n".join(lines), encoding="utf-8")

    def mark_applied(self, job_id: str, now: datetime | None = None) -> dict:
        """You applied some other way (Workday, the site itself): logged like any other application."""
        row = next((r for r in self.queue() if r["id"] == job_id), None)
        if not row:
            return {"logged": False, "why": "no such job"}
        return self.submitted(row["url"], row["title"], [], now)

    def drop_questions(self, job_id: str) -> None:
        """The job is done or skipped: its waiting questions go too. Call with the lock held."""
        waiting = self.questions()
        if waiting.pop(job_id, None) is not None:
            self.save_questions(waiting)

    def extension_outdated(self, version: str) -> bool:
        """Chrome keeps running an unpacked extension's old files until it's reloaded: a version (from GET /next)
        that isn't the one in extension/manifest.json is told to reload, once per version per run."""
        on_disk = extension_version()
        if not on_disk or version == on_disk or version in self.told_reload:
            return False
        self.told_reload.add(version)
        return True

    def stuck(self, url: str, title: str, left: list[str], reason: str, snapshot: dict | None = None) -> dict:
        """A form she couldn't finish on her own: kept for you, and not opened again by "next job". One that looks
        like her own bug goes to Claude first (job_fixer.py)."""
        p = self.profile()
        with self.lock:
            queue = self.queue()
            row = self.find(url, queue)
            if not row or row["status"] == "applied":
                return {"marked": False}
            if snapshot:   ## The page as she saw it when she stopped: what to look at if it happens again
                folder = self.data / "stuck"
                folder.mkdir(exist_ok=True)
                (folder / f"{row['id']}.json").write_text(json.dumps(
                    {"at": datetime.now().isoformat(timespec="seconds"), "url": url, "reason": reason, "left": left[:20],
                     "snapshot": snapshot}, indent=1), encoding="utf-8")
            to_claude = bool(snapshot and self.fixer and job_fixer.FIXABLE.search(reason)
                             and flag(p, "fix_with_claude") and self.fixer.can_take(row["id"]))
            what = "; ".join(l[:80] for l in left[:6])
            row["status"], row["note"] = NEEDS_YOU, (("Claude is looking at it: " if to_claude else "")
                                                     + f"{reason}{': ' + what if what else ''}")[:300]
            jf.write_queue(self.data / "jobs.csv", queue)
            filled = {q["label"]: q for q in self.pending.get(url_key(url), [])}
            questions = [{"label": l, "kind": filled.get(l, {}).get("kind", ""), "options": filled.get(l, {}).get("options", []),
                          "statement": bool(ja.ATTESTATION.search(l) or ja.SIGNATURE.search(l))} for l in left if l and not l.startswith("(")]
            waiting = self.questions()
            waiting[row["id"]] = {"company": row["company"], "title": row["title"], "reason": reason, "questions": questions}
            self.save_questions(waiting)
        if to_claude:   ## You hear when Claude is done: fixed (on_fixed), or not (on_needs_you, with what it found)
            self.fixer.submit({"job_id": row["id"], "company": row["company"], "title": row["title"], "url": url,
                               "reason": reason, "left": left[:20], "snapshot": snapshot}, p)
            return {"marked": True, "claude": True}
        if self.on_needs_you:
            try:
                self.on_needs_you(row, questions, reason)
            except Exception:
                pass
        return {"marked": True}

    def fix_done(self, issue: dict, result: dict) -> None:
        """Claude's look at a stop (job_fixer.Fixer calls this): fixed, the job goes back on the list; not, it's yours."""
        files = result.get("files") or []
        if any(f.startswith("src/loop/extension/") for f in files):
            self.reload_extension = True
        if "src/loop/job_answers.py" in files:
            importlib.reload(ja)   ## The new rules for every form from now on (the module is shared, so all see them)
        with self.lock:
            queue = self.queue()
            row = next((r for r in queue if r["id"] == issue["job_id"]), None)
            if not row or row["status"] != NEEDS_YOU:   ## You dealt with it in the meantime
                return
            waiting = self.questions()
            questions = (waiting.get(row["id"]) or {}).get("questions", [])
            if result.get("fixed"):
                row["status"], row["note"] = "ready", "Claude fixed what stopped her: she'll try it again"
                waiting.pop(row["id"], None)
                self.save_questions(waiting)
            else:
                row["note"] = f"{issue['reason']} (Claude: {result.get('diagnosis', '')})"[:300]
            jf.write_queue(self.data / "jobs.csv", queue)
        try:
            if result.get("fixed") and not result.get("covered") and self.on_fixed:
                self.on_fixed(row, result)
            elif not result.get("fixed") and self.on_needs_you:
                self.on_needs_you(row, questions, f"{issue['reason']}. Claude looked at it and couldn't fix it: "
                                                  f"{result.get('diagnosis') or 'no diagnosis'}")
        except Exception:
            pass

    ## ---- the questions waiting for you (job_data/questions.json) ----
    def questions(self) -> dict:
        path = self.data / "questions.json"
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except ValueError:
            return {}

    def save_questions(self, waiting: dict) -> None:
        (self.data / "questions.json").write_text(json.dumps(waiting, indent=1, ensure_ascii=False), encoding="utf-8")

    def answer_question(self, label: str, value: str) -> dict:
        """You answered a question in the Jobs panel: saved for every form that asks it, and each job waiting only on
        answers goes back in her queue. Statements you sign can't be answered ahead: those you tick on the form."""
        value = " ".join((value or "").split())
        if not value:
            return {"saved": False}
        with self.lock:
            note = f"You answered ({datetime.now():%Y-%m-%d})"
            saved = ja.remember(label, value, self.data / "answers.md", note=note)
            if not saved:   ## A different answer is already saved for this label: yours wins
                saved = self.replace_answer(label, value, note)
            if not saved:
                return {"saved": False, "requeued": []}
            waiting, queue = self.questions(), self.queue()
            requeued = []
            for job_id, w in list(waiting.items()):
                w["questions"] = [q for q in w["questions"] if ja.norm(q["label"]) != ja.norm(label)]
                if any(q.get("statement") for q in w["questions"]) or w["questions"] or w.get("reason") != "questions only you can answer":
                    continue
                row = next((r for r in queue if r["id"] == job_id), None)
                if row and row["status"] == NEEDS_YOU:
                    row["status"], row["note"] = "ready", "your answers are in: she'll try it again"
                    requeued.append(job_id)
                del waiting[job_id]
            if requeued:
                jf.write_queue(self.data / "jobs.csv", queue)
            self.save_questions(waiting)
        return {"saved": saved, "requeued": requeued}

    def clear_question(self, label: str) -> dict:
        """You cleared a question in Jobs → Needs you without answering it. Jobs that were waiting only on it go back
        in her queue (she tries again, and asks again if she still can't answer it)."""
        with self.lock:
            waiting, queue = self.questions(), self.queue()
            requeued = []
            for job_id, w in list(waiting.items()):
                before = len(w["questions"])
                w["questions"] = [q for q in w["questions"] if ja.norm(q["label"]) != ja.norm(label)]
                if len(w["questions"]) == before or w["questions"] or w.get("reason") != "questions only you can answer":
                    continue
                row = next((r for r in queue if r["id"] == job_id), None)
                if row and row["status"] == NEEDS_YOU:
                    row["status"], row["note"] = "ready", "you cleared its question: she'll try it again"
                    requeued.append(job_id)
                del waiting[job_id]
            if requeued:
                jf.write_queue(self.data / "jobs.csv", queue)
            self.save_questions(waiting)
        return {"requeued": requeued}

    def replace_answer(self, label: str, value: str, note: str) -> bool:
        """Overwrites the saved answer to this question in answers.md. Call with the lock held."""
        path = self.data / "answers.md"
        label = " ".join((label or "").split())
        if not label or ja.ATTESTATION.search(label) or ja.SIGNATURE.search(label) or "=>" in label or not path.exists():
            return False
        lines, done, out = path.read_text(encoding="utf-8").splitlines(), False, []
        for line in lines:
            q = line.partition("=>")[0]
            if "=>" in line and not line.lstrip().startswith("#") and ja.norm(q) == ja.norm(label):
                if not done:
                    out += [f"# {note}", f"{label} => {value}"]
                    done = True
                continue
            out.append(line)
        if done:
            path.write_text("\n".join(out) + "\n", encoding="utf-8")
        return done

    def skip(self, url: str, reason: str) -> dict:
        with self.lock:
            queue = self.queue()
            row = self.find(url, queue)
            if not row or row["status"] == "applied":
                return {"skipped": False}
            row["status"], row["note"] = "skipped", f"you skipped it: {reason}"[:200]
            jf.write_queue(self.data / "jobs.csv", queue)
            self.drop_questions(row["id"])
        return {"skipped": True}

    def seen(self) -> None:
        """The extension reached the server (with the right key): the Jobs panel stops showing the set-up steps."""
        path = self.data / "extension_seen.txt"
        try:
            path.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        except OSError:
            pass

    def status(self, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        with self.lock:
            p, log, queue = self.profile(), self.log(), self.queue()
        today = sum(datetime.fromisoformat(r["time"]).date() == now.date() for r in log)
        ready = sum(r["status"] == "ready" and r["ats"] in jf.FILLABLE for r in queue)
        return {"today": today, "cap": num(p, "max_per_day", 10), "ready": ready}


def token_for(data: Path) -> str:
    path = data / "extension_key.txt"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def make_server(desk: Desk, token: str, port: int = PORT) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):   ## Quiet: the extension polls; errors are printed below
            pass

        def reply(self, code: int, body: dict):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def allowed(self) -> bool:
            sent = self.headers.get("X-Coco-Key", "")
            if not sent.isascii() or not secrets.compare_digest(sent, token):
                self.reply(403, {"error": "wrong or missing key: paste the key from job_apply_server.py into the "
                                          "extension's options"})
                return False
            desk.seen()
            return True

        def do_OPTIONS(self):           ## A page's preflight: refused (no CORS headers), so it can't send the key
            self.send_response(403)
            self.end_headers()

        def do_GET(self):
            try:
                if not self.allowed():
                    return
                path = urlparse(self.path)
                if path.path == "/next":
                    if desk.reload_extension:   ## Claude's fix to the extension: it reloads, then asks again
                        desk.reload_extension = False
                        return self.reply(200, {"reload": True})
                    if desk.extension_outdated(parse_qs(path.query).get("v", [""])[0]):
                        return self.reply(200, {"reload": True})   ## Chrome still runs older files than these
                    return self.reply(200, desk.next_job())
                if self.path == "/status":
                    return self.reply(200, desk.status())
                self.reply(404, {"error": "no such endpoint"})
            except Exception as e:
                print(f"  {self.path}: {type(e).__name__}: {e}")
                self.reply(400, {"error": f"{type(e).__name__}: {e}"})

        def do_POST(self):
            try:
                if not self.allowed():
                    return
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                url, title = str(body.get("url", "")), str(body.get("title", ""))
                if self.path == "/answers":
                    return self.reply(200, desk.answers(url, title, list(body.get("fields") or [])))
                if self.path == "/submitted":
                    return self.reply(200, desk.submitted(url, title, list(body.get("typed") or [])))
                if self.path == "/skip":
                    return self.reply(200, desk.skip(url, str(body.get("reason", ""))))
                if self.path == "/stuck":
                    snapshot = body.get("snapshot")
                    return self.reply(200, desk.stuck(url, title, [str(x) for x in body.get("left") or []],
                                                      str(body.get("reason", "")), snapshot if isinstance(snapshot, dict) else None))
                self.reply(404, {"error": "no such endpoint"})
            except Exception as e:     ## One bad request shouldn't stop the server
                print(f"  {self.path}: {type(e).__name__}: {e}")
                self.reply(400, {"error": f"{type(e).__name__}: {e}"})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve_in_background(data: Path = jf.DATA, port: int = PORT, on_needs_you=None, on_fixed=None,
                        on_applied=None) -> ThreadingHTTPServer | None:
    """For Coco's app: the server on a background thread while she runs. None if the port is taken (it's already
    running on its own, most likely) or there's no job data."""
    if not (data / "jobs.csv").exists():
        return None
    try:
        desk = Desk(data, on_needs_you=on_needs_you, on_fixed=on_fixed, on_applied=on_applied)
        desk.fixer = job_fixer.Fixer(data, desk.fix_done)
        server = make_server(desk, token_for(data), port)
    except OSError:
        return None
    desk.fixer.resume()   ## A look the app's closing cut short starts again
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--port", type=int, default=PORT)
    args = p.parse_args()
    desk = Desk(jf.DATA)
    desk.fixer = job_fixer.Fixer(jf.DATA, desk.fix_done)
    token = token_for(jf.DATA)
    server = make_server(desk, token, args.port)
    s = desk.status()
    print(f"Job applications: http://127.0.0.1:{args.port} ({s['ready']} ready to fill, {s['today']}/{s['cap']} today)")
    print(f"Extension key (paste once into the extension's options): {token}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
