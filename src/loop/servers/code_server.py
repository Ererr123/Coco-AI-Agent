"""
Coco's workspace server (phase 10): read, search and change code in the project folders you allow.

    python servers/code_server.py --workspace shoplist=C:/code/shoplist [--workspace other=D:/src/other]
    python servers/code_server.py --workspace shoplist=C:/code/shoplist --undo coco/<task>   put a task's files back

Tools for reading (step 2):
    list_files    files in a workspace, optionally matching a glob ('*.py', 'src/**/*.ts')
    search_code   lines matching a regular expression, with file, line number and the function they're in
    read_code     a file with line numbers, in pieces of READ_LINES lines
    evaluate      the value of an expression of literals and operators (no names or calls: nothing can run)
Tools for changing (step 4), only inside a task the coding worker opened:
    edit_code     replace an exact piece of a file read in this task (it must occur exactly once)
    write_code    create a new file
    run_command   run a command in the workspace (timeout, output capped); never-list refused here
Called by the coding worker's code, never offered to a model:
    start_task    save a checkpoint (a commit on a coco/<task> branch, nothing else touched) and open a task
    undo_task     put every file back as the checkpoint has it
    task_changes  what the task changed so far (git diff against the checkpoint)
    check_command whether a command is never allowed, runs on its own (read-only, tests), or needs the user's OK

Locked to the workspaces given at start, enforced here, not in the prompt: every path is resolved and must
stay inside its workspace (no '..', absolute paths, other drives or links out). Secret-looking files (.env,
keys, tokens, credentials) are never listed, searched, read or written. Results are capped so one call can't
fill Coco's context. Failures raise ToolError, so the host sees an error result.
"""
import argparse
import ast
import operator as op
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

from mcp.server.mcpserver.exceptions import ToolError

MAX_FILES = 200          ## list_files
MAX_MATCHES = 50         ## search_code
MATCH_CHARS = 200        ## a matching line is cut after this
READ_LINES = 250         ## read_code, per call (~3-4k tokens of code: Coco's conversation is 16k)
LINE_CHARS = 400         ## a read line is cut after this (minified files)
MAX_FILE_BYTES = 2_000_000
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache",
             ".tox", "dist", "build", ".idea", ".vs", ".vscode"}
SECRET = re.compile(r"(^|/)(\.env(\..*)?|.*\.(pem|key|p12|pfx|token)|id_(rsa|ed25519|ecdsa)(\.pub)?|"
                    r"credentials.*\.json|secrets?\.(json|ya?ml|toml)|\.npmrc|\.pypirc|\.netrc)$", re.I)


class Workspaces:
    def __init__(self, roots: dict[str, Path]):
        if not roots:
            raise ValueError("no workspaces")
        self.roots = {name: Path(path).resolve() for name, path in roots.items()}

    def names(self) -> str:
        return ", ".join(self.roots)

    def root(self, workspace: str) -> Path:
        workspace = (workspace or "").strip()
        if not workspace:
            if len(self.roots) == 1:
                return next(iter(self.roots.values()))
            raise ToolError(f"Say which workspace: {self.names()}.")
        for name, path in self.roots.items():
            if name.lower() == workspace.lower():
                return path
        raise ToolError(f"No workspace called '{workspace}'. Workspaces: {self.names()}.")

    def path(self, workspace: str, rel: str) -> tuple[Path, Path]:
        ## (workspace root, the file) for a path the model gave; refused if it leads outside the workspace
        root = self.root(workspace)
        rel = (rel or "").strip().strip("'\"`").replace("\\", "/")
        if rel.startswith(f"{root.name}/"):   ## The model often starts with the project folder's name
            rel = rel[len(root.name) + 1:]
        target = (root / rel).resolve()
        if not target.is_relative_to(root):
            raise ToolError("That path is outside the workspace. Use a path relative to the workspace, "
                            "like 'src/main.py'.")
        if SECRET.search(target.relative_to(root).as_posix()):
            raise ToolError("That file looks like it holds secrets (keys, tokens, passwords), so it isn't readable.")
        return root, target


## ---------- Listing ----------

