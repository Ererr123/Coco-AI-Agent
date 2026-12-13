"""
The link between Coco and the Chrome extension that fills job applications (docs/phase-11-job-applications.md, step 4).

The extension runs in your own Chrome. On an application page it reads the form's questions and asks this
server what to put in them; you check the form and press Submit yourself; then it tells this server, which logs
the application. Coco never submits anything, and nothing here runs in a browser.

    python job_apply_server.py          start it (prints the key to paste into the extension's options once)

Only on 127.0.0.1, and every request needs the key: a web page can reach localhost too, so without the key any
site you visit could read your profile from here. No CORS headers either, so pages can't read the replies.

  GET  /next        the next job to apply to, within your limits (profile.md: max_per_day, min_minutes_between,
                    max_per_company_30_days), best fit first; or {"wait": why}
  POST /answers     {"url", "title", "fields": [...]} -> the answers (job_answers.py) and the resume file
  POST /submitted   {"url", "title", "typed": [{"label", "value"}]} -> logged in applications.csv; the answers you
                    typed to new questions are saved for next time (job_data/answers.md)
  POST /skip        {"url", "reason"} -> that job is marked skipped
  GET  /status      today's count and limits
"""
import argparse
import base64
import csv
import json
import re
import secrets
import sys
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import job_answers as ja
import job_finder as jf

PORT = 8765
LOG_COLUMNS = ["time", "id", "company", "title", "url", "resume", "fit"]


def url_key(url: str) -> str:
    """The same job page however it was reached: no query, fragment, trailing slash or /apply step."""
    u = urlparse(url or "")
    path = re.sub(r"/(apply|application)/?$", "", u.path.rstrip("/"))
    return f"{u.netloc.lower()}{path}"


