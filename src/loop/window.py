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
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from dataclasses import dataclass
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
BG_IDLE_SECONDS = 180      ## Wait this long after the last chat message before background LLM jobs touch -np 1
FIND_TIMEOUT_S = {"job_finder.py": 20 * 60, "job_fit.py": 3 * 3600}
MAIN_HER_SHARE = 0.30     ## The right-hand part of the main window where she stands


def mouth_open(rms: float) -> float:
    """The voice's loudness (RMS of what's playing) as how open her mouth is, 0..1. Quiet breaths stay shut."""
    return round(min(1.0, max(0.0, (rms - 0.01) * 7)), 3)


## The mascot on Windows. pywebview's transparent=True only clears the page's own background: the window behind it
## stays an opaque grey box. A colour key (TransparencyKey) hides the box but also stops WebView2 getting any mouse
## input, so she couldn't be clicked. Instead the window is cut to her shape: the page sends the outline of each frame
## it draws (mascot.html) and the window is clipped to it (scale_shape). Outside the shape is gone, clicks included;
## inside, it's a normal window. The backdrop under her edges is dark, so they read as her ink outline. An empty shape
## is invisible, which is how she's kept off the desktop until her page has drawn her.
MASCOT_BACKDROP = (20, 16, 18)
OFFSCREEN_PX = -10000     ## Where she's created: nothing pywebview does before her region is set can be seen
SHAPE_WAIT_S = 15.0       ## Wanted on screen this long without a shape: the main window comes back
SHAPE_CHECK_S = 0.5       ## How often that's checked
FULLSCREEN_POLLS = 2      ## In a row before she hides; one poll is enough to keep her hidden
DRAG_TICK_S = 0.008
DRAG_SLOP_PX = 3          ## Less than this is a click on the grip, not a drag
SEAT_OFFSET_PX = 120      ## Her hips this far below a ledge, at scale 1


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


def size_mascot(window, width: int, height: int) -> bool:
    """Makes her page width x height. pywebview sizes the form while it still has a border, and WinForms keeps the
    client area when the border goes, so she'd come out smaller than asked. Harmless off Windows."""
    try:
        from System import Action
        from System.Drawing import Size
        form = window.native

        def fit():
            scale = form._scale   ## pywebview's own: the display scale of the monitor the form is on
            form.ClientSize = Size(int(width * scale), int(height * scale))
        form.Invoke(Action(fit))
        return True
    except Exception:
        return False


def scale_shape(rects: str, view_w: int, view_h: int, win_w: int, win_h: int) -> list[int] | None:
    """The page's outline ("x,y,w,h,x,y,w,h,...", whole CSS px) as flat window-pixel edges for set_window_region.
    None if empty, malformed or over MAX_SHAPE_RECTS."""
    import mascot_brain as mb
    try:
        if rects.count(",") >= 4 * mb.MAX_SHAPE_RECTS:
            return None
        edges = [int(v) for v in rects.split(",")]
        view_w, view_h = int(view_w), int(view_h)
        if len(edges) % 4 or view_w <= 0 or view_h <= 0:
            return None
        n = 0
        for i in range(0, len(edges), 4):
            x, y, w, h = edges[i], edges[i + 1], edges[i + 2], edges[i + 3]
            if w <= 0 or h <= 0:
                continue
            ## Edge = floor(v * win / view + 0.5), for x and x + w alike: neighbours share an edge, so no gaps or overlaps
            edges[n] = (2 * x * win_w + view_w) // (2 * view_w)
            edges[n + 1] = (2 * y * win_h + view_h) // (2 * view_h)
            edges[n + 2] = (2 * (x + w) * win_w + view_w) // (2 * view_w)
            edges[n + 3] = (2 * (y + h) * win_h + view_h) // (2 * view_h)
            n += 4
        del edges[n:]
    except (AttributeError, TypeError, ValueError):
        return None
    return edges or None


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


def tone(text: str) -> str:
    """The reaction a line calls for (speech/emotion.py); "neutral" on any error."""
    try:
        from speech import emotion
        return emotion.classify(text)
    except Exception:
        return "neutral"


def event_reaction(event: dict) -> str | None:
    """The body reaction an app event deserves, if any."""
    kind = event.get("type")
    if kind == "notice":
        return "greet"
    if kind == "approval":
        return "curious"
    if kind == "tool_done" and event.get("ok") is False:
        return "annoyed"
    return None


