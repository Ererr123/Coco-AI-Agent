"""Coco's window (phase 10, B1): the agent in a desktop window instead of the console.

    coco.bat --window              voice on, in her window
    coco.bat --window --text       typing only

The page (ui/index.html) is drawn with web tech inside a native window (pywebview, Edge WebView2). Python runs the
agent exactly as the console does; this file moves input and events between the two. Minimizing the window turns
her into a desktop mascot (ui/mascot.html); clicking her brings the window back.

Core holds the logic and knows nothing about windows, so it's tested without one (tests/test_window.py).
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

LOOP = Path(__file__).resolve().parent
UI = LOOP / "ui"
NO_TEXT = "(No message, just what's attached.)"   ## Sent with files alone
TEXT_BATCH_S = 0.05      ## Streamed text reaches the page in batches this often, not one call per token
SPEAKING_POLL_S = 0.2    ## How often her voice is checked for speaking / quiet
AVATARS = UI / "avatar"  ## Her 3D model: avatar/coco.vrm (git-ignored), exported from VRoid Studio
MOUTH_S = 1 / 30         ## Her mouth follows the voice's loudness this often while she talks
EMAIL_CHECK_HOURS = 3      ## How often your job emails are checked while the app runs (job_tracker.py)
FIND_JOBS_HOURS = 24       ## How often she looks for new jobs and rates them (job_finder.py, job_fit.py)
FIND_TIMEOUT_S = {"job_finder.py": 20 * 60, "job_fit.py": 3 * 3600}


def mouth_open(rms: float) -> float:
    """The voice's loudness (RMS of what's playing) as how open her mouth is, 0..1. Quiet breaths stay shut."""
    return round(min(1.0, max(0.0, (rms - 0.01) * 7)), 3)


## The mascot on Windows. pywebview's transparent=True only clears the page's own background: the window behind it
## stays an opaque grey box. A colour key (TransparencyKey) hides the box but also stops WebView2 getting any mouse
## input, so she couldn't be clicked. Instead the window is cut to her shape: the page traces her outline and the
## buttons a few times a second (mascot.html) and set_shape clips the window to it. Outside the shape is gone, clicks
## included; inside, it's a normal window. The backdrop under her edges is dark, so they read as her ink outline.
MASCOT_BACKDROP = (20, 16, 18)
MAX_SHAPE_RECTS = 5000


def mascot_backdrop(window) -> bool:
    """Darkens the mascot window's own background (seen only at the cut edges). Harmless off Windows."""
    try:
        from System import Action
        from System.Drawing import Color
        form = window.native
        form.Invoke(Action(lambda: setattr(form, "BackColor", Color.FromArgb(255, *MASCOT_BACKDROP))))
        return True
    except Exception:
        return False


def set_shape(window, rects) -> bool:
    """Clips the window to the union of rects ([x, y, w, h] in window pixels). Nothing changes if rects is empty or
    malformed (the window keeps its full box, so she's never lost), or off Windows."""
    try:
        boxes = [tuple(int(v) for v in r) for r in rects][:MAX_SHAPE_RECTS]
        boxes = [(x, y, w, h) for x, y, w, h in boxes if w > 0 and h > 0]
    except (TypeError, ValueError):
        return False
    if not boxes:
        return False
    try:
        import ctypes
        gdi, user = ctypes.windll.gdi32, ctypes.windll.user32
        hwnd = int(window.native.Handle.ToInt64())
    except Exception:
        return False
    rgn = gdi.CreateRectRgn(0, 0, 0, 0)
    for x, y, w, h in boxes:
        part = gdi.CreateRectRgn(x, y, x + w, y + h)
        gdi.CombineRgn(rgn, rgn, part, 2)   ## RGN_OR
        gdi.DeleteObject(part)
    if user.SetWindowRgn(hwnd, rgn, True):
        return True                          ## Windows owns the region now
    gdi.DeleteObject(rgn)
    return False


def avatar_url() -> str | None:
    """Her model, as the page loads it (the window's local web server serves ui/). COCO_AVATAR names another
    .vrm in ui/avatar/ (trying a sample model). None: no model yet, she's the placeholder picture."""
    name = Path(os.environ.get("COCO_AVATAR") or "coco.vrm").name
    return f"avatar/{name}" if (AVATARS / name).is_file() else None


ANIMATION_TYPES = (".fbx", ".vrma")


def animation_urls() -> list[str]:
    """Her body clips as the page loads them: the Mixamo files the user put in ui/avatar/anims/ (git-ignored;
    Mixamo's terms don't allow sharing them). Names may have spaces, so each is URL-quoted. Empty: no clips, she
    keeps her hand-made pose (avatar.js)."""
    from urllib.parse import quote
    folder = AVATARS / "anims"
    if not folder.is_dir():
        return []
    return [f"avatar/anims/{quote(p.name)}" for p in sorted(folder.iterdir())
            if p.is_file() and p.suffix.lower() in ANIMATION_TYPES]


