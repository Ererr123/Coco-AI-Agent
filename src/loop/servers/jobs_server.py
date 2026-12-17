"""
Coco's job tools (docs/phase-11-job-applications.md): what you've applied to, recording an application you sent
yourself, and starting her applying in your browser. Loaded only when a conversation is about jobs (the "jobs" tool
group in mcp_servers.json).

    python servers/jobs_server.py --job-data <src/loop/job_data>
"""
import argparse
import sys
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import job_apply_server as srv  # noqa: E402
import job_finder as jf  # noqa: E402
import job_tracker  # noqa: E402


def matches(row: dict, company: str, title: str) -> bool:
    c, t = company.lower().strip(), title.lower().strip()
    return bool(c) and c in row["company"].lower() and all(w in row["title"].lower() for w in t.split())


def build_server(data: Path, open_url=webbrowser.open) -> MCPServer:
    server = MCPServer("coco-jobs", version="1.0.0", log_level="WARNING")
    desk = srv.Desk(data)

    def when(r: dict) -> datetime | None:
        try:
            return datetime.fromisoformat(r["time"])
        except (KeyError, ValueError, TypeError):
            return None

    def queue() -> list[dict]:
        try:
            return desk.queue()
        except OSError as e:
            raise ToolError(f"No job list yet ({e.strerror or e}): job_finder.py and job_fit.py make it.") from None

    @server.tool(description="The user's job applications and where each stands (applied, assessment, interview, "
                             "offer, rejected; kept up to date from their email), what's waiting for the user, and "
                             "how many good matches are ready.")
    def job_applications(days: int = 30) -> str:
        rows = queue()
        since = (datetime.now() - timedelta(days=max(1, days))).isoformat()
        apps = [a for a in job_tracker.entries(data) if a["applied"] >= since[:16]]
        needs = [r for r in rows if r["status"] == srv.NEEDS_YOU]
        ready = [r for r in rows if r["status"] == "ready"]
        stages = ", ".join(f"{s} {n}" for s in job_tracker.STAGES if (n := sum(a["stage"] == s for a in apps)))
        lines = [f"Applied in the last {days} days: {len(apps)}" + (f" ({stages})" if apps else "")]
        lines += [f"- {a['applied'][:10]}: {a['title'] or '(role not named)'} at {a['company']}: {a['stage']}"
                  + (" (no reply in a month)" if a["quiet"] else "") for a in apps[:30]]
        lines.append(f"Needs the user (she couldn't finish alone): {len(needs)}")
        lines += [f"- {r['title']} at {r['company']} ({r['note']})" for r in needs[:10]]
        fillable = sum(r["ats"] in jf.FILLABLE for r in ready)
        lines.append(f"Ready: {len(ready)} good matches ({fillable} she can fill, {len(ready) - fillable} the user does "
                     "on the company's own site)")
        try:
            status = desk.next_job()
        except OSError as e:
            status = {"wait": f"can't check the limits yet ({e.strerror or e}): is profile.md there?"}
        if status.get("wait"):
            lines.append(f"Applying right now: {status['wait']}")
        return "\n".join(lines)

    @server.tool(description="Record a job application the user sent themselves (on the company's site, Workday, "
                             "anywhere), so it's tracked. Use the company name and words from the job title.")
    def mark_job_applied(company: str, title: str = "") -> str:
        if not company.strip():
            raise ToolError("Which company? Say the company name so it can be recorded.")
        hits = [r for r in queue() if r["status"] != "applied" and matches(r, company, title)]
        if not hits:
            desk_row = {"url": f"manual:{company}:{title}", "title": f"{title} at {company}".strip()}
            desk.submitted(desk_row["url"], desk_row["title"], [])
            return f"Logged: {desk_row['title']} (it wasn't on her job list, so it's recorded by name only)."
        if len(hits) > 1:
            return ("More than one job matches; ask which one: "
                    + "; ".join(f"{r['title']} at {r['company']}" for r in hits[:8]))
        out = desk.mark_applied(hits[0]["id"])
        return f"Logged: {hits[0]['title']} at {hits[0]['company']}." if out.get("logged") else "Already logged."

    @server.tool(description="Start applying to the ready jobs: opens the best match in the user's Chrome, where "
                             "the extension fills it, submits it when it's complete (if the user allowed that), and "
                             "goes on to the next one within the daily limits.")
    def start_applying() -> str:
        nxt = desk.next_job()
        if "job" not in nxt:
            return f"Not now: {nxt.get('wait')}"
        open_url(nxt["job"]["url"].split("#")[0] + "#coco-auto")
        return f"Opened {nxt['job']['title']} at {nxt['job']['company']} in the browser; the extension takes it from there."

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--job-data", required=True, type=Path)
    args = parser.parse_args()
    build_server(args.job_data.resolve()).run("stdio")


if __name__ == "__main__":
    main()