class Core:
    """Input in, events out. push(event: dict) sends one event to the page (both windows)."""

    on_spoken = None   ## (text) called for each spoken message, before the turn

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
        self.last_state: tuple[str, str] = ("idle", "")
        self._state_lock = threading.RLock()   ## So last_state always matches the last state pushed
        self._email_busy = threading.Lock()   ## One email check at a time (job_tracker.py)
        self._last_chat = 0.0                 ## time.monotonic() of last user chat; guards llama-server's single slot
        self._find_busy = threading.Lock()    ## One job search at a time (find_jobs)
        self._outgoing: dict[str, tuple] = {}   ## key -> (your text, attachments.compose's message, how many)
        self._lock = threading.Lock()
        self.stopping = threading.Event()
        self.stop_reply = threading.Event()   ## The stop button: agent.stop_requested reads it during a turn

    ## ---------- from the page ----------
    def submit(self, text: str, ids: list | None = None) -> None:
        self._last_chat = time.monotonic()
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
        for flag, value in zip(args, args[1:], strict=False):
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
        if kind in ("thinking", "tool", "tool_done"):
            self._last_chat = time.monotonic()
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
        with self._state_lock:
            self.last_state = (state, detail)
            self.push({"type": "state", "state": state, "detail": detail})   ## Only queues it

    def activity(self, what: str, detail: str = "") -> None:
        self.push({"type": "activity", "time": datetime.now().strftime("%H:%M:%S"), "what": what, "detail": detail})

    def speaking(self) -> bool:
        return bool(self.voice) and not self.voice.speaker.idle.is_set()

    def react(self, tag: str) -> None:
        if tag != "neutral":
            self.push({"type": "react", "emotion": tag})

    def addressed(self) -> None:
        """You called her (wake word, Talk now): she shows she's listening."""
        self.push({"type": "listen"})

    def idle_state(self) -> None:
        listener = self.voice.listener if self.voice else None
        if self.speaking():   ## Generation can finish long before her voice does
            self.state("speaking")
        elif listener and listener.listening:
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
            if self.on_spoken:
                try:
                    self.on_spoken(text)
                except Exception:   ## A body command must never cost you the message
                    pass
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
            elif self.last_state[0] != "speaking":   ## No audio: the text streaming in is her talking
                self.state("speaking", "text")

        start = len(self.history)
        try:
            extra = {"attached": attached} if attached else {}
            response = self.run_turn(text, self.history, on_text=on_text, input_mode=mode, **extra)
            if voice and not self.muted:
                voice.end_reply(response, streamed=bool(streamed))
            self.push({"type": "reply_end", "text": response, "streamed": bool(streamed)})
            if not voice or self.muted:   ## With a voice, each spoken sentence brings its own
                self.react(tone(response))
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
            queue_rows, _log = desk.queue(), desk.log()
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

    def _chat_is_active(self) -> bool:
        """True while replying or shortly after the user chatted, so background jobs don't evict the -np 1 KV cache."""
        with self._state_lock:
            st = self.last_state[0] if self.last_state else ""
        return st in ("thinking", "tool", "speaking") or (self._last_chat > 0 and time.monotonic() - self._last_chat < BG_IDLE_SECONDS)

    def check_email(self, quiet: bool = False) -> dict:
        """Reads new application emails in the background (job_tracker.py) and says what moved. quiet: the
        timed check, which says nothing when nothing changed or Gmail isn't connected."""
        if quiet and self._chat_is_active():
            return {"ok": False, "deferred": True}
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
            if out.get("more") and not self._chat_is_active():   ## Keep catching up only while chat is idle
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

    def __init__(self, app: App):
        self._app = app

    def hello(self):
        return self._app.hello()

    def send(self, text, ids=None):
        self._app.core.submit(text, ids)
        self._app.handle_body_command(text)
        self._app.core.react(tone(text))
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
            self._app.core.addressed()
        return True

    def set_mascot_mode(self, mode):
        return self._app.set_mascot_mode(mode)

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

    def mascot_shape(self, show_id, seq, view_w, view_h, rects):
        """The mascot page's outline of her and her buttons (see App.apply_shape)."""
        return self._app.apply_shape(show_id, seq, view_w, view_h, rects)

    def mascot_drag(self):
        """The grip was pressed; returns when the drag ends (see App.drag_mascot)."""
        return self._app.drag_mascot()

    def avatar(self):
        return avatar_url()

    def pick_avatar(self):
        return self._app.pick_avatar()


@dataclass
class _Sent:
    """What _mascot_tick last polled and told the page."""
    hwnd: int = 0
    last_t: float = 0.0
    tick: int = 0
    mouse: tuple = (0, 0)
    idle_s: float = 0.0
    fs_polls: int = 0                 ## Fullscreen polls in a row
    foreground: tuple = (0, 0, 0)
    lost: tuple | None = None
    pos: tuple | None = None
    show_id: int = -1                 ## She's shown while this is still App._show_id
    dragging: bool = False
    seat: str | None = None
    walk: str | None = None
    gaze: tuple | None = None


