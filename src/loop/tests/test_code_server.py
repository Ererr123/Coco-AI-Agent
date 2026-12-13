"""
Tests for code_server.py (phase 10, step 2) on throwaway folders: no model needed.

    python -m unittest tests.test_code_server -v     (from src/loop)
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servers"))
import code_server as cs  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402


def make_project(root: Path):
    files = {
        "app/main.py": "import util\n\ndef main():\n    return util.add(1, 2)\n",
        "app/util.py": "def add(a, b):\n    return a + b\n\nTOTAL = add(2, 3)\n",
        "tests/test_util.py": "from app.util import add\n",
        "README.md": "# Demo\nRun main.py\n",
        ".env": "API_KEY=supersecret\n",
        "keys/deploy.pem": "-----BEGIN KEY-----\n",
        "app/__pycache__/util.cpython-314.pyc": "junk",
        "node_modules/lib/index.js": "module.exports = add\n",
        "logo.png": "\x89PNG\x00\x00binary",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.outer = Path(self._tmp.name)
        self.root = self.outer / "demo"
        self.root.mkdir()
        make_project(self.root)
        (self.outer / "outside.txt").write_text("not yours", encoding="utf-8")
        self.ws = cs.Workspaces({"demo": self.root})

    def tearDown(self):
        self._tmp.cleanup()


class Paths(Base):
    def test_escapes_are_refused(self):
        for bad in ["../outside.txt", "app/../../outside.txt", str(self.outer / "outside.txt"),
                    "..\\outside.txt", "C:/Windows/win.ini"]:
            with self.assertRaises(ToolError, msg=bad):
                cs.read_code(self.ws, bad)

    def test_link_out_of_the_workspace_is_refused(self):
        try:
            os.symlink(self.outer / "outside.txt", self.root / "sneaky.txt")
        except OSError:
            self.skipTest("creating symlinks needs Developer Mode on Windows")
        with self.assertRaises(ToolError):
            cs.read_code(self.ws, "sneaky.txt")

    def test_secrets_are_refused(self):
        for secret in [".env", "keys/deploy.pem"]:
            with self.assertRaises(ToolError, msg=secret):
                cs.read_code(self.ws, secret)

    def test_project_name_prefix_and_backslashes_are_accepted(self):
        self.assertIn("def add", cs.read_code(self.ws, "demo/app/util.py"))
        self.assertIn("def add", cs.read_code(self.ws, "app\\util.py"))

    def test_workspace_choice(self):
        two = cs.Workspaces({"demo": self.root, "Other": self.outer})
        with self.assertRaises(ToolError):
            two.root("")                       ## Two workspaces: must say which
        self.assertEqual(two.root("other"), self.outer.resolve())   ## Any case
        with self.assertRaises(ToolError):
            two.root("nope")
        self.assertEqual(self.ws.root(""), self.root.resolve())     ## One workspace: the default


class ListFiles(Base):
    def test_skips_secrets_caches_and_dependencies(self):
        text = cs.list_files(self.ws)
        for rel in ["app/main.py", "app/util.py", "tests/test_util.py", "README.md"]:
            self.assertIn(rel, text)
        for rel in [".env", "deploy.pem", "__pycache__", "node_modules"]:
            self.assertNotIn(rel, text)

    def test_glob_and_folder(self):
        self.assertEqual(cs.list_files(self.ws, "*.py").count(".py"), 3)
        text = cs.list_files(self.ws, "app/**/*.py")
        self.assertIn("app/util.py", text)
        self.assertNotIn("tests/", text)
        self.assertIn("tests/test_util.py", cs.list_files(self.ws, "tests"))
        self.assertIn("No files match", cs.list_files(self.ws, "*.rs"))

    def test_respects_gitignore_in_a_repo(self):
        try:
            subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git not available")
        (self.root / ".gitignore").write_text("README.md\n", encoding="utf-8")
        text = cs.list_files(self.ws)
        self.assertNotIn("README.md", text)
        self.assertIn("app/util.py", text)

    def test_capped(self):
        for i in range(cs.MAX_FILES + 5):
            (self.root / f"gen/f{i:03}.txt").parent.mkdir(exist_ok=True)
            (self.root / f"gen/f{i:03}.txt").write_text("x", encoding="utf-8")
        text = cs.list_files(self.ws, "gen")
        self.assertIn("5 more", text)
        self.assertEqual(text.count("gen/f"), cs.MAX_FILES)


class ReadCode(Base):
    def test_numbered(self):
        text = cs.read_code(self.ws, "app/util.py")
        self.assertIn("app/util.py (4 lines)", text)
        self.assertIn("1| def add(a, b):", text)
        self.assertIn("4| TOTAL = add(2, 3)", text)

    def test_long_file_in_pieces(self):
        (self.root / "big.py").write_text("\n".join(f"x{i} = {i}" for i in range(1, 601)), encoding="utf-8")
        first = cs.read_code(self.ws, "big.py")
        self.assertIn(f"lines 1-{cs.READ_LINES} of 600", first)
        self.assertIn(f"start_line={cs.READ_LINES + 1}", first)
        last = cs.read_code(self.ws, "big.py", start_line=501)
        self.assertIn("lines 501-600 of 600", last)
        self.assertNotIn("Read on", last)
        with self.assertRaises(ToolError):
            cs.read_code(self.ws, "big.py", start_line=700)

    def test_refusals(self):
        for path in ["app", "nope.py", "logo.png"]:
            with self.assertRaises(ToolError, msg=path):
                cs.read_code(self.ws, path)


class SearchCode(Base):
    def test_finds_with_line_numbers(self):
        text = cs.search_code(self.ws, r"def add")
        self.assertIn("app/util.py:1: def add(a, b):", text)
        self.assertIn("1 match(es) in 1 file(s)", text)

    def test_smart_case(self):
        self.assertIn("TOTAL", cs.search_code(self.ws, "total"))           ## lowercase: any case
        self.assertIn("No matches", cs.search_code(self.ws, "Total"))      ## Mixed case: exact

    def test_never_searches_secrets_or_dependencies(self):
        self.assertIn("No matches", cs.search_code(self.ws, "supersecret"))
        self.assertNotIn("node_modules", cs.search_code(self.ws, "add"))

    def test_path_filter_and_bad_regex(self):
        self.assertNotIn("app/", cs.search_code(self.ws, "add", path="tests"))
        self.assertIn("plain text", cs.search_code(self.ws, "add("))
        with self.assertRaises(ToolError):
            cs.search_code(self.ws, "  ")

    def test_names_the_enclosing_function(self):
        (self.root / "app/shop.py").write_text(
            "UNITS = {'packs'}\n\n"
            "class Parser:\n"
            "    def norm(self, unit):\n"
            "        return {'packs': 'pack'}.get(unit, unit)\n\n"
            "def top():\n"
            "    if True:\n"
            "        x = 'packs'\n", encoding="utf-8")
        (self.root / "app/web.ts").write_text(
            "export async function load(url: string) {\n  const packs = await get(url);\n}\n", encoding="utf-8")
        text = cs.search_code(self.ws, "packs")
        self.assertIn("app/shop.py:1: UNITS", text)                       ## Top level: no scope
        self.assertIn("app/shop.py:5 (in Parser.norm): return", text)     ## Method inside a class
        self.assertIn("app/shop.py:9 (in top): x = 'packs'", text)        ## Nested block, same function
        self.assertIn("app/web.ts:2 (in load): const packs", text)        ## Not just Python
        self.assertIn("app/util.py:1: def add", cs.search_code(self.ws, "def add"))   ## A def line itself

    def test_capped(self):
        (self.root / "many.py").write_text("\n".join("hit()" for _ in range(cs.MAX_MATCHES + 7)), encoding="utf-8")
        text = cs.search_code(self.ws, "hit")
        self.assertIn("7 more matches", text)


class Evaluate(unittest.TestCase):
    def test_values_as_python_gives_them(self):
        for expr, want in [("(0 - 0) % 7 or 7", "7"), ("(4 - 2) % 7 or 7", "2"), ("(0 - 3) % 7", "4"),
                           ("'a' in 'cat'", "True"), ("1 if 0 else 'no'", "'no'"),
                           ("[1, 2, 3][1:]", "[2, 3]"), ("1 < 2 < 3", "True"), ("not ''", "True"), ("7 // 2", "3"),
                           ("0 and 5", "0"), ("{'a': 1}['a']", "1"), ("-2 ** 2", "-4")]:
            self.assertEqual(cs.evaluate(expr).split("->")[-1].strip(), want, expr)

    def test_errors_are_the_answer(self):
        self.assertIn("raises ZeroDivisionError", cs.evaluate("1 % 0"))
        self.assertIn("raises IndexError", cs.evaluate("[1][5]"))

    def test_nothing_can_run(self):
        for expr in ["__import__('os').system('echo hi')", "open('x')", "x + 1", "'a'.upper()", "(1).__class__",
                     "[i for i in (1, 2)]", "lambda: 1", "print(1)", "{**{}}"]:
            with self.assertRaises(cs.ToolError, msg=expr):
                cs.evaluate(expr)

    def test_no_runaway_sizes(self):
        for expr in ["9 ** 9999999", "'a' * 10 ** 9", "1 << 10 ** 9", "[0] * 10 ** 8", "'x' * 20000"]:
            with self.assertRaises(cs.ToolError, msg=expr):
                cs.evaluate(expr)
        for bad in ["", "1 +", "x" * 600]:
            with self.assertRaises(cs.ToolError, msg=bad[:20]):
                cs.evaluate(bad)


class Startup(unittest.TestCase):
    def test_bad_arguments_exit(self):
        for value in ["noequals", "=C:/x", "name=Z:/does/not/exist"]:
            with self.assertRaises(SystemExit, msg=value):
                cs.parse_workspaces([value])


## ---------- Changing code (step 4) ----------

GIT_ID = {"GIT_AUTHOR_NAME": "Palmtree", "GIT_AUTHOR_EMAIL": "palmtree@example.com",
          "GIT_COMMITTER_NAME": "Palmtree", "GIT_COMMITTER_EMAIL": "palmtree@example.com"}


def git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                       env={**os.environ, **GIT_ID}, check=True)
    return r.stdout.strip()


def make_repo(root: Path) -> None:
    files = {"app/util.py": "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n",
             "app/dup.py": "x = 1\nx = 1\n",
             "README.md": "# Demo\n",
             ".gitignore": "build/\n"}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")


class Changes(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.outer = Path(self._tmp.name)
        self.root = self.outer / "demo"
        self.root.mkdir()
        make_repo(self.root)
        self.state = cs.State(cs.Workspaces({"demo": self.root}))

    def tearDown(self):
        self._tmp.cleanup()

    def start(self, task="Fix the adder"):
        return cs.start_task(self.state, task)

    def read(self, rel):
        text = cs.read_code(self.state.spaces, rel)
        self.state.note_read("", rel)   ## What the server's read_code tool does after reading
        return text

    def text(self, rel):
        return (self.root / rel).read_bytes().decode("utf-8")

    ## --- tasks and checkpoints ---

    def test_no_change_without_a_task(self):
        with self.assertRaises(ToolError):
            cs.edit_code(self.state, "app/util.py", "a + b", "a - b")
        with self.assertRaises(ToolError):
            cs.write_code(self.state, "new.py", "x = 1\n")
        with self.assertRaises(ToolError):
            cs.run_command(self.state, "git status")

    def test_not_a_git_repo_is_refused(self):
        plain = self.outer / "plain"
        plain.mkdir()
        state = cs.State(cs.Workspaces({"plain": plain}))
        with self.assertRaises(ToolError) as e:
            cs.start_task(state, "anything")
        self.assertIn("git init", str(e.exception))

    def test_a_folder_inside_a_repo_is_not_its_own_repo(self):
        state = cs.State(cs.Workspaces({"app": self.root / "app"}))
        with self.assertRaises(ToolError):
            cs.start_task(state, "anything")

    def test_checkpoint_leaves_the_users_branch_and_index_alone(self):
        (self.root / "app/util.py").write_text("def add(a, b):\n    return b + a\n", encoding="utf-8")  ## Uncommitted
        git(self.root, "add", "app/util.py")                                                            ## ...and staged
        (self.root / "notes.txt").write_text("mine\n", encoding="utf-8")                                 ## Untracked
        status, head = git(self.root, "status", "--porcelain"), git(self.root, "rev-parse", "HEAD")
        text = self.start("Fix the adder!")
        self.assertIn("coco/fix-the-adder", text)
        self.assertEqual(git(self.root, "status", "--porcelain"), status)
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.root, "branch", "--show-current"), "main")
        ## The checkpoint holds the folder as it was, uncommitted and untracked work included
        self.assertEqual(git(self.root, "show", "coco/fix-the-adder:app/util.py"), "def add(a, b):\n    return b + a")
        self.assertEqual(git(self.root, "show", "coco/fix-the-adder:notes.txt"), "mine")

    def test_branch_names_dont_clash(self):
        self.start("Fix it")
        self.assertIn("coco/fix-it-2", self.start("Fix it"))

    def test_untracked_secrets_stay_out_of_the_checkpoint(self):
        (self.root / ".env").write_text("API_KEY=x\n", encoding="utf-8")
        self.start()
        files = git(self.root, "ls-tree", "-r", "--name-only", "coco/fix-the-adder").splitlines()
        self.assertNotIn(".env", files)
        self.assertIn("app/util.py", files)

    ## --- edit_code ---

    def test_edit_needs_a_read_first(self):
        self.start()
        with self.assertRaises(ToolError) as e:
            cs.edit_code(self.state, "app/util.py", "a + b", "b + a")
        self.assertIn("read_code first", str(e.exception))
        self.read("app/util.py")
        self.assertIn("Edited app/util.py", cs.edit_code(self.state, "app/util.py", "a + b", "b + a"))
        self.assertIn("return b + a", self.text("app/util.py"))

    def test_reads_dont_carry_over_to_the_next_task(self):
        self.start()
        self.read("app/util.py")
        self.start("Another task")
        with self.assertRaises(ToolError):
            cs.edit_code(self.state, "app/util.py", "a + b", "b + a")

    def test_old_text_must_occur_exactly_once(self):
        self.start()
        self.read("app/dup.py")
        with self.assertRaises(ToolError) as e:
            cs.edit_code(self.state, "app/dup.py", "x = 1", "x = 2")
        self.assertIn("2 times", str(e.exception))
        with self.assertRaises(ToolError) as e:
            cs.edit_code(self.state, "app/dup.py", "y = 1", "y = 2")
        self.assertIn("wasn't found", str(e.exception))
        self.assertEqual(self.text("app/dup.py"), "x = 1\nx = 1\n")    ## Untouched

    def test_line_numbers_copied_from_read_code_get_a_hint(self):
        self.start()
        self.read("app/util.py")
        with self.assertRaises(ToolError) as e:
            cs.edit_code(self.state, "app/util.py", "2|     return a + b", "2|     return b + a")
        self.assertIn("line numbers", str(e.exception))

    def test_keeps_windows_line_endings(self):
        (self.root / "win.py").write_bytes(b"a = 1\r\nb = 2\r\n")
        self.start()
        self.read("win.py")
        cs.edit_code(self.state, "win.py", "a = 1\nb = 2", "a = 1\nb = 3")
        self.assertEqual((self.root / "win.py").read_bytes(), b"a = 1\r\nb = 3\r\n")

    def test_edits_stay_in_the_workspace(self):
        (self.outer / "outside.py").write_text("x = 1\n", encoding="utf-8")
        self.start()
        for bad in ["../outside.py", str(self.outer / "outside.py"), ".git/config", ".env"]:
            with self.assertRaises(ToolError, msg=bad):
                cs.edit_code(self.state, bad, "x", "y")
            with self.assertRaises(ToolError, msg=bad):
                cs.write_code(self.state, bad.replace("outside.py", "new.py"), "x")
        self.assertEqual((self.outer / "outside.py").read_text(encoding="utf-8"), "x = 1\n")
        self.assertFalse((self.outer / "new.py").exists())

    def test_missing_file_points_to_write_code(self):
        self.start()
        with self.assertRaises(ToolError) as e:
            cs.edit_code(self.state, "app/nope.py", "x", "y")
        self.assertIn("write_code", str(e.exception))

    ## --- write_code ---

    def test_write_creates_new_files_only(self):
        self.start()
        self.assertIn("Created tests/test_new.py (2 lines)", cs.write_code(self.state, "tests/test_new.py", "x = 1\ny = 2\n"))
        with self.assertRaises(ToolError) as e:
            cs.write_code(self.state, "app/util.py", "gone")
        self.assertIn("edit_code", str(e.exception))
        self.assertIn("def add", self.text("app/util.py"))
        ## A file it created counts as read: it knows what's in it
        cs.edit_code(self.state, "tests/test_new.py", "y = 2", "y = 3")

    ## --- undo and changes ---

    def test_undo_puts_everything_back(self):
        (self.root / "notes.txt").write_text("mine\n", encoding="utf-8")       ## The user's, from before
        (self.root / "build").mkdir()
        (self.root / "build/out.bin").write_text("ignored\n", encoding="utf-8")  ## Ignored by git
        (self.root / ".env").write_text("API_KEY=x\n", encoding="utf-8")         ## Secret, not in the checkpoint
        before = {rel: self.text(rel) for rel in ("app/util.py", "notes.txt")}
        self.start()
        self.read("app/util.py")
        cs.edit_code(self.state, "app/util.py", "a + b", "a * b")
        cs.write_code(self.state, "app/new.py", "z = 3\n")
        self.assertIn("app/new.py", cs.task_changes(self.state))
        self.assertIn("app/util.py", cs.task_changes(self.state))
        self.assertIn("-    return a + b", cs.task_changes(self.state, full=True))
        text = cs.undo_task(self.state)
        self.assertIn("1 new file(s) removed", text)
        self.assertEqual({rel: self.text(rel) for rel in before}, before)
        self.assertFalse((self.root / "app/new.py").exists())
        self.assertTrue((self.root / "build/out.bin").exists())
        self.assertTrue((self.root / ".env").exists())
        with self.assertRaises(ToolError):    ## The task is closed
            cs.task_changes(self.state)

    def test_nothing_changed(self):
        self.start()
        self.assertEqual(cs.task_changes(self.state), "No files changed.")

    def test_undo_is_byte_exact_whatever_gits_line_ending_settings(self):
        (self.root / ".gitattributes").write_text("* text=auto\n", encoding="utf-8")
        (self.root / "lf.txt").write_bytes(b"one\ntwo\n")
        (self.root / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
        git(self.root, "config", "core.autocrlf", "true")
        self.start()
        self.read("lf.txt")
        self.read("crlf.txt")
        cs.edit_code(self.state, "lf.txt", "two", "2")
        cs.edit_code(self.state, "crlf.txt", "two", "2")
        cs.undo_task(self.state)
        self.assertEqual((self.root / "lf.txt").read_bytes(), b"one\ntwo\n")
        self.assertEqual((self.root / "crlf.txt").read_bytes(), b"one\r\ntwo\r\n")

    def test_undo_from_the_command_line(self):
        self.start("Rename")
        self.read("app/util.py")
        cs.edit_code(self.state, "app/util.py", "def add", "def plus")
        server = Path(cs.__file__)
        r = subprocess.run([sys.executable, str(server), "--workspace", f"demo={self.root}", "--undo", "coco/rename"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("def add", self.text("app/util.py"))

    ## --- run_command ---

    def test_runs_in_the_workspace_with_exit_code(self):
        self.start()
        ## Plain `python`: an absolute path to the interpreter is "outside the project" (never-list)
        out = cs.run_command(self.state, 'python -c "import os; print(os.getcwd())"')
        self.assertIn("exit code: 0", out)
        self.assertIn("demo", out)
        self.assertIn("exit code: 3", cs.run_command(self.state, 'python -c "raise SystemExit(3)"'))

    def test_never_list_is_refused_here(self):
        self.start()
        for bad in ["git push origin main", "git -C . push", "rm -rf app", "del /s /q app", "rmdir /S app",
                    "type ..\\secret.txt", "cat ../outside.py", "copy C:\\Windows\\win.ini .", "ls ~/"]:
            with self.assertRaises(ToolError, msg=bad):
                cs.run_command(self.state, bad)

    def test_timeout_stops_it(self):
        self.start()
        out = cs.run_command(self.state, 'python -c "import time; time.sleep(30)"', timeout_s=1)
        self.assertIn("timed out after 1 s", out)

    def test_long_output_keeps_the_end(self):
        out = cs.cap_output("start\n" + "x" * 20_000 + "\nFAILED: test_add")
        self.assertLessEqual(len(out), cs.MAX_OUTPUT + 100)
        self.assertTrue(out.startswith("start"))
        self.assertTrue(out.endswith("FAILED: test_add"))
        self.assertIn("characters cut", out)


class CommandPolicy(unittest.TestCase):
    def test_auto(self):
        for cmd in ["git status", "git diff", "git diff HEAD~1 -- app", "git log --oneline", "pytest", "pytest -k add",
                    "python -m pytest tests", "python -m unittest discover tests", "py -m unittest", "npm test",
                    "npm run test", "ls", "dir", "dir /b"]:
            self.assertEqual(cs.command_policy(cmd), ("auto", ""), cmd)

    def test_ask(self):
        for cmd in ["python app/main.py", "pip install requests", "git commit -am x", "git checkout -b x",
                    "pytest && echo hi", "git status; rm x", "git diff > out.txt", "git diff --output=x.txt",
                    "npm install", "echo %PATH%", "ls | more", "make"]:
            self.assertEqual(cs.command_policy(cmd), ("ask", ""), cmd)

    def test_never(self):
        for cmd in ["git push", "git push --force origin main", "git -C . push", "pytest && git push",
                    "rm -r build", "rm -rf /", "rm -fr x", "rm --recursive x", "del /s x", "rd /s /q x",
                    "Remove-Item -Recurse x", "format c:", "cat ../x", "type ..\\x", "ls /etc", "cat /home/a/b",
                    "copy C:/Windows/x .", "dir \\\\server\\share", "cd .. && ls", "cat ~/.ssh/id_rsa"]:
            self.assertEqual(cs.command_policy(cmd)[0], "never", cmd)

    def test_urls_and_ranges_are_not_paths(self):
        self.assertNotEqual(cs.command_policy("git log a..b")[0], "never")
        self.assertNotEqual(cs.command_policy("curl https://example.com/x/y")[0], "never")

    def test_arbitrary_test_targets_and_bare_paths_are_caught(self):
        self.assertEqual(cs.command_policy("python -m unittest some_module"), ("ask", ""))
        self.assertEqual(cs.command_policy("pytest app/main.py"), ("ask", ""))
        self.assertEqual(cs.command_policy("pytest -c evil.ini"), ("ask", ""))
        for cmd in ("pytest -pevil", "pytest -cevil.ini", "pytest --override-ini=addopts=-pevil", "pytest --rootdir=x"):
            self.assertEqual(cs.command_policy(cmd), ("ask", ""), cmd)
        self.assertEqual(cs.command_policy("pytest tests/test_parse.py -q"), ("auto", ""))
        self.assertEqual(cs.command_policy("ls ~")[0], "never")
        self.assertEqual(cs.command_policy("type C:secret.txt")[0], "never")


if __name__ == "__main__":
    unittest.main()