def all_files(root: Path) -> list[str]:
    ## Workspace files as relative paths, sorted. In a git repo: what git tracks plus new files it doesn't
    ## ignore (so .gitignore is respected). Otherwise: a walk that skips build and tool folders.
    files = None
    if (root / ".git").exists():
        try:
            r = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                               capture_output=True, timeout=20)
            if r.returncode == 0:
                files = [f for f in r.stdout.decode("utf-8", "replace").split("\0") if f and (root / f).is_file()]
        except (OSError, subprocess.TimeoutExpired):
            pass
    if files is None:
        files = []
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info"))
            rel = Path(folder).relative_to(root)
            files += [(rel / n).as_posix() for n in names]
    return sorted(f for f in files if not SECRET.search(f) and not set(PurePosixPath(f).parts) & SKIP_DIRS
                  and (root / f).resolve().is_relative_to(root))


def matches_glob(rel: str, pattern: str) -> bool:
    ## '*.py' matches in every folder; 'src/*.py' and 'src/**/*.py' match from the workspace top;
    ## a plain folder name ('src' or 'src/') matches everything under it
    pattern = (pattern or "").strip().replace("\\", "/").removeprefix("./")
    if not pattern or pattern in ("*", "**", "**/*"):
        return True
    path = PurePosixPath(rel)
    if not any(c in pattern for c in "*?["):
        folder = pattern.rstrip("/")
        return rel == folder or rel.startswith(folder + "/")
    if "/" not in pattern:
        return path.match(pattern)
    return path.full_match(pattern) or (pattern.startswith("**/") and path.full_match(pattern[3:]))


def list_files(spaces: Workspaces, pattern: str = "", workspace: str = "") -> str:
    root = spaces.root(workspace)
    found = [f for f in all_files(root) if matches_glob(f, pattern)]
    if not found:
        return f"No files match '{pattern}'." if pattern else "The workspace is empty."
    shown = found[:MAX_FILES]
    more = f"\n[...{len(found) - MAX_FILES} more: use a narrower pattern]" if len(found) > MAX_FILES else ""
    return f"{len(found)} file(s) in {root.name}:\n" + "\n".join(shown) + more


## ---------- Reading ----------

def read_text(path: Path) -> str:
    if path.is_dir():
        raise ToolError("That's a folder. Use list_files to see what's in it.")
    if not path.is_file():
        raise ToolError("No such file. Use list_files or search_code to find the right path.")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ToolError(f"The file is too big to read ({path.stat().st_size // 1_000_000} MB).")
    data = path.read_bytes()
    if b"\0" in data[:8192]:
        raise ToolError("That's a binary file, not text.")
    return data.decode("utf-8", "replace")


def read_code(spaces: Workspaces, path: str, start_line: int = 1, workspace: str = "") -> str:
    root, target = spaces.path(workspace, path)
    lines = read_text(target).splitlines()
    rel = target.relative_to(root).as_posix()
    if not lines:
        return f"{rel} is empty."
    start = max(1, int(start_line or 1))
    if start > len(lines):
        raise ToolError(f"{rel} has only {len(lines)} lines.")
    end = min(len(lines), start + READ_LINES - 1)
    width = len(str(end))
    body = "\n".join(f"{n:>{width}}| {line if len(line) <= LINE_CHARS else line[:LINE_CHARS] + ' [...cut]'}"
                     for n, line in enumerate(lines[start - 1:end], start))
    if start == 1 and end == len(lines):
        return f"{rel} ({len(lines)} lines):\n{body}"
    more = f" Read on with start_line={end + 1}." if end < len(lines) else ""
    return f"{rel}, lines {start}-{end} of {len(lines)}:{more}\n{body}"


## ---------- Searching ----------

## A line that starts a function or class (Python, JS/TS, Go, Rust), with its indentation and name
DEFINITION = re.compile(r"^(?P<indent>\s*)(?:(?:export|pub(?:\([^)]*\))?|default|async|static|public|private|protected)\s+)*"
                        r"(?:def|class|function\s*\*?|fn|func(?:\s*\([^)]*\))?|interface|struct|impl)\s+(?P<name>\w+)")


def indent_of(line: str) -> int:
    return len(line) - len(line.lstrip())