class App:
    clock = staticmethod(time.monotonic)   ## Tests replace it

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
        self._mascot_size = (320, 580)   ## Extra width for walking stride + job alert above; cutout hides the rest
        self.problems: list[str] = []
        self.voice_problem = None
        import attachments
        ## Voice joins once it's loaded (_load_voice), so the window opens at once. The tray starts empty:
        ## last session's attached files are deleted.
        self.core = Core(self.post, tray=attachments.Tray(fresh=True))
        self.core.on_spoken = self.handle_body_command
        import mascot_brain
        self.brain = mascot_brain.MascotBrain(width=self._mascot_size[0], height=self._mascot_size[1])
        self._body_lock = threading.Lock()   ## Guards brain and _perch; never held across a page or window call
        self._perch: tuple | None = None     ## (hwnd, rect, work area) of what she's sitting on
        self._sent = _Sent()
        ## Guards what follows, mascot_mode, and every region, move, show or hide of her window. Never held across a
        ## page or pywebview call, or together with _body_lock
        self._view_lock = threading.Lock()
        self._mascot_handle = 0
        self._show_id = 0          ## Bumped by every show and hide, so a shape from an older showing is refused
        self._shape_seq = -1
        self._revealed = False     ## A shape of this showing is in force: she can be seen
        self._drag = ""            ## "", "press" (button down), "move", or "drop" (ended, the tick hasn't seen it)
        self._wake = threading.Event()
        self._making = False       ## _make_mascot is running: only one mascot is ever created
        self._switches = 0         ## Bumped by every mode switch (see _sync_main)
        self._waiting: tuple | None = None   ## ((switches, show id), since when) she's been wanted with no shape
        self._pausing: threading.Thread | None = None   ## See _pause_apart
        self._jobs_server = None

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
        voice.on_awake = self.core.addressed
        self.core.voice = voice
        self.post({"type": "voice", **self.voice_info()})
        threading.Thread(target=self._speaking_watch, daemon=True).start()
        threading.Thread(target=self._mouth, daemon=True).start()

    ## ---------- events to the page ----------
    def post(self, event: dict) -> None:
        self.outbox.put(event)
        tag = event_reaction(event)
        if tag:
            self.outbox.put({"type": "react", "emotion": tag})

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
            if now and not was:
                self.core.state("speaking")
            ## Only "speaking" ends with her voice: mid-turn "thinking" or "tool" must stay
            elif not now:
                with self.core._state_lock:   ## A new turn's "thinking" can't slip in between and be lost
                    if self.core.last_state == ("speaking", ""):
                        self.core.idle_state()
            was = now
            time.sleep(SPEAKING_POLL_S)

    def _mouth(self) -> None:
        """While she talks, her avatar gets a 60 Hz vowel mouth track per sentence (Stage 2 lip sync, speaker.on_track),
        falling back to scalar loudness (speaker.level) only when no track is active. All page calls happen on this
        thread so voice/stop threads never block on evaluate_js and scalar updates never race a track."""
        voice, was_open = self.core.voice, False
        tracks: queue.SimpleQueue = queue.SimpleQueue()
        track_active = False
        no_update = object()

        if voice and getattr(voice, "speaker", None):
            voice.speaker.on_track = tracks.put

        while voice and not self.core.stopping.is_set():
            target = self.mascot if self.mascot_mode else self.main
            ## Only the newest track matters: the latest sentence, or stop's None
            latest = no_update
            while True:
                try:
                    latest = tracks.get_nowait()
                except queue.Empty:
                    break
            if latest is not no_update:
                if latest is None:
                    track_active = False
                    self._js(target, "coco.mouthTrack(null)")
                else:
                    track_active = True
                    tag = latest.get("emotion")
                    self._js(target, f"coco.mouthTrack({json.dumps(latest, separators=(',', ':'))})")
                    if tag:
                        self.core.react(tag)
            speaking = not voice.speaker.idle.is_set()
            if not speaking:
                track_active = False
            if (speaking and not track_active) or (not speaking and was_open):
                value = mouth_open(voice.speaker.level) if speaking else 0.0
                self._js(target, f"coco.mouth({value})")
            was_open = speaking
            time.sleep(MOUTH_S if speaking else SPEAKING_POLL_S)

    def _mascot_hwnd(self) -> int:
        """The mascot window's handle while she's on the desktop, else 0."""
        if not self.mascot_mode or self.mascot is None:
            return 0
        return self._mascot_handle

    ## ---------- what's on screen ----------
    def apply_shape(self, show_id: int, seq: int, view_w: int, view_h: int, rects: str) -> bool:
        """Cuts her window to the page's outline. False if it belongs to an older showing, is older than the one in
        force, or can't be applied."""
        import mascot_brain as mb
        with self._view_lock:
            if not self.mascot_mode or show_id != self._show_id or seq <= self._shape_seq:
                return False
            rect = mb.get_window_rect(self._mascot_handle)
            if not rect:
                return False
            boxes = scale_shape(rects, view_w, view_h, rect[2] - rect[0], rect[3] - rect[1])
            if boxes is None or not mb.set_window_region(self._mascot_handle, boxes):
                return False
            self._shape_seq, self._revealed = seq, True
            return True

    def _present(self, hwnd: int, x: int, y: int) -> int:
        """Puts her on screen, still invisible: her first shape reveals her. The new show id; 0 if you're back at
        the window. Only the tick calls it."""
        import mascot_brain as mb
        with self._view_lock:
            if not self.mascot_mode:
                return 0
            self._show_id += 1
            self._shape_seq, self._revealed = -1, False
            mb.set_window_region(hwnd)   ## Before the show: an old shape must never flash
            mb.move_window(hwnd, x, y)
            mb.show_window(hwnd, True)
            return self._show_id

    def _conceal(self) -> None:
        import mascot_brain as mb
        with self._view_lock:
            self._show_id += 1
            self._shape_seq, self._revealed = -1, False
            mb.set_window_region(self._mascot_handle)
            mb.show_window(self._mascot_handle, False)

    def drag_mascot(self) -> bool:
        """Follows the cursor until the button is up. True if she moved."""
        import mascot_brain as mb
        hwnd = self._mascot_handle
        with self._view_lock:
            rect = mb.get_window_rect(hwnd)
            if self._drag in ("press", "move") or not self._revealed or not rect:
                return False
            moved = self._drag == "drop"   ## Pressed again before the tick saw the drop: the same drag
            self._drag = "move" if moved else "press"
        try:
            start = last = mb.get_cursor_pos()
            while mb.primary_button_down() and not self.core.stopping.is_set():
                x, y = mb.get_cursor_pos()
                if moved or abs(x - start[0]) > DRAG_SLOP_PX or abs(y - start[1]) > DRAG_SLOP_PX:
                    with self._view_lock:
                        if not self._revealed:   ## Hidden mid-drag
                            break
                        moved, self._drag = True, "move"
                        if (x, y) != last:
                            last = (x, y)
                            mb.move_window(hwnd, rect[0] + x - start[0], rect[1] + y - start[1])
                time.sleep(DRAG_TICK_S)
        finally:
            with self._view_lock:
                self._drag = "drop" if moved else ""
        return moved

    ## ---------- when her page doesn't answer ----------
    def _check_shape(self, now: float) -> None:
        """Wanted on screen for SHAPE_WAIT_S with no shape: the window comes back, or you'd have nothing at all.
        Runs apart from the tick, which a dead page blocks for good inside a page call, so it reads only what
        the other threads keep up to date."""
        import mascot_brain as mb
        with self._view_lock:
            showing = (self._switches, self._show_id)
            wanted = self.mascot_mode and not self._revealed
        if not wanted or mb.is_foreground_fullscreen(self._mascot_handle):   ## Behind a fullscreen app is as it should be
            self._waiting = None
        elif self._waiting is None or self._waiting[0] != showing:
            self._waiting = (showing, now)
        elif now - self._waiting[1] > SHAPE_WAIT_S:
            self._waiting = None
            logging.getLogger("coco.mascot").warning("The mascot page sent no outline; back to the window")
            self.to_window(unanswered=showing)

    def _shape_watch(self) -> None:
        while not self.core.stopping.wait(SHAPE_CHECK_S):
            try:
                self._check_shape(self.clock())
            except Exception:
                logging.getLogger("coco.mascot").exception("Couldn't check on the mascot")

    def _pause_apart(self) -> None:
        """Pauses a mascot page that may never answer, on a thread that can be left behind. One at a time."""
        if self._pausing is None or not self._pausing.is_alive():
            self._pausing = threading.Thread(target=self._js, args=(self.mascot, "coco.pause(true)"), daemon=True)
            self._pausing.start()

    ## ---------- the mascot loop ----------
    def _mascot_loop(self) -> None:
        """Stage 4 roaming mascot: gaze, walking and unprompted actions, only while minimized to mascot."""
        failed = set()
        while not self.core.stopping.is_set():
            try:
                self._mascot_tick(self.clock())
            except Exception as e:   ## One bad pass must not freeze her for the rest of the session
                tb = e.__traceback__
                while tb.tb_next:
                    tb = tb.tb_next
                where = (type(e), tb.tb_frame.f_code.co_filename, tb.tb_lineno)
                if where not in failed:
                    failed.add(where)
                    logging.getLogger("coco.mascot").exception("The mascot loop failed; carrying on")
            if self._sent.hwnd:
                time.sleep(0.032)   ## Event.wait is too coarse on Windows for walking
            else:
                self._wake.wait(0.25)
                self._wake.clear()

    def _perch_lost(self, hwnd: int):
        """The perch that is no longer where she sat on it (its window or the work area changed), else None.
        Handle 0 is the taskbar."""
        import mascot_brain as mb
        perch = self._perch
        if not perch:
            return None
        if mb.get_work_area(hwnd) != perch[2]:
            return perch
        if not perch[0]:
            return None
        rect = mb.get_window_rect(perch[0])
        if rect and all(abs(a - b) <= 4 for a, b in zip(rect, perch[1], strict=True)):
            return None
        return perch

    def _mascot_tick(self, now: float) -> None:
        """One pass of the mascot loop: look, let the brain decide, and tell the page only what changed."""
        import mascot_brain as mb
        sent = self._sent
        if not self.mascot_mode or self.mascot is None:
            sent.hwnd = 0
            return
        events = getattr(self.mascot, "events", None)
        if events and not events.loaded.is_set():
            return   ## _js would drop what's sent, and it would be recorded as told
        entering = not sent.hwnd
        hwnd = sent.hwnd or self._mascot_hwnd()
        if not hwnd:
            return
        rect = mb.get_window_rect(hwnd)
        if not rect:
            return
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        if width != self.brain.width or height != self.brain.height:
            with self._body_lock:
                self.brain.resize(width, height)
        if entering:   ## What the page was last told (seat, walk, gaze) is kept: it may need a stand()
            with self._body_lock:
                self.brain.reset(rect[0], now)
                self._perch = None
            sent.hwnd, sent.last_t, sent.tick, sent.lost = hwnd, now, 0, None
            sent.fs_polls, sent.dragging = 0, False
            sent.pos = (rect[0], rect[1])
        with self._view_lock:
            drag = self._drag
            if drag == "drop":
                self._drag = ""
                if entering:   ## Left over from before you went back to the window
                    drag = ""
        if drag == "press":   ## Button down on her: she holds still
            sent.last_t = now
            return
        dragging = drag in ("move", "drop")
        dt = now - sent.last_t
        sent.last_t = now
        ## Poll slower OS signals every ~4th tick (~128 ms) while window moves run at ~30 Hz
        if sent.tick % 4 == 0:
            sent.mouse = mb.get_cursor_pos()
            sent.idle_s = mb.get_idle_seconds()
            sent.fs_polls = sent.fs_polls + 1 if mb.is_foreground_fullscreen(hwnd) else 0
            sent.foreground = mb.foreground_window()
            sent.lost = self._perch_lost(hwnd)
        sent.tick += 1
        work_left, work_top, work_w, work_h = mb.get_work_area(hwnd)
        ## The OS moved her (a monitor went away, say): put her back
        displaced = abs(rect[0] - sent.pos[0]) > 2 or abs(rect[1] - sent.pos[1]) > 2
        ## Where you dragged her to, during the drag and on the first pass after it
        window_x = rect[0] if dragging or sent.dragging else None
        window_y = rect[1] if dragging or sent.dragging else None
        sent.dragging = dragging
        fg, fg_x, fg_y = sent.foreground
        obs = mb.Observation(
            screen_w=work_w,
            screen_h=work_h,
            taskbar_y=work_top + work_h,
            work_left=work_left,
            work_top=work_top,
            mouse_x=sent.mouse[0],
            mouse_y=sent.mouse[1],
            idle_s=sent.idle_s,
            dragging=dragging,
            fullscreen=sent.fs_polls >= (FULLSCREEN_POLLS if sent.show_id == self._show_id else 1),
            window_x=window_x,
            window_y=window_y,
            now=now,
            busy=self.core.last_state[0] in ("thinking", "tool", "speaking", "waiting"),
            foreground=fg,
            fg_x=fg_x,
            fg_y=fg_y,
        )
        with self._body_lock:
            obs.perch_ok = sent.lost is None or sent.lost is not self._perch   ## A newer perch isn't lost
            dec = self.brain.step(obs, dt)

        shown = sent.show_id == self._show_id
        presented = 0
        if not dec.visible:
            if shown:   ## A fullscreen app
                self._conceal()
                self._js(self.mascot, "coco.pause(true)")   ## No drawing behind it
        elif not shown:
            presented = self._present(hwnd, dec.x, dec.y)
            if not presented:
                return
            sent.show_id, sent.pos = presented, (dec.x, dec.y)
        elif not dragging and ((dec.x, dec.y) != sent.pos or displaced):
            with self._view_lock:
                if self.mascot_mode and not self._drag and mb.move_window(hwnd, dec.x, dec.y):
                    sent.pos = (dec.x, dec.y)
        if dec.sit != sent.seat:
            sent.seat = dec.sit
            self._js(self.mascot, f"coco.sit({json.dumps(dec.sit)})" if dec.sit else "coco.stand()")
        walk = dec.facing if dec.state == "walk" else None
        if walk != sent.walk:
            sent.walk = walk
            self._js(self.mascot, f"coco.walk({json.dumps(walk)})")
        ## After the pose, so her first fresh frame already has it. Not if you went back to the window meanwhile
        if presented and presented == self._show_id:
            self._js(self.mascot, f"coco.pause(false, {presented})")
        if not dec.visible:
            return
        if dec.gaze != sent.gaze:
            sent.gaze = dec.gaze
            x, y = dec.gaze or (None, None)
            self._js(self.mascot, f"coco.gazeTo({json.dumps(x)}, {json.dumps(y)})")
        if dec.cue:
            kind, arg = dec.cue
            if kind == "perch":
                self.perch_on_window()
            else:   ## fidget or react
                self._js(self.mascot, f"coco.{kind}({json.dumps(arg)})")

    def set_mascot_mode(self, mode: str) -> str:
        """Toggle between 'idle' (autonomous roaming) and 'sitting' (crossed legs with gestures)."""
        with self._body_lock:
            got = self.brain.set_mode(mode, self.clock())
        if self.mascot is not None:
            self._js(self.mascot, f"coco.setMode({json.dumps(got)})")
            if got == "sitting":
                self._js(self.mascot, 'coco.sit("cross legged")')
            else:
                self._js(self.mascot, "coco.stand()")
        return got

    def handle_body_command(self, text: str) -> bool:
        """Act on a body command (typed or spoken) without waiting on the LLM."""
        import mascot_brain as mb
        kind = mb.parse_body_command(text)
        if not kind:
            return False
        if kind == "point":
            return self.point_at_cursor()
        if kind in ("sit_mode", "idle_mode"):
            self.set_mascot_mode("sitting" if kind == "sit_mode" else "idle")
            return True
        if self.mascot_mode:   ## The brain owns her body; its next tick tells the page
            if not self._mascot_hwnd():
                return False
            with self._body_lock:
                if self.brain.state == "hidden":
                    return False
                if kind != "perch":
                    return self.brain.command(kind, self.clock())
                self.brain.attend(self.clock())
            return self.perch_on_window()
        call = {
            "stop": "coco.walk(null)", "stand": "coco.stand()", "sit": 'coco.sit("hands resting")',
            "walk": 'coco.walk("left")', "left": 'coco.walk("left")', "right": 'coco.walk("right")',
            "front": 'coco.walk("front")', "back": 'coco.walk("back")',
        }.get(kind)
        if not call:
            return False   ## Perching needs the mascot
        self._js(self.main, call)
        return True

    def point_at_cursor(self) -> bool:
        """"Point at this": she aims at the mouse cursor, as the mascot or from the main window."""
        import mascot_brain as mb
        import screen_point as sp
        x, y = mb.get_cursor_pos()
        if self.mascot_mode:
            if not self._mascot_hwnd():
                return False
            with self._body_lock:
                if not self.brain.command("stop", self.clock()):
                    return False
            return self.point_at_screen(x, y)
        try:
            hwnd = int(self.main.native.Handle.ToInt64())
        except Exception:
            return False
        rect = mb.get_window_rect(hwnd)
        if not rect:
            return False
        left, top, right, bottom = rect
        her_w = int((right - left) * MAIN_HER_SHARE)
        _, _, work_w, work_h = mb.get_work_area(hwnd)
        dx, dy, dz = sp.aim_vector_from_screen(x, y, right - her_w, top, her_w, bottom - top, work_w, work_h)
        self._js(self.main, f"coco.pointAt({dx}, {dy}, {dz})")
        return True

    def point_at_screen(self, target_x: int, target_y: int) -> bool:
        """Aim Coco's pointing clip and gaze toward a screen pixel coordinate in mascot mode."""
        hwnd = self._mascot_hwnd()
        if not hwnd:
            return False
        import mascot_brain as mb
        import screen_point as sp
        rect = mb.get_window_rect(hwnd)
        if not rect:
            return False
        _, _, work_w, work_h = mb.get_work_area(hwnd)
        dx, dy, dz = sp.aim_vector_from_screen(
            target_x, target_y, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], work_w, work_h
        )
        self._js(self.mascot, f"coco.pointAt({dx}, {dy}, {dz})")
        return True

    def perch_on_window(self, seat_offset_px: int = SEAT_OFFSET_PX) -> bool:
        """Sit Coco on the frontmost suitable window title bar, or the taskbar edge. seat_offset_px: at scale 1."""
        hwnd = self._mascot_hwnd()
        if not hwnd or self.brain.state in ("hidden", "dragged"):
            return False
        import mascot_brain as mb
        import window_edges as we
        work = work_left, work_top, work_w, work_h = mb.get_work_area(hwnd)
        mw, mh, scale = self.brain.width, self.brain.height, self.brain.scale
        seat_offset_px, margin_px = round(seat_offset_px * scale), round(mb.MARGIN_PX * scale)
        floor_y = max(work_top, work_top + work_h - mh)
        wins = we.enumerate_windows_win32(exclude_hwnd=hwnd)
        spots = we.find_sit_surfaces(
            wins, work_left=work_left, work_top=work_top, work_w=work_w, work_h=work_h,
            mascot_w=mw, mascot_h=mh, seat_offset_px=seat_offset_px,
        )

        def place(surface):
            return we.pick_perch_spot(
                surface, work_left=work_left, work_top=work_top, work_w=work_w,
                mascot_w=mw, mascot_h=mh, seat_offset_px=seat_offset_px, margin_px=margin_px,
            )

        for surface in spots:
            px, py = place(surface)
            sx, sy = px + mw // 2, surface.top
            ## Skip a ledge she'd miss, or one a window in front covers: she'd be sitting on thin air. And one so low
            ## that her toolbar would hang below the work area
            if py <= floor_y and surface.left <= sx < surface.right and not any(
                    w.left <= sx < w.right and w.top <= sy < w.bottom for w in wins[:wins.index(surface)]):
                break
        else:
            surface = we.taskbar_ledge(work_left=work_left, work_top=work_top, work_w=work_w, work_h=work_h)
            px, py = place(surface)
            py = min(py, floor_y)   ## On the taskbar's edge at floor height, her toolbar within reach
        with self._body_lock:
            if self.brain.state in ("hidden", "dragged"):
                return False
            self._perch = (surface.hwnd, (surface.left, surface.top, surface.right, surface.bottom), work)
            self.brain.perch(px, py, self.clock())   ## The ticks walk and lift her, so it can't look like a drag
        return True

    def _js(self, w, call: str) -> None:
        if w is not None and w.events.loaded.is_set():
            try:
                w.evaluate_js(f"window.coco && {call.split('(')[0]} && {call}")   ## Skipped if the page lacks that function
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
                "animations": animation_urls(), "state": list(self.core.last_state)}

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
        EMAIL_CHECK_HOURS after that, deferred while chatting so it never wipes the -np 1 KV cache."""
        wait = 180
        while not self.core.stopping.wait(wait):
            res = self.core.check_email(quiet=True)
            wait = 60 if res.get("deferred") else EMAIL_CHECK_HOURS * 3600

    def _daily_jobs(self) -> None:
        """A job search when the last one is FIND_JOBS_HOURS old (or there's none), checked hourly while the app
        runs. Deferred while chatting so job_fit.py never wipes the -np 1 KV cache."""
        wait = 600
        while not self.core.stopping.wait(wait):
            wait = 3600
            if self.core._chat_is_active():
                wait = 120
                continue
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
        when first needed instead: off screen, then cut to nothing before she's moved into place."""
        import webview
        if self.core.stopping.is_set():
            return
        mw, mh = self._mascot_size
        mascot = webview.create_window(
            "Coco (mascot)", url=str(UI / "mascot.html"), js_api=self._api, width=mw, height=mh,
            x=OFFSCREEN_PX, y=OFFSCREEN_PX,
            frameless=True, transparent=True, on_top=True, easy_drag=False, focus=False)
        kept = False
        try:
            kept = self._set_up_mascot(mascot)
        finally:   ## Half made, or you quit meanwhile: don't leave it on the desktop, or running after the app
            if not kept:
                with self._view_lock:
                    self._mascot_handle = 0
                try:
                    mascot.destroy()
                except Exception:
                    pass

    def _set_up_mascot(self, mascot) -> bool:
        """False if the app is quitting: she isn't kept."""
        import mascot_brain as mb
        mascot.transparent = False   ## Its only use left: show and activate her on every navigation
        try:
            hwnd = int(mascot.native.Handle.ToInt64())
        except Exception:
            hwnd = 0   ## No shape can arrive, so SHAPE_WAIT_S brings the main window back
        size_mascot(mascot, *self._mascot_size)   ## Still off screen. Before the region and the rectangle are used
        with self._view_lock:
            self._mascot_handle = hwnd
            mb.set_window_region(hwnd)
            rect = mb.get_window_rect(hwnd)
            if rect:   ## Bottom right of the primary monitor, by her real (display-scaled) size
                width, height = rect[2] - rect[0], rect[3] - rect[1]
                left, top, work_w, work_h = mb.get_work_area()
                margin = round(mb.MARGIN_PX * width / mb.MASCOT_WIDTH)
                mb.move_window(hwnd, left + work_w - width - margin, max(top, top + work_h - height))
        mascot_backdrop(mascot)
        mascot.events.loaded += self._mascot_loaded
        mascot.events.closed += self.quit
        with self._view_lock:   ## With quit(): it either takes her with the rest, or she's never added
            if self.core.stopping.is_set():
                return False
            self.windows.append(mascot)
            self.mascot = mascot   ## Last, so the tick never sees a half-made window
        return True

    def _mascot_loaded(self) -> None:
        if not self.mascot_mode:
            self._conceal()

    def to_mascot(self) -> None:
        with self._view_lock:
            if self.mascot_mode:
                return
            self.mascot_mode = True
            self._switches += 1
            make = self.mascot is None and not self._making   ## Else the call already making her finishes the job
            self._making = self._making or make
        self._sync_main()
        if make:
            try:
                self._make_mascot()
                self._making = False
            except Exception:   ## No mascot: without this you'd have no window at all. The next minimize tries again
                self._making = False   ## Before to_window: a minimize from here on must make her itself
                logging.getLogger("coco.mascot").exception("Couldn't make the mascot; back to the window")
                self.to_window()
        self._wake.set()   ## The tick shows her

    def to_window(self, unanswered: tuple | None = None) -> None:
        """unanswered: the (switches, show id) _check_shape gave up on. Nothing happens if either has moved on or a
        shape has come since."""
        with self._view_lock:
            if not self.mascot_mode:
                return
            if unanswered and (self._revealed or unanswered != (self._switches, self._show_id)):
                return
            self.mascot_mode = False
            self._switches += 1
        self._conceal()   ## From here a late shape, drag move or show is refused
        self._sync_main()
        if self.mascot_mode:
            return
        if unanswered:
            self._pause_apart()   ## Waiting on that page here would end the checks
        else:
            self._js(self.mascot, "coco.pause(true)")   ## Last: a stuck mascot page can't block the main window

    def _sync_main(self) -> None:
        """Shows or hides the main window to match mascot_mode. Done again if another thread switched meanwhile, so a
        late call can't have the last word (no lock can be held across these calls)."""
        while True:
            with self._view_lock:
                switches, mascot = self._switches, self.mascot_mode
            if mascot:
                self._js(self.main, "coco.pause(true)")   ## One avatar drawing at a time (the GPU is the model's)
                self.main.hide()
            else:
                self.main.show()
                self.main.restore()
                self._js(self.main, "coco.pause(false)")
            if switches == self._switches:
                return

    def quit(self) -> None:
        server, self._jobs_server = getattr(self, "_jobs_server", None), None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                logging.getLogger("coco.jobs").exception("Failed to shut down job_apply_server")
            try:
                server.server_close()
            except Exception:
                logging.getLogger("coco.jobs").exception("Failed to close job_apply_server")
        if self.core.stopping.is_set() and not self.windows:
            return
        self.core.stopping.set()
        self.core.inputs.put(("eof", ""))
        with self._view_lock:   ## stopping is set, so no window is added after this (see _set_up_mascot)
            windows, self.windows = self.windows, []
        for w in windows:
            try:
                w.destroy()
            except Exception:
                pass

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
        threading.Thread(target=self._shape_watch, daemon=True).start()
        ## The job server the Chrome extension talks to (fills, logs applications): runs while she does
        try:
            import job_apply_server
            self._jobs_server = job_apply_server.serve_in_background(on_needs_you=lambda *a: self.core.needs_you(*a),
                                                                        on_fixed=lambda *a: self.core.fixed(*a),
                                                                        on_applied=lambda *a: self.core.applied(*a))
        except Exception:
            logging.getLogger("coco.jobs").exception("Failed to start job_apply_server")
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