class Core:
    """Input in, events out. push(event: dict) sends one event to the page (both windows)."""

    def __init__(self, push, run_turn=None, voice=None, data_dir: Path | None = None, tray=None):
        import agent
        import attachments
        self.agent = agent
        self.tray = tray or attachments.Tray()
        self.push = push
        self.run_turn = run_turn or agent.run_agent
        self.voice = voice
        self.inputs = voice.inputs if voice else queue.Queue()   ## ("text" | "voice" | "eof", text)
        self.history: list[dict] = []
        self.muted = False
        self.data_dir = data_dir
        self._approvals: dict[str, dict] = {}
        self._email_busy = threading.Lock()   ## One email check at a time (job_tracker.py)
        self._find_busy = threading.Lock()    ## One job search at a time (find_jobs)
        self._outgoing: dict[str, tuple] = {}   ## key -> (your text, attachments.compose's message, how many)
        self._lock = threading.Lock()
        self.stopping = threading.Event()
        self.stop_reply = threading.Event()   ## The stop button: agent.stop_requested reads it during a turn

    ## ---------- from the page ----------
    def submit(self, text: str, ids: list | None = None) -> None:
        text = (text or "").strip()
        attached, chips = self.tray.compose(ids or [])
        if attached:
            ## The queue carries (mode, text) pairs, so the files wait here under a key
            key = uuid.uuid4().hex[:12]
            self._outgoing[key] = (text or NO_TEXT, attached, len(chips))
            self.inputs.put(("attached", key))
        else:
            self.inputs.put(("text", text))

    def projects(self) -> list[dict]:
        """Your code projects (the workspace server's --workspace name=path), for "From a project folder"."""
        try:
            from mcp_host import load_config
            spec = load_config(self.agent.MCP_CONFIG, self.agent.MCP_LOCAL_CONFIG).get("workspace") or {}
        except Exception:
            return []
        if not spec.get("enabled", True):
            return []
        args = [str(a) for a in spec.get("args", [])]
        found = []
        for flag, value in zip(args, args[1:]):
            name, _, path = value.partition("=")
            if flag == "--workspace" and name and path and Path(path).is_dir():
                found.append({"name": name, "path": str(Path(path).resolve())})
        return found

    def project_of(self, path: str) -> str:
        """ "name: relative/path" when the file is inside one of your projects, else "". """
        for project in self.projects():
            try:
                rel = Path(path).resolve().relative_to(project["path"])
            except ValueError:
                continue
            return f"{project['name']}: {rel.as_posix()}"
        return ""

    def answer(self, approval_id: str, yes: bool) -> bool:
        """Your click (or typed y/n) on a change she wants to make. Never reached by voice."""
        with self._lock:
            pending = self._approvals.get(approval_id)
        if not pending:
            return False
        pending["yes"] = bool(yes)
        pending["done"].set()
        return True

    ## ---------- for the agent ----------
    def approve(self, kind: str, details: str) -> bool:
        """code_worker.approve: shows the change in the chat and waits for your click. Closing the window says no."""
        approval_id = uuid.uuid4().hex[:12]
        pending = {"done": threading.Event(), "yes": False}
        with self._lock:
            self._approvals[approval_id] = pending
        self.push({"type": "approval", "id": approval_id, "kind": kind, "details": details})
        self.state("waiting", "1 change to approve")
        while not pending["done"].wait(0.25):
            if self.stopping.is_set() or self.stop_reply.is_set():   ## Closing or the stop button: that's a no
                break
        with self._lock:
            self._approvals.pop(approval_id, None)
        self.push({"type": "approval_done", "id": approval_id, "yes": pending["yes"]})
        self.activity("You " + ("approved" if pending["yes"] else "said no to") + f" a change ({kind})")
        self.state("thinking")
        return pending["yes"]

    def on_agent_event(self, kind: str, **data) -> None:
        """agent.on_event: what she's doing, for the status line and the Activity panel."""
        if kind == "thinking":
            self.state("thinking")
        elif kind == "tool":
            name = data.get("name", "")
            self.state("tool", name.replace("_", " "))
            self.push({"type": "tool", "name": name})
        elif kind == "tool_done":
            name, ok = data.get("name", ""), data.get("ok", True)
            self.push({"type": "tool_done", "name": name, "ok": ok, "ms": data.get("ms")})
            self.activity(f"{name.replace('_', ' ')}" + ("" if ok else " (failed)"), f"{data.get('ms', 0)} ms")

    ## ---------- events ----------
    def state(self, state: str, detail: str = "") -> None:
        self.push({"type": "state", "state": state, "detail": detail})

    def activity(self, what: str, detail: str = "") -> None:
        self.push({"type": "activity", "time": datetime.now().strftime("%H:%M:%S"), "what": what, "detail": detail})

    def idle_state(self) -> None:
        listener = self.voice.listener if self.voice else None
        if listener and listener.listening:
            ## In a conversation she hears everything; otherwise she's only waiting for "hey Coco"
            self.state("listening", "" if listener.conversation else "wake")
        else:
            self.state("idle")

    ## ---------- the conversation ----------
    def next_input(self) -> tuple[str, str]:
        if self.voice:
            return self.voice.next_input("")   ## Handles "Coco, listen" / "don't listen" itself
        while not self.stopping.is_set():
            try:
                return self.inputs.get(timeout=0.25)
            except queue.Empty:
                continue
        return "eof", ""

    def handle(self, mode: str, text: str) -> bool:
        """One input. False when it's time to stop."""
        if mode == "eof":
            return False
        attached, files = "", 0
        if mode == "attached":
            text, attached, files = self._outgoing.pop(text, ("", "", 0))
            mode = "text"
        command = text.lower().strip(" .!?")
        if command in ("quit", "exit"):
            return False
        if command == "clear":
            self.history = []
            self.push({"type": "cleared"})
            self.activity("Conversation cleared", "memory kept")
            return True
        if not text:
            return True
        if mode == "voice":
            self.push({"type": "user", "text": text, "mode": "voice"})
        self.activity("Heard you" if mode == "voice" else "You typed",
                      text[:120] + (f" (+{files} attached)" if files else ""))
        self.turn(text, mode, attached)
        return True

    def turn(self, text: str, mode: str, attached: str = "") -> None:
        voice = self.voice
        if voice:
            voice.stop_speaking()   ## You've moved on: don't finish reading the last reply over the new one
        self.stop_reply.clear()
        self.state("thinking")
        self.push({"type": "reply_start"})
        streamed = []

        def on_text(piece: str) -> None:
            streamed.append(piece)
            self.push({"type": "text", "text": piece})
            if voice and not self.muted:
                voice.on_text(piece)

        start = len(self.history)
        try:
            extra = {"attached": attached} if attached else {}
            response = self.run_turn(text, self.history, on_text=on_text, input_mode=mode, **extra)
            if voice and not self.muted:
                voice.end_reply(response, streamed=bool(streamed))
            self.push({"type": "reply_end", "text": response, "streamed": bool(streamed)})
        except self.agent.Stopped:
            ## Same undo as a failure, but it isn't one: the page keeps what she'd written and marks it stopped
            del self.history[start:]
            if voice:
                voice.stop_speaking()
            self.push({"type": "reply_end", "text": None, "stopped": True})
            self.activity("You stopped her reply")
        except Exception as e:
            ## Undo the half-finished turn, as the console does: a dangling tool call breaks every later request
            del self.history[start:]
            if voice:
                voice.stop_speaking()
            self.push({"type": "reply_end", "text": None, "error": f"{type(e).__name__}: {e}"})
        self.idle_state()

    def loop(self) -> None:
        while not self.stopping.is_set():
            mode, text = self.next_input()
            if not self.handle(mode, text):
                break
        self.stopping.set()

    ## ---------- panels ----------
    def memory(self) -> dict:
        import memory_store
        path = self.agent.MEMORY_FILE
        sections: dict[str, list[str]] = {s: [] for s in memory_store.MEMORY_SECTIONS}
        if path.exists():
            for section, fact in memory_store.by_section(path):
                sections.setdefault(section, []).append(fact)
        return {"sections": [{"name": k, "items": v} for k, v in sections.items()]}

    def forget(self, fact: str) -> dict:
        import memory_store
        result = memory_store.forget(self.agent.MEMORY_FILE, fact)
        self.activity("You made her forget", fact[:120])
        return {"result": result, **self.memory()}

    def _desk(self):
        import job_apply_server
        import job_finder as jf
        return job_apply_server.Desk(self.data_dir or jf.DATA)

    def jobs(self) -> dict:
        import job_apply_server
        import job_finder as jf
        import job_tracker
        try:
            desk = self._desk()
            queue_rows, log = desk.queue(), desk.log()
            status, nxt = desk.status(), desk.next_job()
            p = desk.profile()
            key = job_apply_server.token_for(desk.data)
        except Exception as e:   ## No job_data yet: the panel says so
            return {"error": f"{type(e).__name__}: {e}"}
        def row(r):
            return {**{k: r.get(k, "") for k in ("id", "company", "title", "fit", "ats", "resume", "locations", "url", "note")},
                    "favored": jf.favored(r.get("locations", ""), p)}
        ready = [r for r in queue_rows if r["status"] == "ready"]
        ready.sort(key=lambda r: (jf.weighted_fit(r, p), r.get("posted", "")), reverse=True)   ## Favored places count favor_bonus more
        auto = (p.get("auto_submit") or "").strip().lower() in ("yes", "y", "true")
        return {"status": status, "wait": nxt.get("wait"), "auto": auto,
                "connected": (desk.data / "extension_seen.txt").exists(),
                "key": key,
                "extension": str(Path(job_apply_server.__file__).resolve().parent / "extension"),
                "needs": [row(r) for r in queue_rows if r["status"] == job_apply_server.NEEDS_YOU],
                "questions": desk.questions(),
                "fill": [row(r) for r in ready if r["ats"] in jf.FILLABLE],
                "yourself": [row(r) for r in ready if r["ats"] not in jf.FILLABLE],
                "applied": job_tracker.entries(desk.data), "stages": job_tracker.STAGES,
                "email": {"checking": self._email_busy.locked(), "last": job_tracker.load(desk.data).get("last_check", "")}}

    def start_applying(self) -> dict:
        """Opens the best ready job in your browser, marked for Coco: the extension fills it, submits it if it's
        complete (and auto_submit allows it), and goes on to the next one in the same tab."""
        nxt = self._desk().next_job()
        if "job" not in nxt:
            return {"ok": False, "wait": nxt.get("wait")}
        webbrowser.open(nxt["job"]["url"].split("#")[0] + "#coco-auto")
        self.activity("Started applying", f"{nxt['job']['company']}: {nxt['job']['title']}")
        return {"ok": True}

    def answer_question(self, label: str, value: str) -> dict:
        """Your answer to a question she was stuck on: saved for every form, and jobs waiting only on it go back."""
        out = self._desk().answer_question(label, value)
        if out.get("saved"):
            self.activity("You answered", f"{label[:80]} => {value[:40]}")
        return out

    def needs_you(self, row: dict, questions: list[dict], reason: str) -> None:
        """The job server's alert: she couldn't finish an application. Said in the chat, so you see it."""
        mine = [q["label"] for q in questions if not q.get("statement")]
        signed = [q["label"] for q in questions if q.get("statement")]
        lines = [f"Stuck on **{row['title']}** at **{row['company']}**: {reason}."]
        if mine:
            lines.append("I need you for: " + "; ".join(f"\"{l[:90]}\"" for l in mine[:5])
                         + (" (and more)" if len(mine) > 5 else "") + ". Answer them in **Jobs → Needs you** and I'll "
                         "remember them for every form after this one.")
        if signed:
            lines.append("There's also something you have to tick yourself on the form, so that one's yours to send.")
        self.push({"type": "notice", "text": " ".join(lines)})
        self.activity("Needs you", f"{row['company']}: {reason}")

    def applied(self, company: str, title: str, today: int) -> None:
        """The job server's news: an application went through (logged in applications.csv)."""
        self.push({"type": "notice", "text": f"Sent: **{title}** at **{company}** ({today} today)."})
        self.activity("Applied", f"{company}: {title}")

    def fixed(self, row: dict, result: dict) -> None:
        """The job server's other alert: something stopped her, and Claude fixed it (job_fixer.py)."""
        change = (result.get("change") or result.get("diagnosis") or "").strip()
        self.push({"type": "notice", "text": f"Hit a snag on **{row['title']}** at **{row['company']}**, and Claude fixed "
                   f"it{': ' + change if change else ''}. I'll try that one again. The change is in your working tree, "
                   "not committed, if you want to look."})
        self.activity("Claude fixed", f"{row['company']}: {', '.join(result.get('files') or [])}")

    def mark_applied(self, job_id: str) -> dict:
        """You applied yourself (Workday, the company's site): logged like any other application."""
        out = self._desk().mark_applied(job_id)
        if out.get("logged"):
            self.activity("You applied", job_id)
        return {"ok": bool(out.get("logged"))}

    def open_job(self, job_id: str) -> dict:
        """Opens the posting in your default browser, where the Chrome extension fills it. You press Submit."""
        desk = self._desk()
        row = next((r for r in desk.queue() if r["id"] == job_id), None)
        if not row:
            return {"ok": False}
        webbrowser.open(row["url"])
        self.activity("Opened a job", f"{row['company']}: {row['title']}")
        return {"ok": True}

    def clear_question(self, label: str) -> dict:
        """A question in Jobs → Needs you you'd rather not answer there (see Desk.clear_question)."""
        return {"ok": True, **self._desk().clear_question(label)}

    def set_stage(self, key: str, stage: str) -> dict:
        """You moved an application along yourself (Jobs → Applied)."""
        import job_tracker
        return {"ok": job_tracker.set_stage(self._desk().data, key, stage)}

    def check_email(self, quiet: bool = False) -> dict:
        """Reads new application emails in the background (job_tracker.py) and says what moved. quiet: the
        timed check, which says nothing when nothing changed or Gmail isn't connected."""
        if not self._email_busy.acquire(blocking=False):
            return {"ok": False, "busy": True}

        def run():
            import job_tracker
            try:
                out = job_tracker.check(self._desk().data)
            except Exception as e:
                out = {"error": f"{type(e).__name__}: {e}"}
            finally:
                self._email_busy.release()
            if "error" in out:
                if not quiet:
                    self.push({"type": "notice", "text": f"Couldn't check your email: {out['error']}"})
                self.activity("Email check failed", out["error"][:120])
            elif out["changes"]:
                self.push({"type": "notice", "text": "From your email: " + "; ".join(f"**{c}**" for c in out["changes"][:8])
                           + (f" and {len(out['changes']) - 8} more" if len(out["changes"]) > 8 else "") + "."})
                self.activity("Email check", f"{len(out['changes'])} update(s)")
            elif not quiet:
                self.activity("Email check", f"{out['read']} email(s), nothing new")
            self.push({"type": "jobs-updated"})
            if out.get("more"):   ## More than one check's worth (the first one, after a long break): keep going
                threading.Timer(5, lambda: self.check_email(quiet=True)).start()
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def find_jobs(self) -> dict:
        """Looks for new jobs and rates them (job_finder.py, then job_fit.py), each in its own process so the window
        stays quick, then says what's new and ready. Notes the time in job_data/last_find.txt."""
        if not self._find_busy.acquire(blocking=False):
            return {"ok": False, "busy": True}

        def run():
            import job_finder as jf
            import job_writer
            try:
                desk = self._desk()
                before = {r["id"] for r in desk.queue() if r["status"] == "ready"}
                self.activity("Looking for jobs", "the lists and your local job boards")
                for script in ("job_finder.py", "job_fit.py"):
                    try:
                        r = subprocess.run([sys.executable, str(LOOP / script)], cwd=LOOP, capture_output=True, text=True,
                                           encoding="utf-8", errors="replace", timeout=FIND_TIMEOUT_S[script],
                                           **job_writer.NO_WINDOW)
                        failed = r.returncode != 0 and (r.stderr or r.stdout).strip().splitlines()[-1:]
                    except subprocess.TimeoutExpired:
                        failed = ["took too long"]
                    if failed:
                        self.activity(f"{script} failed", failed[0][:160])
                        if script == "job_finder.py":
                            return
                (desk.data / "last_find.txt").write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
                p = desk.profile()
                new = [r for r in desk.queue() if r["status"] == "ready" and r["id"] not in before]
                local = [r for r in new if jf.favored(r.get("locations", ""), p)]
                if new:
                    best = sorted(new, key=lambda r: -jf.weighted_fit(r, p))[:3]
                    self.push({"type": "notice", "text": f"Found **{len(new)}** new job(s) worth a look"
                               + (f", **{len(local)}** in your area" if local else "") + ". Best: "
                               + "; ".join(f"**{r['title']}** at {r['company']} ({r['fit']})" for r in best) + "."})
                self.activity("Job search done", f"{len(new)} new ready, {len(local)} in your area")
                self.push({"type": "jobs-updated"})
            except Exception as e:
                self.activity("Job search failed", f"{type(e).__name__}: {e}"[:160])
            finally:
                self._find_busy.release()
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def skip_job(self, job_id: str, reason: str = "skipped in the window") -> dict:
        desk = self._desk()
        row = next((r for r in desk.queue() if r["id"] == job_id), None)
        if not row:
            return {"ok": False}
        return {"ok": desk.skip(row["url"], reason).get("skipped", False)}


