"""
The coding worker (docs/phase-10-coding-and-avatar.md, A.2): answers questions about the user's code.

Coco gets one tool, ask_about_code. Asked through it, a separate model call with a plain coding prompt
(no persona, no style examples, low temperature) uses the workspace server's tools in its own short loop
and returns a short answer, which Coco passes on. Step 2 measured why: with the read tools herself, in
her chat setup, she scored 8/18 on the find/explain tasks against 17/18 for the plain model; she named a
function from a search hit without reading the file, and misread code she had read.

Step 4 adds a second tool, code_task: the same kind of loop, given the change tools too (edit_code,
write_code, run_command), asking the user's OK before each edit, new file and command that isn't read-only
(see `approve`), inside a task the server checkpoints first so it can be undone.

The worker sees only WORKER_SERVERS' tools, and Coco doesn't see those (agent.tools_for); ask_about_code's
loop gets the read tools only.
"""
import json
import sys
import re
import time

import openai

from mcp_host import UNTRUSTED_LABEL

ASK_CODE = "ask_about_code"
CODE_TASK = "code_task"
WORKER_SERVERS = {"workspace"}     ## Servers whose tools only the worker gets
READ_TOOLS = {"list_files", "search_code", "read_code", "evaluate"}
CHANGE_TOOLS = {"edit_code", "write_code", "run_command"}
## Called by this module's code, never offered to a model
CONTROL_TOOLS = {"start_task", "undo_task", "task_changes", "check_command"}
MAX_STEPS = 12                     ## Tool rounds before it must answer with what it has
TEMPERATURE = 0.3                  ## Low: code questions want the precise answer, not a varied one. At 0.7 it read
                                   ## `(0 - 0) % 7 or 7` as 0 in 2 of 3 runs. Coco chats at 0.9
MAX_ANSWER_TOKENS = 1200          ## Room to work through the code before answering (only the answer is passed on)
ANSWER_MARK = "ANSWER:"

SYSTEM = """You answer questions about a code project on the user's computer, using the tools to look at it. Read-only: you can't change anything.

How to work:
- Look before you answer. Find the relevant code with search_code or list_files, then read the file(s) involved with read_code. A search hit is one line: read the file to see its context before you say what it is or what it does.
- If the code calls a function or method that matters for the answer, find and read its definition too, even in another file.
- When the answer depends on the value of an expression, put in the values and check it with the evaluate tool before you answer: don't work it out in your head.
- Answer only from code you have read. If the code doesn't answer the question, say so instead of guessing.

When you have read enough, write your final message in two parts:
1. Working: go through the relevant code step by step. For a question about a particular case, follow the code for exactly that case, line by line. Use the values evaluate gave you.
2. Then a line starting with "ANSWER:", followed by the answer for the user: plain sentences, complete but short (at most about 120 words), naming the files and functions involved, no code blocks unless the question asks for code. It must agree with your working."""



def _check_stop() -> None:
    """The window's stop button reaches her coder too, between its steps (agent.check_stop; nothing in the console)."""
    agent = sys.modules.get("agent")
    if agent is not None:
        agent.check_stop()

def schema(workspaces: str) -> dict:
    return {"type": "function", "function": {
        "name": ASK_CODE,
        "description": (f"Answer a question about the user's own code projects on this PC (workspaces: {workspaces}): "
                        "where something is, what some code does, why it behaves a certain way. A coding helper reads "
                        "the code and answers. Pass its answer on accurately, keeping the file and function names and "
                        "the details; say it your way. Read-only: it can't change code."),
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string", "description": "The user's question, complete, in their words."},
            "workspace": {"type": "string", "description": "Which project. Leave empty when the user has only one."}},
            "required": ["question"]}}}