class Desk:
    """The job queue, the application log and your answers, under one data folder (job_data/ normally)."""

    def __init__(self, data: Path):
        self.data = data
        self.lock = threading.Lock()   ## The server answers on several threads; the CSVs aren't safe to share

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
            return list(csv.DictReader(f))

    def find(self, url: str, queue: list[dict]) -> dict | None:
        key = url_key(url)
        hit = next((r for r in queue if url_key(r["url"]) == key), None)
        if hit:
            return hit
        ## A Greenhouse form embedded in a company's own careers page carries the job's number
        m = re.search(r"(?:gh_jid=|token=|/jobs/)(\d{6,})", url or "")
        return next((r for r in queue if m and m.group(1) in r["url"]), None) if m else None

    ## ---- what to do next ----
    def next_job(self, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        with self.lock:
            p, log, queue = self.profile(), self.log(), self.queue()
        times = [datetime.fromisoformat(r["time"]) for r in log]
        today = sum(t.date() == now.date() for t in times)
        cap = int(p.get("max_per_day") or 10)
        if today >= cap:
            return {"wait": f"{today} applications today: that's your daily limit ({cap}). More tomorrow."}
        gap = int(p.get("min_minutes_between") or 4)
        if times and now - max(times) < timedelta(minutes=gap):
            left = gap - int((now - max(times)).total_seconds() // 60)
            return {"wait": f"Next one in {left} minute(s): applications are spaced at least {gap} minutes apart."}
        per_company = int(p.get("max_per_company_30_days") or 2)
        recent = [r["company"].lower() for r, t in zip(log, times) if now - t < timedelta(days=30)]
        ready = [r for r in queue if r["status"] == "ready" and r["ats"] in jf.FILLABLE
                 and recent.count(r["company"].lower()) < per_company]
        if not ready:
            return {"wait": "No ready jobs the extension can fill right now. Coco finds more each day."}
        job = max(ready, key=lambda r: (int(r.get("fit") or 0), r.get("posted", "")))
        return {"job": {k: job[k] for k in ("id", "company", "title", "url", "fit", "resume", "note")},
                "today": today, "cap": cap}

    ## ---- filling ----
    def answers(self, url: str, title: str, fields: list[dict]) -> dict:
        with self.lock:
            p = self.profile()
            row = self.find(url, self.queue())
            saved = ja.load_answers(self.data / "answers.md")
        kind = row["resume"] if row else jf.pick_resume(title or "")
        desc_path = self.data / "descriptions" / f"{row['id']}.txt" if row else None
        description = desc_path.read_text(encoding="utf-8") if desc_path and desc_path.exists() else ""
        resume_path = self.data / p.get(f"resume_{kind}", "")
        resume = None
        if p.get(f"resume_{kind}") and resume_path.is_file():
            resume = {"name": resume_path.name, "type": "application/pdf",
                      "data": base64.b64encode(resume_path.read_bytes()).decode()}
        return {"job": ({k: row[k] for k in ("id", "company", "title", "fit", "status")} if row else None),
                "resume_kind": kind, "resume": resume,
                "answers": ja.answer_form(fields, p, description, saved)}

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
            path = self.data / "applications.csv"
            new = not path.exists()
            with path.open("a", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=LOG_COLUMNS)
                if new:
                    w.writeheader()
                w.writerow({"time": now.isoformat(timespec="seconds"), "id": row["id"] if row else "",
                            "company": row["company"] if row else "", "title": row["title"] if row else title,
                            "url": url, "resume": row["resume"] if row else "", "fit": row["fit"] if row else ""})
            saved = [t["label"] for t in typed or []
                     if ja.remember(t.get("label", ""), t.get("value", ""), self.data / "answers.md")]
        return {"logged": True, "known_job": bool(row), "remembered": saved}

    def skip(self, url: str, reason: str) -> dict:
        with self.lock:
            queue = self.queue()
            row = self.find(url, queue)
            if not row or row["status"] == "applied":
                return {"skipped": False}
            row["status"], row["note"] = "skipped", f"you skipped it: {reason}"[:200]
            jf.write_queue(self.data / "jobs.csv", queue)
        return {"skipped": True}

    def status(self, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        with self.lock:
            p, log, queue = self.profile(), self.log(), self.queue()
        today = sum(datetime.fromisoformat(r["time"]).date() == now.date() for r in log)
        ready = sum(r["status"] == "ready" and r["ats"] in jf.FILLABLE for r in queue)
        return {"today": today, "cap": int(p.get("max_per_day") or 10), "ready": ready}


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
            if not secrets.compare_digest(self.headers.get("X-Coco-Key", ""), token):
                self.reply(403, {"error": "wrong or missing key: paste the key from job_apply_server.py into the "
                                          "extension's options"})
                return False
            return True

        def do_OPTIONS(self):           ## A page's preflight: refused (no CORS headers), so it can't send the key
            self.send_response(403)
            self.end_headers()

        def do_GET(self):
            if not self.allowed():
                return
            if self.path == "/next":
                return self.reply(200, desk.next_job())
            if self.path == "/status":
                return self.reply(200, desk.status())
            self.reply(404, {"error": "no such endpoint"})

        def do_POST(self):
            if not self.allowed():
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                url, title = str(body.get("url", "")), str(body.get("title", ""))
                if self.path == "/answers":
                    return self.reply(200, desk.answers(url, title, list(body.get("fields") or [])))
                if self.path == "/submitted":
                    return self.reply(200, desk.submitted(url, title, list(body.get("typed") or [])))
                if self.path == "/skip":
                    return self.reply(200, desk.skip(url, str(body.get("reason", ""))))
                self.reply(404, {"error": "no such endpoint"})
            except Exception as e:     ## One bad request shouldn't stop the server
                print(f"  {self.path}: {type(e).__name__}: {e}")
                self.reply(400, {"error": f"{type(e).__name__}: {e}"})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--port", type=int, default=PORT)
    args = p.parse_args()
    desk = Desk(jf.DATA)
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