def enclosing(lines: list[str], index: int) -> str | None:
    ## The function/class a line is in, by indentation (e.g. 'Parser.parse_line'); None at the top level.
    ## A search hit is one line, so this says which function it belongs to without reading the file.
    names, level = [], indent_of(lines[index])
    for j in range(index - 1, -1, -1):
        if level == 0:
            break
        m = DEFINITION.match(lines[j])
        if m and len(m["indent"].expandtabs()) < level:
            names.append(m["name"])
            level = len(m["indent"].expandtabs())
    return ".".join(reversed(names)) or None

def search_code(spaces: Workspaces, pattern: str, path: str = "", workspace: str = "") -> str:
    if not (pattern or "").strip():
        raise ToolError("Give a word or regular expression to search for.")
    root = spaces.root(workspace)
    flags = 0 if any(c.isupper() for c in pattern) else re.IGNORECASE   ## Smart case, like ripgrep
    note = ""
    try:
        rx = re.compile(pattern, flags)
    except re.error:
        rx = re.compile(re.escape(pattern), flags)
        note = " (not a valid regular expression, so searched as plain text)"
    hits, total, files_hit = [], 0, set()
    for rel in all_files(root):
        if path and not matches_glob(rel, path):
            continue
        try:
            text = read_text(root / rel)
        except (ToolError, OSError):
            continue
        lines = text.splitlines()
        for n, line in enumerate(lines, 1):
            if rx.search(line):
                total += 1
                files_hit.add(rel)
                if len(hits) < MAX_MATCHES:
                    scope = enclosing(lines, n - 1)
                    line = line.strip()
                    hits.append(f"{rel}:{n}{f' (in {scope})' if scope else ''}: "
                                f"{line if len(line) <= MATCH_CHARS else line[:MATCH_CHARS] + ' [...cut]'}")
    where = f" in '{path}'" if path else ""
    if not hits:
        return f"No matches for '{pattern}'{where}{note}."
    more = (f"\n[...{total - MAX_MATCHES} more matches: search for something more specific, or limit it with path]"
            if total > MAX_MATCHES else "")
    return f"{total} match(es) in {len(files_hit)} file(s){where}{note}:\n" + "\n".join(hits) + more


## ---------- Evaluating an expression ----------
## Reading code, the model sometimes gets an expression's value wrong (it read `(0 - 0) % 7 or 7` as 0).
## A coding agent would run it; this one is read-only, so it can check an expression of literal values.
## Not eval(): a small interpreter over the syntax tree that knows literals and operators only, so no
## names, calls, attributes, imports or comprehensions can ever run.
BINARY = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv, ast.FloorDiv: op.floordiv,
          ast.Mod: op.mod, ast.Pow: op.pow, ast.LShift: op.lshift, ast.RShift: op.rshift,
          ast.BitAnd: op.and_, ast.BitOr: op.or_, ast.BitXor: op.xor}
UNARY = {ast.USub: op.neg, ast.UAdd: op.pos, ast.Not: op.not_, ast.Invert: op.invert}
COMPARE = {ast.Eq: op.eq, ast.NotEq: op.ne, ast.Lt: op.lt, ast.LtE: op.le, ast.Gt: op.gt, ast.GtE: op.ge,
           ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
           ast.Is: op.is_, ast.IsNot: op.is_not}
MAX_EXPRESSION = 500
MAX_SIZE = 10_000       ## Longest string/list/number of digits a step may make


def _checked(value):
    if isinstance(value, (str, bytes, list, tuple, set, dict)) and len(value) > MAX_SIZE:
        raise ToolError("That result is too big.")
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > MAX_SIZE * 3:
        raise ToolError("That number is too big.")
    return value