class Api:
    """What the page can call: window.pywebview.api.<name>(...). Underscored attributes stay hidden from it."""

    def __init__(self, app: "App"):
        self._app = app

    def hello(self):
        return self._app.hello()

    def send(self, text, ids=None):
        self._app.core.submit(text, ids)
        try:
            from speech import emotion
            tag = emotion.classify(text)
            if tag != "neutral":
                target = self._app.mascot if self._app.mascot_mode else self._app.main
                self._app._js(target, f"coco.react({json.dumps(tag)})")
        except Exception:
            pass
        return True

    def pick_files(self, kind):
        return self._app.pick_files(kind)

    def add_data(self, name, b64):
        return self._app.core.tray.add_data(name, b64)

    def add_screen(self):
        return self._app.core.tray.add_screen()

    def remove_attachment(self, attachment_id):
        self._app.core.tray.remove(attachment_id)
        return True

    def answer(self, approval_id, yes):
        return self._app.core.answer(approval_id, yes)

    def stop_talking(self):
        if self._app.core.voice:
            self._app.core.voice.stop_speaking()
        return True

    def stop_reply(self):
        """The stop button: ends the reply she's writing (at her next step) and her voice."""
        self._app.core.stop_reply.set()
        return self.stop_talking()

    def read_aloud(self, text):
        """A reply's read-aloud button. Works when muted too: you asked for it."""
        voice = self._app.core.voice
        if not voice or not str(text or "").strip():
            return False
        voice.read_aloud(str(text))
        return True

    def set_listening(self, on):
        voice = self._app.core.voice
        if voice and voice.listener:
            voice._switch(bool(on))
        return self._app.voice_info()

    def talk_now(self):
        voice = self._app.core.voice
        if voice and voice.listener:
            voice.listener.listen_now()
            self._app.core.state("listening", "talk now")
        return True

    def set_muted(self, muted):
        self._app.core.muted = bool(muted)
        if muted and self._app.core.voice:
            self._app.core.voice.stop_speaking()
        return self._app.voice_info()

    def memory(self):
        return self._app.core.memory()

    def forget(self, fact):
        return self._app.core.forget(fact)

    def jobs(self):
        return self._app.core.jobs()

    def open_job(self, job_id):
        return self._app.core.open_job(job_id)

    def skip_job(self, job_id):
        return self._app.core.skip_job(job_id)

    def set_stage(self, key, stage):
        return self._app.core.set_stage(key, stage)

    def clear_question(self, label):
        return self._app.core.clear_question(label)

    def check_email(self):
        return self._app.core.check_email()

    def start_applying(self):
        return self._app.core.start_applying()

    def mark_applied(self, job_id):
        return self._app.core.mark_applied(job_id)

    def answer_question(self, label, value):
        return self._app.core.answer_question(label, value)

    def to_window(self, panel=None):
        """Back from the mascot; panel ("jobs") opens that panel, as her job alert's "Show me" does."""
        self._app.to_window()
        if panel in ("chat", "jobs", "activity", "memory"):
            self._app._js(self._app.main, f"coco.show({json.dumps(panel)})")
        return True

    def to_mascot(self):
        """The shrink button beside her: the same as minimizing the window."""
        self._app.to_mascot()
        return True

    def mascot_shape(self, rects):
        """The mascot page's outline of her and her buttons (see set_shape)."""
        mascot = getattr(self._app, "mascot", None)
        return set_shape(mascot, rects) if mascot is not None else False

    def avatar(self):
        return avatar_url()

    def pick_avatar(self):
        return self._app.pick_avatar()