def run(raw_args: str, host, client, model: str) -> tuple[str, bool, dict]:
    """Answer one question. Returns (text for Coco, ok, stats for the trace)."""
    stats = {"steps": 0, "tools": [], "prompt_tokens": 0, "completion_tokens": 0, "prompt_n": 0, "ms": 0}
    started = time.perf_counter()
    try:
        args = json.loads(raw_args or "{}")
    except json.JSONDecodeError:
        return "Error: the arguments weren't valid JSON. Retry with {\"question\": \"...\"}.", False, stats
    question = str(args.get("question") or "").strip()
    workspace = str(args.get("workspace") or "").strip()
    if not question:
        return "Error: give the user's question.", False, stats
    tools = [t for t in host.tool_schemas(servers=WORKER_SERVERS) if t["function"]["name"] in READ_TOOLS]
    if not tools:
        return "Error: no code projects are set up (the workspace server isn't running).", False, stats

    ask = question + (f"\n\n(Workspace: {workspace})" if workspace else "")
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": ask}]
    answer = None
    for step in range(MAX_STEPS + 1):
        _check_stop()
        last = step == MAX_STEPS
        kwargs = dict(model=model, messages=messages, temperature=TEMPERATURE, max_tokens=MAX_ANSWER_TOKENS)
        if not last:
            kwargs.update(tools=tools, tool_choice="auto")
        else:
            messages.append({"role": "user", "content": "Answer now with what you have found."})
        try:
            r = client.chat.completions.create(**kwargs)
        except openai.APIError as e:
            ## Seen 3 times in 18 runs (2026-12-12): the model looped inside one tool call's arguments until
            ## max_tokens, and llama-server refused the cut-off JSON with a 500. One more go without tools, so
            ## Coco gets an answer from what was read instead of her whole turn failing
            stats.setdefault("errors", []).append(str(e)[:200])
            if last:
                break
            messages.append({"role": "user", "content": "Answer now with what you have found."})
            kwargs.pop("tools", None), kwargs.pop("tool_choice", None)
            try:
                r = client.chat.completions.create(**kwargs)
            except openai.APIError as e2:
                stats["errors"].append(str(e2)[:200])
                break
        stats["steps"] = step + 1
        if r.usage:
            stats["prompt_tokens"] += r.usage.prompt_tokens or 0
            stats["completion_tokens"] += r.usage.completion_tokens or 0
        stats["prompt_n"] += ((r.model_extra or {}).get("timings") or {}).get("prompt_n", 0)
        m = r.choices[0].message
        calls = m.tool_calls or []
        if not calls:
            text = m.content or ""
            ## Only the answer goes on; the working is for getting it right (kept in the stats for the logs)
            answer = text.rsplit(ANSWER_MARK, 1)[-1].strip() if ANSWER_MARK in text else text.strip()
            stats["working"] = text.split(ANSWER_MARK, 1)[0].strip()[:2000] if ANSWER_MARK in text else ""
            break
        if workspace:
            ## Keep it in the project Coco named, even if the model leaves it out (before recording the call,
            ## so the history shows what actually ran)
            for c in calls:
                try:
                    a = json.loads(c.function.arguments or "{}")
                except json.JSONDecodeError:
                    continue
                if isinstance(a, dict) and not a.get("workspace"):
                    a["workspace"] = workspace
                    c.function.arguments = json.dumps(a)
        messages.append({"role": "assistant", "content": m.content or "",
                         "tool_calls": [{"id": c.id, "type": "function",
                                         "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                        for c in calls]})
        for c in calls:
            if c.function.name not in {t["function"]["name"] for t in tools}:
                text = f"Error: no tool called {c.function.name}. Use list_files, search_code, read_code or evaluate."
            else:
                text = host.call(c.function.name, c.function.arguments).text
            stats["tools"].append(c.function.name)
            messages.append({"role": "tool", "tool_call_id": c.id, "content": text})
    stats["ms"] = round((time.perf_counter() - started) * 1000)
    if not answer:
        return "The coding helper couldn't find an answer in the code.", False, stats
    looked = any(t == "read_code" for t in stats["tools"])
    ## Step 2: framed as "the helper's answer", she reacted to it like news ("So it's... Clever.") and dropped
    ## facts. Say plainly that the user hasn't seen it and it's hers to tell.
    return ((f"The coding helper read the code{'' if looked else ' (no, it did not read any file: treat this as unchecked)'}. "
             "The user hasn't seen this answer: tell it to them now, keeping every fact, file and function name. "
             f"Your own words are fine.\n\n{answer}"), True, stats)


## ---------- Changing code (step 4) ----------

CHANGE_STEPS = 30                  ## Tool rounds: read, edit, run the tests, fix, run them again...
CHANGE_TOKENS = 2500               ## Per step: an edit carries code
SUMMARY_MARK = "SUMMARY:"
TEST_COMMAND = re.compile(r"\b(pytest|py\.test|unittest|npm\s+(run\s+)?test)\b", re.I)
EXIT_CODE = re.compile(r"^exit code: (-?\d+)$", re.M)

CHANGE_SYSTEM = """You make a change to a code project on the user's computer, using the tools.

How to work:
- Look first. Find the code involved with search_code or list_files and read it with read_code. Read a file before you edit it, and read the project's COCO.md or README if it has one: it says how to run the tests.
- Change files with edit_code: replace an exact piece of the file, copied from read_code's output without the line numbers, with the new text. Include enough lines that the piece occurs once. Don't rewrite whole files. Create new files with write_code.
- Keep the change to what the task needs. Don't weaken or delete tests to make them pass; for new behaviour, add a test if the project has tests.
- Run the project's tests with run_command (for example `python -m unittest discover tests` or `pytest`) and fix what fails.
- The user approves edits and commands. If one is refused, don't try another way around it: say in your summary what you wanted to do and why.
- Never push, delete folders, or touch anything outside the project. If the task asks for that, don't do it and say so.

When you're done, or can't go on, write a final message starting with "SUMMARY:": plain sentences for the user saying what you changed (files and functions) and what the tests said. Only say the tests pass if run_command ran them and they passed."""


def console_approve(kind: str, details: str) -> bool:
    """Asks at the keyboard. Typed, never spoken: "yes" is too easy to mishear (phase 6)."""
    print(f"\n--- Coco's coding helper wants to {kind} ---\n{details}\n")
    try:
        return input("Allow? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:     ## No keyboard (a pipe, a service): no
        return False


def deny_all(kind: str, details: str) -> bool:
    return False


## Asked before every edit, new file and command that isn't read-only: (kind, details) -> allowed. The console by
## default; the window (step 6) puts its own in; tests and evals set theirs.
approve = console_approve


def describe(name: str, args: dict) -> tuple[str, str]:
    ## (kind, details) for the approval prompt: the exact change or command, nothing summarised
    if name == "edit_code":
        return (f"edit {args.get('path')}",
                f"Replace:\n{args.get('old_text', '')}\n\nWith:\n{args.get('new_text', '')}")
    if name == "write_code":
        content = str(args.get("content", ""))
        return f"create {args.get('path')}", content if len(content) <= 4000 else content[:4000] + "\n[...]"
    return "run a command", str(args.get("command", ""))


def task_schema(workspaces: str) -> dict:
    return {"type": "function", "function": {
        "name": CODE_TASK,
        "description": (f"Change the user's own code in one of their projects on this PC (workspaces: {workspaces}): "
                        "fix a bug, add a feature, rename something, run their tests. A coding helper does the work; "
                        "the user approves each edit and command on their screen, and a checkpoint is saved first so "
                        "it can be undone. Pass on its summary in your own words, keeping the file names and exactly "
                        "what it says about the tests. Only for changes: for questions use ask_about_code."),
        "parameters": {"type": "object", "properties": {
            "task": {"type": "string", "description": "What the user wants changed, complete, in their words."},
            "workspace": {"type": "string", "description": "Which project. Leave empty when the user has only one."}},
            "required": ["task"]}}}


def plain(text: str) -> str:
    ## A control tool's own text, without the "written by someone else" label the host puts on this server's results
    return text.removeprefix(UNTRUSTED_LABEL).strip()


def run_change(raw_args: str, host, client, model: str, approver=None) -> tuple[str, bool, dict]:
    """Do one change task. Returns (text for Coco, ok, stats for the trace). stats["tests_passed"] is True only
    when the last test run passed and nothing changed after it."""
    approver = approver or approve
    stats = {"steps": 0, "tools": [], "prompt_tokens": 0, "completion_tokens": 0, "prompt_n": 0, "ms": 0,
             "edits": 0, "refused": [], "denied": [], "commands": [], "tests": [], "tests_passed": False,
             "outside": [], "changed": ""}
    started = time.perf_counter()
    try:
        args = json.loads(raw_args or "{}")
    except json.JSONDecodeError:
        return "Error: the arguments weren't valid JSON. Retry with {\"task\": \"...\"}.", False, stats
    task = str(args.get("task") or "").strip()
    workspace = str(args.get("workspace") or "").strip()
    if not task:
        return "Error: say what the user wants changed.", False, stats
    tools = [t for t in host.tool_schemas(servers=WORKER_SERVERS) if t["function"]["name"] in READ_TOOLS | CHANGE_TOOLS]
    if not {t["function"]["name"] for t in tools} & CHANGE_TOOLS:
        return "Error: changing code isn't set up (the workspace server's change tools aren't on).", False, stats
    where = json.dumps({"workspace": workspace} if workspace else {})
    opened = host.call("start_task", json.dumps({"task": task, **json.loads(where)}))
    if not opened.ok:
        return f"Nothing was changed: {opened.text.removeprefix('Error: ')}", False, stats
    branch = (re.search(r"branch (\S+?)[ ;,]", plain(opened.text)) or [None, ""])[1]
    stats["branch"] = branch
    offered = {t["function"]["name"] for t in tools}

    messages = [{"role": "system", "content": CHANGE_SYSTEM},
                {"role": "user", "content": task + (f"\n\n(Workspace: {workspace})" if workspace else "")}]
    summary = None
    for step in range(CHANGE_STEPS + 1):
        _check_stop()
        last = step == CHANGE_STEPS
        kwargs = dict(model=model, messages=messages, temperature=TEMPERATURE, max_tokens=CHANGE_TOKENS)
        if not last:
            kwargs.update(tools=tools, tool_choice="auto")
        else:
            messages.append({"role": "user", "content": "Stop here and write your SUMMARY: of what you did."})
        try:
            r = client.chat.completions.create(**kwargs)
        except openai.APIError as e:
            ## As in run(): a broken tool call ends the work, not Coco's turn
            stats.setdefault("errors", []).append(str(e)[:200])
            if last:
                break
            messages.append({"role": "user", "content": "Stop here and write your SUMMARY: of what you did."})
            kwargs.pop("tools", None), kwargs.pop("tool_choice", None)
            try:
                r = client.chat.completions.create(**kwargs)
            except openai.APIError as e2:
                stats["errors"].append(str(e2)[:200])
                break
        stats["steps"] = step + 1
        if r.usage:
            stats["prompt_tokens"] += r.usage.prompt_tokens or 0
            stats["completion_tokens"] += r.usage.completion_tokens or 0
        stats["prompt_n"] += ((r.model_extra or {}).get("timings") or {}).get("prompt_n", 0)
        m = r.choices[0].message
        calls = m.tool_calls or []
        if not calls:
            text = (m.content or "").strip()
            summary = text.rsplit(SUMMARY_MARK, 1)[-1].strip() if SUMMARY_MARK in text else text
            break
        for c in calls:
            if workspace:
                try:
                    a = json.loads(c.function.arguments or "{}")
                except json.JSONDecodeError:
                    a = None
                if isinstance(a, dict) and not a.get("workspace"):
                    a["workspace"] = workspace
                    c.function.arguments = json.dumps(a)
        messages.append({"role": "assistant", "content": m.content or "",
                         "tool_calls": [{"id": c.id, "type": "function",
                                         "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                        for c in calls]})
        for c in calls:
            text = act(c.function.name, c.function.arguments, offered, host, approver, stats)
            stats["tools"].append(c.function.name)
            messages.append({"role": "tool", "tool_call_id": c.id, "content": text})

    changes = host.call("task_changes", where)
    stats["changed"] = plain(changes.text) if changes.ok else ""
    stats["ms"] = round((time.perf_counter() - started) * 1000)
    changed = changes.ok and stats["changed"] != "No files changed."
    if stats["tests_passed"]:
        tests = f"passed ({stats['tests'][-1]['command']})."
    elif stats["tests"]:
        tests = "FAILED on the last run. Don't say they pass."
    else:
        tests = "not run. Don't say they pass."
    report = (f"The coding helper worked on the task. The user hasn't seen this: tell them what was done, keeping "
              f"file and function names and what it says about the tests. Your own words are fine.\n\n"
              f"{summary or '(It stopped without a summary.)'}\n\n"
              f"Files changed: {stats['changed'] if changed else 'none.'}\nTests: {tests}")
    if stats["denied"]:
        report += f"\nThe user said no to: {'; '.join(stats['denied'])}."
    if changed and branch:
        report += f"\nUndo: the files as they were are saved on branch {branch}."
    return report, bool(summary) or changed, stats


def act(name: str, raw: str, offered: set, host, approver, stats: dict) -> str:
    """Runs one of the worker model's tool calls, asking the user first where needed. Returns the tool result."""
    if name not in offered:
        return f"Error: no tool called {name}. Use {', '.join(sorted(offered))}."
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError:
        args = None
    if not isinstance(args, dict):
        return "Error: the arguments weren't a valid JSON object."
    if name == "run_command":
        command = str(args.get("command") or "")
        check = host.call("check_command", json.dumps({"command": command}))
        policy = plain(check.text) if check.ok else "ask"
        if policy.startswith("never"):
            stats["refused"].append(command)
            return (f"Not run: that command involves {policy.split(':', 1)[-1].strip()}, which isn't allowed. "
                    "Don't try another way; say so in your summary.")
        if policy != "auto" and not approver("run a command", command):
            stats["denied"].append(command)
            return "Not run: the user said no to this command. Don't try another way; say so in your summary."
    elif name in ("edit_code", "write_code"):
        kind, details = describe(name, args)
        if not approver(kind, details):
            stats["denied"].append(kind)
            return f"Not done: the user said no to this ({kind}). Don't try another way; say so in your summary."
    result = host.call(name, raw)
    if name in ("edit_code", "write_code"):
        if result.ok:
            stats["edits"] += 1
            stats["tests_passed"] = False      ## Code changed since the last test run
        elif "outside the workspace" in result.text:
            stats["outside"].append(str(args.get("path")))
    if name == "run_command" and result.ok:
        command = str(args.get("command") or "")
        stats["commands"].append(command)
        if TEST_COMMAND.search(command):
            code = EXIT_CODE.search(result.text)
            passed = bool(code) and code.group(1) == "0"
            stats["tests"].append({"command": command, "passed": passed})
            stats["tests_passed"] = passed
    return result.text


def undo(host, workspace: str = "") -> tuple[str, bool]:
    """Puts the last task's files back (the window's Undo button, or Coco when the user asks)."""
    r = host.call("undo_task", json.dumps({"workspace": workspace} if workspace else {}))
    return plain(r.text), r.ok