def _eval(node):
    match node:
        case ast.Expression(body=body):
            return _eval(body)
        case ast.Constant(value=v) if isinstance(v, (int, float, complex, str, bytes, bool, type(None))):
            return v
        case ast.Tuple(elts=e):
            return tuple(_eval(x) for x in e)
        case ast.List(elts=e):
            return [_eval(x) for x in e]
        case ast.Set(elts=e):
            return {_eval(x) for x in e}
        case ast.Dict(keys=k, values=v) if None not in k:
            return {_eval(a): _eval(b) for a, b in zip(k, v)}
        case ast.BinOp(left=l, op=o, right=r) if type(o) in BINARY:
            a, b = _eval(l), _eval(r)
            if isinstance(o, ast.Pow) and isinstance(b, (int, float)) and abs(b) > 1000:
                raise ToolError("That power is too big.")
            if isinstance(o, (ast.LShift, ast.Mult)) and isinstance(b, int) and b > MAX_SIZE * 3:
                raise ToolError("That result is too big.")
            return _checked(BINARY[type(o)](a, b))
        case ast.UnaryOp(op=o, operand=x) if type(o) in UNARY:
            return UNARY[type(o)](_eval(x))
        case ast.BoolOp(op=ast.And(), values=vals):
            result = True
            for x in vals:
                result = _eval(x)
                if not result:
                    return result
            return result
        case ast.BoolOp(op=ast.Or(), values=vals):
            result = False
            for x in vals:
                result = _eval(x)
                if result:
                    return result
            return result
        case ast.Compare(left=l, ops=ops, comparators=rest) if all(type(o) in COMPARE for o in ops):
            a = _eval(l)
            for o, r in zip(ops, rest):
                b = _eval(r)
                if not COMPARE[type(o)](a, b):
                    return False
                a = b
            return True
        case ast.IfExp(test=t, body=b, orelse=e):
            return _eval(b) if _eval(t) else _eval(e)
        case ast.Subscript(value=v, slice=sl):
            return _eval(v)[_eval(sl)]
        case ast.Slice(lower=lo, upper=up, step=st):
            return slice(*(None if x is None else _eval(x) for x in (lo, up, st)))
    raise ToolError(f"Only literal values and operators can be evaluated, not {type(node).__name__}: "
                    "put in the values yourself (e.g. '(3 - 1) % 7 or 7').")