class App:
    def __init__(self, args, prepare=None, identify=None, icon: str | None = None):
        self.args = args
        ## From desktop_app.py: prepare(say) starts what she needs first (llama-server), identify(hwnd) gives the
        ## window its taskbar identity, icon is its .ico. None when started from the console (coco.bat --window).
        self.prepare, self.identify, self.icon = prepare, identify, icon
        self.windows = []
        self.outbox: queue.Queue = queue.Queue()
        self.page_ready = threading.Event()
        self.mascot_mode = False
        self.mascot = None      ## Made the first time you minimize (see _make_mascot)
        self._mascot_size = (260, 580)   ## Room above her for a job alert with buttons; the cut-out shape hides the rest
        self.problems: list[str] = []
        self.voice_problem = None
        import attachments
        ## Voice joins once it's loaded (_load_voice), so the window opens at once. The tray starts empty:
        ## last session's attached files are deleted.
        self.core = Core(self.post, tray=attachments.Tray(fresh=True))

    def _load_voice(self) -> None:
        args = self.args
        if not (args.speak or args.voice):
            return
        self.core.state("starting", "loading her voice")
        try:
            from speech.session import VoiceSession
            voice = VoiceSession(listen=args.voice, tts=args.tts, mic=args.mic, speaker=args.speaker,
                                 agent_name="Coco", keyboard=False)
        except Exception as e:   ## No sound device, a missing package...: she still works by typing
            self.voice_problem = f"Voice is off: {type(e).__name__}: {e}"
            self.post({"type": "voice", **self.voice_info()})
            return
        voice.inputs = self.core.inputs   ## What you type in the window and what she hears: one queue
        voice.on_status = lambda text: self.post({"type": "voice_status", "text": text})
        voice.on_heard = lambda text: None   ## Shown by Core.handle, with the turn
        self.core.voice = voice
        self.post({"type": "voice", **self.voice_info()})
        threading.Thread(target=self._speaking_watch, daemon=True).start()
        threading.Thread(target=self._mouth, daemon=True).start()

    ## ---------- events to the page ----------
    def post(self, event: dict) -> None:
        self.outbox.put(event)

    def _sender(self) -> None:
        """Sends queued events in batches: consecutive text pieces are joined, so a reply is a few calls, not
        one per token."""
        self.page_ready.wait()
        while not self.core.stopping.is_set():
            try:
                first = self.outbox.get(timeout=0.25)
            except queue.Empty:
                continue
            batch = [first]
            time.sleep(TEXT_BATCH_S)
            while True:
                try:
                    batch.append(self.outbox.get_nowait())
                except queue.Empty:
                    break
            merged = []
            for ev in batch:
                if ev["type"] == "text" and merged and merged[-1]["type"] == "text":
                    merged[-1] = {"type": "text", "text": merged[-1]["text"] + ev["text"]}
                else:
                    merged.append(ev)
            script = f"window.coco && coco.receive({json.dumps(merged)})"
            for w in list(self.windows):
                if not w.events.loaded.is_set():
                    continue   ## Not loaded yet: evaluate_js would wait for it; it asks hello() for the state anyway
                try:
                    w.evaluate_js(script)
                except Exception:
                    pass   ## A window that's closing

    def _speaking_watch(self) -> None:
        voice, was = self.core.voice, False
        while voice and not self.core.stopping.is_set():
            now = not voice.speaker.idle.is_set()
            if now != was:
                was = now
                if now:
                    self.core.state("speaking")
                else:
                    self.core.idle_state()
            time.sleep(SPEAKING_POLL_S)

    def _mouth(self) -> None:
        """While she talks, her avatar gets a 60 Hz vowel mouth track per sentence (Stage 2 lip sync, speaker.on_track),
        falling back to scalar loudness (speaker.level) only when no track is active. All page calls happen on this
        thread so voice/stop threads never block on evaluate_js and scalar updates never race a track."""
        voice, was_open = self.core.voice, False
        tracks: queue.SimpleQueue = queue.SimpleQueue()
        track_active = False

        if voice and getattr(voice, "speaker", None):
            voice.speaker.on_track = tracks.put

        while voice and not self.core.stopping.is_set():
            target = self.mascot if self.mascot_mode else self.main
            # Drain queued tracks so the latest sentence or stop(None) always wins
            latest = None
            has_update = False
            while True:
                try:
                    latest = tracks.get_nowait()
                    has_update = True
                except queue.Empty:
                    break
            if has_update:
                if latest is None:
                    track_active = False
                    self._js(target, "coco.mouthTrack(null)")
                else:
                    track_active = True
                    tag = latest.get("emotion")
                    self._js(target, f"coco.mouthTrack({json.dumps(latest, separators=(',', ':'))})")
                    if tag:
                        self._js(target, f"coco.react({json.dumps(tag)})")
            speaking = not voice.speaker.idle.is_set()
            if not speaking:
                track_active = False
            if (speaking and not track_active) or (not speaking and was_open):
                value = mouth_open(voice.speaker.level) if speaking else 0.0
                self._js(target, f"coco.mouth({value})")
            was_open = speaking
            time.sleep(MOUTH_S if speaking else SPEAKING_POLL_S)

    def _mascot_loop(self) -> None:
        """Stage 4 roaming mascot: tracks mouse gaze and walks along the taskbar only while minimized to mascot."""
        import mascot_brain as mb
        mw, mh = self._mascot_size
        brain = None
        hwnd = 0
        last_t = time.monotonic()
        last_pos = (None, None)
        last_gaze = (None, None)
        last_motion = (None, None)
        last_visible = True
        last_state = "idle"
        while not self.core.stopping.is_set():
            if not getattr(self, "mascot_mode", False) or self.mascot is None:
                last_t = time.monotonic()
                hwnd = 0
                last_pos = (None, None)
                last_motion = (None, None)
                last_visible = True
                last_state = "idle"
                time.sleep(0.25)
                continue
            if not hwnd:
                try:
                    hwnd = int(self.mascot.native.Handle.ToInt64())
                except Exception:
                    time.sleep(0.25)
                    continue
            rect = mb.get_window_rect(hwnd)
            if brain is None:
                sx, sy = (rect[0], rect[1]) if rect else (1200, 500)
                brain = mb.MascotBrain(start_x=sx, start_y=sy, width=mw, height=mh)
                if rect:
                    last_pos = (rect[0], rect[1])
            now = time.monotonic()
            dt = now - last_t
            last_t = now
            mx, my = mb.get_cursor_pos()
            work_left, work_top, work_w, work_h = mb.get_work_area(hwnd)
            # Detect an external drag when the real window moved since our last SetWindowPos
            external_move = False
            window_x = None
            if rect and last_pos[0] is not None:
                if abs(rect[0] - last_pos[0]) > 2 or abs(rect[1] - last_pos[1]) > 2:
                    external_move = True
                    window_x = rect[0]
                    last_pos = (rect[0], rect[1])
            obs = mb.Observation(
                screen_w=work_w,
                screen_h=work_h,
                taskbar_y=work_top + work_h,
                work_left=work_left,
                work_top=work_top,
                mouse_x=mx,
                mouse_y=my,
                idle_s=mb.get_idle_seconds(),
                dragging=external_move,
                fullscreen=mb.is_foreground_fullscreen(hwnd),
                window_x=window_x,
                now=now,
            )
            dec = brain.step(obs, dt)
            if dec.visible != last_visible:
                last_visible = dec.visible
                try:
                    if dec.visible:
                        self.mascot.show()
                    else:
                        self.mascot.hide()
                except Exception:
                    pass
            if (dec.x, dec.y) != last_pos and dec.visible:
                if mb.move_window(hwnd, dec.x, dec.y):
                    last_pos = (dec.x, dec.y)
            motion = (dec.state, dec.facing)
            if motion != last_motion:
                last_motion = motion
                wdir = dec.facing if dec.state == "walk" else None
                self._js(self.mascot, f"coco.walk({json.dumps(wdir)})")
            if dec.state != last_state:
                prev_state = last_state
                last_state = dec.state
                if dec.state == "away":
                    self._js(self.mascot, 'coco.sit("hands resting")')
                elif prev_state == "away":
                    self._js(self.mascot, "coco.stand()")
                if dec.state == "bored":
                    self._js(self.mascot, 'coco.react("dismissive")')
            if dec.gaze != last_gaze and dec.visible:
                last_gaze = dec.gaze
                self._js(self.mascot, f"coco.gazeTo({dec.gaze[0]}, {dec.gaze[1]})")
            time.sleep(0.08)

    def point_at_screen(self, target_x: int, target_y: int) -> bool:
        """Aim Coco's pointing clip and gaze toward a screen pixel coordinate in mascot mode."""
        if not getattr(self, "mascot_mode", False) or self.mascot is None:
            return False
        import mascot_brain as mb
        import screen_point as sp
        try:
            hwnd = int(self.mascot.native.Handle.ToInt64())
        except Exception:
            return False
        rect = mb.get_window_rect(hwnd)
        if not rect:
            return False
        work_left, work_top, work_w, work_h = mb.get_work_area(hwnd)
        mw, mh = self._mascot_size
        dx, dy, dz = sp.aim_vector_from_screen(
            target_x, target_y, rect[0], rect[1], mw, mh, work_w, work_h
        )
        self._js(self.mascot, f"coco.pointAt({dx}, {dy}, {dz})")
        return True

    def perch_on_window(self, seat_offset_px: int = 120) -> bool:
        """Sit Coco on the frontmost suitable window title bar, or the taskbar edge."""
        if not getattr(self, "mascot_mode", False) or self.mascot is None:
            return False
        import mascot_brain as mb
        import window_edges as we
        try:
            hwnd = int(self.mascot.native.Handle.ToInt64())
        except Exception:
            return False
        work_left, work_top, work_w, work_h = mb.get_work_area(hwnd)
        mw, mh = self._mascot_size
        wins = we.enumerate_windows_win32(exclude_hwnd=hwnd)
        spots = we.find_sit_surfaces(
            wins, work_left=work_left, work_top=work_top, work_w=work_w, work_h=work_h,
            mascot_w=mw, mascot_h=mh, seat_offset_px=seat_offset_px,
        )
        surface = spots[0] if spots else we.taskbar_ledge(work_left=work_left, work_top=work_top, work_w=work_w, work_h=work_h)
        px, py = we.pick_perch_spot(
            surface, work_left=work_left, work_top=work_top, work_w=work_w,
            mascot_w=mw, mascot_h=mh, seat_offset_px=seat_offset_px,
        )
        if mb.move_window(hwnd, px, py):
            self._js(self.mascot, 'coco.sit("hands resting")')
            return True
        return False

    def _js(self, w, call: str) -> None:
        if w is not None and w.events.loaded.is_set():
            try:
                w.evaluate_js(f"window.coco && {call.split('(')[0]} && {call}")
            except Exception:
                pass

    def voice_info(self) -> dict:
        voice = self.core.voice
        listener = voice.listener if voice else None
        return {"voice": bool(voice), "can_listen": bool(listener),
                "listening": bool(listener and listener.listening and listener.conversation),
                "muted": self.core.muted, "problem": self.voice_problem or (voice.mic_problem if voice else None)}

    def hello(self) -> dict:
        self.page_ready.set()
        return {"name": "Coco", "voice": self.voice_info(), "problems": self.problems,
                "projects": [p["name"] for p in self.core.projects()], "avatar": avatar_url(),
                "animations": animation_urls()}

    ## ---------- attaching files ----------
    PICK_TYPES = {
        "photos": ("Pictures (*.png;*.jpg;*.jpeg;*.gif;*.webp;*.bmp)",),
        "files": ("All files (*.*)",),
        "project": ("All files (*.*)",),
    }

    def pick_avatar(self) -> str | None:
        """Choose her model (a .vrm exported from VRoid Studio): copied to ui/avatar/coco.vrm, then shown."""
        import webview
        paths = self.main.create_file_dialog(webview.FileDialog.OPEN, file_types=("VRM models (*.vrm)",)) or []
        if not paths:
            return None
        AVATARS.mkdir(exist_ok=True)
        shutil.copyfile(paths[0], AVATARS / "coco.vrm")
        os.environ.pop("COCO_AVATAR", None)
        return avatar_url()

    def pick_files(self, kind: str) -> list[dict]:
        """The native Open dialog. "project" starts in your first project; the files keep their place in it."""
        import webview
        projects = self.core.projects() if kind == "project" else []
        paths = self.main.create_file_dialog(
            webview.FileDialog.OPEN, directory=projects[0]["path"] if projects else "", allow_multiple=True,
            file_types=self.PICK_TYPES.get(kind, self.PICK_TYPES["files"])) or []
        return [self.core.tray.add_file(path, project=self.core.project_of(path)) for path in paths]

    ## ---------- startup ----------
    def _email_checks(self) -> None:
        """Your applications' email, checked a few minutes after she starts (her model is loading) and every
        EMAIL_CHECK_HOURS after that, while the app runs."""
        wait = 180
        while not self.core.stopping.wait(wait):
            self.core.check_email(quiet=True)
            wait = EMAIL_CHECK_HOURS * 3600

    def _daily_jobs(self) -> None:
        """A job search when the last one is FIND_JOBS_HOURS old (or there's none), checked hourly while the app
        runs. The first check waits 10 minutes: her model loads and the email check goes first."""
        wait = 600
        while not self.core.stopping.wait(wait):
            wait = 3600
            try:
                last = (self.core._desk().data / "last_find.txt").read_text(encoding="utf-8").strip()
                due = datetime.now() - datetime.fromisoformat(last) >= timedelta(hours=FIND_JOBS_HOURS)
            except (OSError, ValueError):
                due = True
            if due:
                self.core.find_jobs()

    def _start_agent(self) -> None:
        import agent
        import code_worker
        agent.on_event = self.core.on_agent_event
        agent.stop_requested = self.core.stop_reply.is_set
        code_worker.approve = self.core.approve
        try:
            if self.prepare:
                self.prepare(lambda detail: self.core.state("starting", detail))
            self._load_voice()
            self.core.state("starting", "starting her tools")
            self.problems = agent.start_tools()
            if not agent.tools_schema():
                self.post({"type": "problem", "text": "No tools are available, so she can't run. See docs/mcp-setup.md."})
                return
            for problem in self.problems:
                if "'gmail'" in problem:   ## The usual cause, as the console says it
                    problem += (" Usually the Google sign-in expired (every 7 days while the app is in Testing): "
                                "run  python src\\loop\\servers\\gmail_server.py --authorize")
                self.post({"type": "problem", "text": problem})
            self.core.state("starting", "warming up")
            problem = agent.check_tools_reach_model()   ## Also preloads the prompt into the server's cache
            if problem:
                self.post({"type": "problem", "text": problem})
        except Exception as e:
            self.post({"type": "problem", "text": f"Startup failed: {type(e).__name__}: {e}"})
            return
        self.core.activity("Ready", agent.server_model())
        self.core.idle_state()
        self.core.loop()
        self.quit()

    ## ---------- windows ----------
    def _make_mascot(self) -> None:
        """pywebview shows a transparent window whenever its page starts loading, even one made with hidden=True
        (edgechromium.on_navigation_start), so a mascot made at startup sat on the desktop all the time. She's made
        when first needed instead, and kept hidden on any reload while the window is up."""
        import webview
        mw, mh = self._mascot_size
        screen = webview.screens[0] if webview.screens else None
        x = (screen.width - mw - 24) if screen else 1200
        y = (screen.height - mh - 56) if screen else 500   ## Above the taskbar
        self.mascot = webview.create_window(
            "Coco (mascot)", url=str(UI / "mascot.html"), js_api=self._api, width=mw, height=mh, x=x, y=y,
            frameless=True, transparent=True, on_top=True, easy_drag=False, focus=False)
        self.mascot.events.shown += lambda: mascot_backdrop(self.mascot)
        self.mascot.events.loaded += self._mascot_loaded
        self.mascot.events.closed += self.quit
        self.windows.append(self.mascot)

    def _mascot_loaded(self) -> None:
        mascot_backdrop(self.mascot)
        if not self.mascot_mode:
            self.mascot.hide()

    def to_mascot(self) -> None:
        if self.mascot_mode:
            return
        self.mascot_mode = True
        self._js(self.main, "coco.pause(true)")   ## One avatar drawing at a time (the GPU is the model's)
        self._js(self.mascot, "coco.pause(false)")
        self.main.hide()
        if self.mascot is None:
            self._make_mascot()
        else:
            self.mascot.show()

    def to_window(self) -> None:
        if not self.mascot_mode:
            return
        self.mascot_mode = False
        self._js(self.mascot, "coco.pause(true)")
        self._js(self.main, "coco.pause(false)")
        if self.mascot is not None:
            self.mascot.hide()
        self.main.show()
        self.main.restore()

    def quit(self) -> None:
        if self.core.stopping.is_set() and not self.windows:
            return
        self.core.stopping.set()
        self.core.inputs.put(("eof", ""))
        for w in list(self.windows):
            try:
                w.destroy()
            except Exception:
                pass
        self.windows = []

    def _dark_title_bar(self) -> None:
        """Windows 11: a dark espresso caption that matches the page (DwmSetWindowAttribute). Harmless elsewhere."""
        try:
            import ctypes
            hwnd = int(self.main.native.Handle.ToInt64())
            if self.identify:
                self.identify(hwnd)
            dwm = ctypes.windll.dwmapi
            def attr(n, value):
                v = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(hwnd, n, ctypes.byref(v), ctypes.sizeof(v))
            attr(20, 1)            ## Immersive dark mode
            attr(35, 0x000D1117)   ## Caption colour, COLORREF 0x00BBGGRR: #17110d
            attr(36, 0x00D1E4F1)   ## Caption text: #f1e4d1
            attr(34, 0x00212C3A)   ## Border: #3a2c21
        except Exception:
            pass

    def run(self) -> None:
        import webview
        self._api = api = Api(self)
        self.main = webview.create_window(
            "Coco", url=str(UI / "index.html"), js_api=api, width=1120, height=720, min_size=(860, 560),
            background_color="#17110d", text_select=True)
        self.windows = [self.main]
        self.main.events.minimized += lambda: self.to_mascot()
        self.main.events.shown += self._dark_title_bar
        self.main.events.closed += self.quit
        threading.Thread(target=self._sender, daemon=True).start()
        threading.Thread(target=self._mascot_loop, daemon=True).start()
        ## The job server the Chrome extension talks to (fills, logs applications): runs while she does
        try:
            import job_apply_server
            self._jobs_server = job_apply_server.serve_in_background(on_needs_you=lambda *a: self.core.needs_you(*a),
                                                                        on_fixed=lambda *a: self.core.fixed(*a),
                                                                        on_applied=lambda *a: self.core.applied(*a))
        except Exception:
            self._jobs_server = None
        threading.Thread(target=self._email_checks, daemon=True).start()
        threading.Thread(target=self._daily_jobs, daemon=True).start()
        self._agent_thread = threading.Thread(target=self._start_agent, daemon=True)
        self._agent_thread.start()
        webview.start(debug=os.environ.get("COCO_WINDOW_DEBUG") == "1",   ## 1: right-click > Inspect
                      icon=self.icon or str(UI / "coco.ico"))


def main(args, prepare=None, identify=None, icon=None) -> int:
    try:
        import webview  # noqa: F401
    except ImportError:
        print("Her window needs pywebview: python -m pip install -r src\\loop\\requirements.txt")
        return 1
    import agent
    app = App(args, prepare=prepare, identify=identify, icon=icon)
    try:
        app.run()
    finally:
        app.core.stopping.set()
        app.core.inputs.put(("eof", ""))
        if getattr(app, "_agent_thread", None):
            app._agent_thread.join(timeout=2)
        agent.stop_tools()
        if app.core.voice:
            app.core.voice.close()
    return 0