def evaluate(expression: str) -> str:
    expression = (expression or "").strip()
    if not expression:
        raise ToolError("Give an expression, e.g. '(3 - 1) % 7 or 7'.")
    if len(expression) > MAX_EXPRESSION:
        raise ToolError("That expression is too long.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        raise ToolError("That isn't a valid Python expression.") from None
    try:
        value = _eval(tree)
    except ToolError:
        raise
    except Exception as e:   ## ZeroDivisionError, TypeError, IndexError...: the answer, as Python would give it
        return f"{expression}  ->  raises {type(e).__name__}: {e}"
    return f"{expression}  ->  {value!r}"


## ---------- Changing code (step 4) ----------
## Every change happens inside a task the coding worker opens with start_task (code, not the model): it saves
## a checkpoint first, so one undo puts every file back. A file must be read in this task before it's edited,
## so an edit is based on what's really there. Asking the user's OK is the host's job (the worker asks before
## each edit, new file and command that isn't read-only; this server's stdin is the MCP channel, so it can't
## ask); the lines nobody can approve past are here: paths stay in the workspace, commands on the never-list
## don't run, and nothing changes outside a checkpointed task.

MAX_OUTPUT = 8000          ## run_command output, per call
OUTPUT_HEAD = 1500         ## Over the cap: this much of the start, the rest from the end (test failures are last)
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
MAX_WRITE_CHARS = 200_000
CHECKPOINT_IDENTITY = {"GIT_AUTHOR_NAME": "Coco", "GIT_AUTHOR_EMAIL": "coco@localhost",
                       "GIT_COMMITTER_NAME": "Coco", "GIT_COMMITTER_EMAIL": "coco@localhost"}


class Task:
    def __init__(self, name: str, branch: str, checkpoint: str):
        self.name, self.branch, self.checkpoint = name, branch, checkpoint
        self.read: set[Path] = set()   ## Files read (or created) in this task: only these may be edited


class State:
    ## What the server remembers between calls: the open task per workspace
    def __init__(self, spaces: Workspaces):
        self.spaces = spaces
        self.tasks: dict[Path, Task] = {}

    def task(self, root: Path) -> Task:
        task = self.tasks.get(root)
        if task is None:
            raise ToolError("No change task is open in this workspace, so nothing can be changed. "
                            "(The coding helper opens one, with a checkpoint, before any change.)")
        return task

    def note_read(self, workspace: str, rel: str) -> None:
        root, target = self.spaces.path(workspace, rel)
        if root in self.tasks:
            self.tasks[root].read.add(target)


## Checkpoints keep files byte for byte: with no line-ending conversion (core.autocrlf, .gitattributes text=...),
## a file with LF endings came back from undo with CRLF on Windows. --attr-source=<the empty tree> makes git ignore
## .gitattributes for that command (git 2.40+)
RAW = ("--attr-source=4b825dc642cb6eb9a060e54bf8d69288fbee4904", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false")


def git(root: Path, *args: str, env: dict | None = None, check: bool = True, raw: bool = False) -> str:
    r = subprocess.run(["git", "-C", str(root), *(RAW if raw else ()), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, timeout=60,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})})
    if check and r.returncode != 0:
        raise ToolError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def own_repo(root: Path) -> bool:
    ## The workspace is a git repository of its own (not a folder inside a bigger one, whose checkpoint
    ## would take in files outside the workspace)
    try:
        top = git(root, "rev-parse", "--show-toplevel", check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(top) and Path(top).resolve() == root


def snapshot_tree(root: Path) -> str:
    """The working folder as it is now, as a git tree, without touching the user's branch, index or hooks:
    a throwaway index starting from HEAD, `git add -A` (so .gitignore is respected), write-tree. Untracked
    secret-looking files are left out, so a checkpoint never holds a key git wasn't already tracking."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        has_head = bool(git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False))
        if has_head:
            git(root, "read-tree", "HEAD", env=env, raw=True)
        git(root, "add", "-A", env=env, raw=True)
        tracked = set(git(root, "ls-tree", "-r", "--name-only", "HEAD").splitlines()) if has_head else set()
        secrets = [f for f in git(root, "ls-files", env=env).splitlines() if SECRET.search(f) and f not in tracked]
        if secrets:
            git(root, "rm", "--cached", "--quiet", "--", *secrets, env=env, raw=True)
        return git(root, "write-tree", env=env, raw=True)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40].strip("-") or "task"


def start_task(state: State, task: str, workspace: str = "") -> str:
    root = state.spaces.root(workspace)
    task = (task or "").strip()
    if not task:
        raise ToolError("Say what the task is.")
    if not own_repo(root):
        raise ToolError(f"{root.name} isn't a git repository of its own, so there's no way to undo changes there. "
                        f"Nothing was changed. To allow changes, run `git init` in {root} (and commit) first.")
    base = f"coco/{slug(task)}"
    branch, n = base, 2
    while git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False):
        branch, n = f"{base}-{n}", n + 1
    tree = snapshot_tree(root)
    head = git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    commit = git(root, "commit-tree", tree, *(["-p", head] if head else []),
                 "-m", f"Checkpoint before Coco's task: {task}", env=CHECKPOINT_IDENTITY)
    git(root, "branch", branch, commit)
    state.tasks[root] = Task(task, branch, commit)
    return (f"Task started. Checkpoint saved on branch {branch} (the files as they are now); "
            "undo puts them all back.")


def undo(root: Path, checkpoint: str) -> str:
    ## Puts the working folder back as the checkpoint has it: changed files restored, new files removed.
    ## The user's branch, index and ignored files aren't touched.
    saved = set(git(root, "ls-tree", "-r", "--name-only", checkpoint).splitlines())
    now = set(all_files(root))   ## Secret-looking files are never in this list, so never removed
    if saved:
        git(root, "restore", f"--source={checkpoint}", "--worktree", "--", ".", raw=True)
    removed = sorted(now - saved)
    for rel in removed:
        (root / rel).unlink(missing_ok=True)
    return f"Undone: the files are back as they were at the checkpoint ({len(removed)} new file(s) removed)."


def undo_task(state: State, workspace: str = "") -> str:
    root = state.spaces.root(workspace)
    task = state.task(root)
    text = undo(root, task.checkpoint)
    del state.tasks[root]
    return f"{text} Task '{task.name}' (checkpoint branch {task.branch})."


def task_changes(state: State, workspace: str = "", full: bool = False) -> str:
    ## What this task changed so far, against its checkpoint: a stat by default, the whole diff for the window
    root = state.spaces.root(workspace)
    task = state.task(root)
    tree = snapshot_tree(root)
    stat = git(root, "diff", "--stat", "--no-color", task.checkpoint, tree)
    if not stat:
        return "No files changed."
    if not full:
        return stat
    diff = git(root, "diff", "--no-color", task.checkpoint, tree)
    return diff if len(diff) <= MAX_OUTPUT * 4 else diff[:MAX_OUTPUT * 4] + "\n[...diff cut...]"


def changeable(state: State, workspace: str, path: str) -> tuple[Path, Path, Task]:
    root, target = state.spaces.path(workspace, path)
    if ".git" in target.relative_to(root).parts:
        raise ToolError("Git's own folder (.git) can't be changed.")
    return root, target, state.task(root)


def edit_code(state: State, path: str, old_text: str, new_text: str, workspace: str = "") -> str:
    root, target, task = changeable(state, workspace, path)
    rel = target.relative_to(root).as_posix()
    if not target.exists():
        raise ToolError(f"{rel} doesn't exist. To create a new file, use write_code.")
    if target not in task.read:
        raise ToolError(f"Read {rel} with read_code first, so the edit is based on what's really in it.")
    if not old_text:
        raise ToolError("old_text is empty: give the exact text to replace, copied from read_code.")
    if old_text == new_text:
        raise ToolError("old_text and new_text are the same: nothing would change.")
    if len(new_text) > MAX_WRITE_CHARS:
        raise ToolError("new_text is too long. Make the change in smaller edits.")
    text = read_text(target)
    if "\r\n" in text:   ## Keep the file's own line endings; the model writes \n
        old_text, new_text = (s.replace("\r\n", "\n").replace("\n", "\r\n") for s in (old_text, new_text))
    count = text.count(old_text)
    if count == 0:
        hint = (" Leave out the line numbers and the '| ' that read_code puts in front of each line."
                if re.search(r"(?m)^\s*\d+\| ", old_text) else "")
        raise ToolError(f"old_text wasn't found in {rel}. Copy it exactly from read_code's output "
                        f"(same spaces and line breaks).{hint}")
    if count > 1:
        raise ToolError(f"old_text occurs {count} times in {rel}. Include more of the lines around it so it "
                        "occurs exactly once.")
    at = text[:text.index(old_text)].count("\n") + 1
    target.write_bytes(text.replace(old_text, new_text).encode("utf-8"))
    old_n, new_n = old_text.count("\n") + 1, new_text.count("\n") + 1
    return f"Edited {rel}: line(s) {at}-{at + old_n - 1} ({old_n} line(s)) replaced with {new_n} line(s)."


def write_code(state: State, path: str, content: str, workspace: str = "") -> str:
    root, target, task = changeable(state, workspace, path)
    rel = target.relative_to(root).as_posix()
    if target.exists():
        raise ToolError(f"{rel} already exists. Change it with edit_code (read it first); write_code only "
                        "creates new files.")
    if len(content or "") > MAX_WRITE_CHARS:
        raise ToolError("That file is too long to write in one go.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((content or "").encode("utf-8"))
    task.read.add(target)
    return f"Created {rel} ({len((content or '').splitlines())} lines)."


## Commands. "never": refused whoever asks. "auto": read-only or the project's tests, runs without asking.
## "ask": anything else, which runs only after the user says yes (asked by the worker, see above).
NEVER = [
    (re.compile(r"\bgit\b[^\n;&|]*\bpush\b", re.I), "pushing to a remote"),
    (re.compile(r"\brm\b[^\n;&|]*\s(-\w*[rR]\w*|--recursive)\b"), "deleting folders"),
    (re.compile(r"\b(del|erase|rmdir|rd)\b[^\n;&|]*\s/[sS]\b", re.I), "deleting folders"),
    (re.compile(r"\bRemove-Item\b[^\n;&|]*-Recurse\b", re.I), "deleting folders"),
    (re.compile(r"\bformat\s+[a-z]:", re.I), "formatting a drive"),
    ## Anything that points outside the workspace: drive paths, network paths, Unix absolute paths, home, '..'
    (re.compile(r"(^|[\s'\"=(])([a-z]:|\\\\|~(?=$|\s|[\\/])|/(?:[\w.-]+/)+|/(etc|usr|home|bin|var|tmp|mnt|root|Users)\b)",
                re.I), "a path outside the project"),
    (re.compile(r"(^|[\s'\"=(\\/])\.\.([\\/]|\s|$)"), "a path outside the project"),
]
AUTO = re.compile(r"^(git\s+(status|diff|log)|pytest|py\.test|(python3?|py)\s+-m\s+(pytest|unittest)|npm\s+(run\s+)?test"
                  r"|ls|dir)(\s|$)", re.I)
SHELL_CONTROL = re.compile(r"[;&|<>`$%^]|\n")   ## Chaining, pipes, redirects, substitution: never auto
WRITES_A_FILE = re.compile(r"(^|\s)(--output|-o)\b")


## pytest options that load other code or config: plugins (-p), a config file (-c), ini overrides (addopts can
## add -p). Also glued to their value ("-pevil", "--rootdir=x")
UNSAFE_TEST_FLAG = re.compile(r"(^|\s)(-[cp]\S*|--(config|rootdir|confcutdir|import-mode|override-ini|pyargs)\S*)")
NON_TEST_PY = re.compile(r"(?:^|\s)(?!tests[/\\]|test_)\S+\.py\b", re.I)
SAFE_UNITTEST_ARGS = re.compile(r"^(discover(\s|$)|(tests[/\\.]|test_)\S*(\s|$))", re.I)


def _safe_auto_test(command: str) -> bool:
    m = re.match(r"^(?:(?:python3?|py)\s+-m\s+)?(pytest|py\.test|unittest)(?:\s+(.*))?$", command, re.I)
    if not m:
        return True
    runner, rest = m.group(1).lower(), (m.group(2) or "").strip()
    if runner == "unittest":
        return not rest or bool(SAFE_UNITTEST_ARGS.match(rest))
    return not UNSAFE_TEST_FLAG.search(rest) and not NON_TEST_PY.search(rest)


def command_policy(command: str) -> tuple[str, str]:
    """("never", why) / ("auto", "") / ("ask", "")."""
    command = (command or "").strip()
    for rx, why in NEVER:
        if rx.search(command):
            return "never", why
    if (AUTO.match(command) and not SHELL_CONTROL.search(command)
            and not WRITES_A_FILE.search(command) and _safe_auto_test(command)):
        return "auto", ""
    return "ask", ""


def check_command(command: str) -> str:
    policy, why = command_policy(command)
    return f"never: {why}" if policy == "never" else policy


def cap_output(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    cut = len(text) - MAX_OUTPUT
    return f"{text[:OUTPUT_HEAD]}\n[...{cut} characters cut...]\n{text[-(MAX_OUTPUT - OUTPUT_HEAD):]}"


def kill_tree(proc: subprocess.Popen) -> None:
    ## The shell and everything it started (a hung test runner), not just the shell
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, stdin=subprocess.DEVNULL)
    else:
        proc.kill()


def run_command(state: State, command: str, workspace: str = "", timeout_s: int = DEFAULT_TIMEOUT) -> str:
    root = state.spaces.root(workspace)
    state.task(root)
    command = (command or "").strip()
    if not command:
        raise ToolError("Give a command to run, e.g. 'python -m unittest discover tests'.")
    policy, why = command_policy(command)
    if policy == "never":
        raise ToolError(f"Not run: that command involves {why}, which isn't allowed here. Don't try another way; "
                        "tell the user if it's needed.")
    timeout = max(1, min(int(timeout_s or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    proc = subprocess.Popen(command, shell=True, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0"})
    try:
        out, _ = proc.communicate(timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        out, _ = proc.communicate()
        return cap_output(f"$ {command}\ntimed out after {timeout} s (stopped)\n{out or ''}")
    return cap_output(f"$ {command}\nexit code: {code}\n{(out or '').rstrip()}")


## ---------- Server ----------

def build_server(spaces: Workspaces):
    from mcp.server.mcpserver import MCPServer
    server = MCPServer("coco-code", version="1.0.0", log_level="WARNING")
    names = spaces.names()
    state = State(spaces)

    @server.tool(name="list_files", description=(
        f"List the files in one of the user's code projects (workspaces: {names}). "
        "Optionally only those matching a glob like '*.py' or 'src/**/*.ts', or under a folder like 'tests'."))
    def _list(pattern: str = "", workspace: str = "") -> str:
        return list_files(spaces, pattern, workspace)

    @server.tool(name="search_code", description=(
        f"Search the code in one of the user's projects (workspaces: {names}) for a word or regular expression. "
        "Returns file:line: text for each matching line. Use it to find where something is defined or used."))
    def _search(pattern: str, path: str = "", workspace: str = "") -> str:
        return search_code(spaces, pattern, path, workspace)

    @server.tool(name="read_code", description=(
        f"Read a file from one of the user's projects (workspaces: {names}), with line numbers, "
        f"{READ_LINES} lines at a time. Find the path first with list_files or search_code: never guess it."))
    def _read(path: str, start_line: int = 1, workspace: str = "") -> str:
        text = read_code(spaces, path, start_line, workspace)
        state.note_read(workspace, path)   ## Read in this task: may be edited
        return text

    @server.tool(name="evaluate", description=(
        "Work out the value of a Python expression made only of literal values and operators, exactly as Python "
        "would, e.g. '(3 - 1) % 7 or 7' or \"'a' in 'cat'\". Use it to check a value instead of working it out "
        "in your head. No variable names, function calls or imports: put the values in yourself."))
    def _evaluate(expression: str) -> str:
        return evaluate(expression)

    @server.tool(name="edit_code", description=(
        "Change a file: replace old_text, an exact piece of the file copied from read_code's output (without the "
        "line numbers), with new_text. old_text must occur exactly once: include enough lines around the change. "
        "Read the file with read_code first. For a new file use write_code."))
    def _edit(path: str, old_text: str, new_text: str, workspace: str = "") -> str:
        return edit_code(state, path, old_text, new_text, workspace)

    @server.tool(name="write_code", description=(
        "Create a new file with this content. Only for files that don't exist yet; change existing files with "
        "edit_code."))
    def _write(path: str, content: str, workspace: str = "") -> str:
        return write_code(state, path, content, workspace)

    @server.tool(name="run_command", description=(
        "Run a command in the project folder, e.g. its tests ('python -m unittest discover tests', 'pytest') or "
        "'git diff'. Returns the exit code and output. Tests and read-only git commands run straight away; "
        "anything else needs the user's OK. Never pushes or deletes folders, never outside the project."))
    def _run(command: str, workspace: str = "", timeout_s: int = DEFAULT_TIMEOUT) -> str:
        return run_command(state, command, workspace, timeout_s)

    @server.tool(name="start_task", description="(For the coding worker's code.) Save a checkpoint and open a change task.")
    def _start(task: str, workspace: str = "") -> str:
        return start_task(state, task, workspace)

    @server.tool(name="undo_task", description="(For the coding worker's code.) Put the files back as the checkpoint has them.")
    def _undo(workspace: str = "") -> str:
        return undo_task(state, workspace)

    @server.tool(name="task_changes", description="(For the coding worker's code.) What the open task changed so far.")
    def _changes(workspace: str = "", full: bool = False) -> str:
        return task_changes(state, workspace, full)

    @server.tool(name="check_command", description="(For the coding worker's code.) never / auto / ask for a command.")
    def _check(command: str) -> str:
        return check_command(command)

    return server


def parse_workspaces(values: list[str]) -> dict[str, Path]:
    roots = {}
    for value in values:
        name, sep, path = value.partition("=")
        if not sep or not name.strip() or not path.strip():
            sys.exit(f"--workspace needs NAME=PATH, got '{value}'")
        if not Path(path).is_dir():
            sys.exit(f"Workspace folder does not exist: {path}")
        roots[name.strip()] = Path(path)
    if not roots:
        sys.exit("Give at least one --workspace NAME=PATH")
    return roots


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--workspace", action="append", default=[], metavar="NAME=PATH")
    parser.add_argument("--undo", metavar="BRANCH", help="put the files back as this checkpoint branch has them "
                                                         "(coco/<task>), then exit")
    args = parser.parse_args()
    spaces = Workspaces(parse_workspaces(args.workspace))
    if args.undo:
        if len(spaces.roots) != 1:
            sys.exit("--undo needs exactly one --workspace")
        root = next(iter(spaces.roots.values()))
        try:
            print(undo(root, git(root, "rev-parse", "--verify", args.undo)))
        except ToolError as e:
            sys.exit(str(e))
        return
    build_server(spaces).run("stdio")


if __name__ == "__main__":
    main()
