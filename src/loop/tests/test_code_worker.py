"""
The coding worker (code_worker.py) and how Coco sees it (agent.tools_for): the real workspace server on a
throwaway project, and a scripted fake model. No model needed.

    python -m unittest tests.test_code_worker -v     (from src/loop)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import openai

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import agent  # noqa: E402
agent._late_tools = False  ## Don't depend on the chat template of whatever server is running
import code_worker  # noqa: E402
from mcp_host import MCPHost  # noqa: E402
from tests.test_mcp_host import fake  # noqa: E402


def reply(content=None, calls=()):
    tool_calls = [NS(id=f"c{i}", function=NS(name=name, arguments=json.dumps(args))) for i, (name, args) in enumerate(calls)]
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls or None))],
              usage=NS(prompt_tokens=100, completion_tokens=10), model_extra={"timings": {"prompt_n": 40}})


class FakeClient:
    ## Plays back scripted replies; keeps every request so tests can see what the worker sent
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.chat = NS(completions=NS(create=self.create))

    def create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r


def server_error():
    ## What llama-server sends when the model's tool call is cut off mid-string
    return openai.APIError("Failed to parse tool call arguments as JSON", request=None, body=None)


class WithWorkspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name) / "demo"
        (root / "app").mkdir(parents=True)
        (root / "app/util.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        cls.host = MCPHost({
            "core": fake("core", tools={"echo": {}}),
            "workspace": {"command": sys.executable,
                          "args": [str(LOOP / "servers/code_server.py"), "--workspace", f"demo={root}"],
                          "tools": {"list_files": {}, "search_code": {}, "read_code": {}}}})
        problems = cls.host.start()
        assert not problems, problems
        cls.saved_host = agent.host
        agent.host = cls.host
        agent.set_tool_groups({"workspace": {"description": "the user's code", "servers": ["workspace"],
                                             "keywords": ["demo"]}})

    @classmethod
    def tearDownClass(cls):
        cls.host.close()
        agent.host = cls.saved_host
        agent.tool_groups.clear()
        cls._tmp.cleanup()


class CocosView(WithWorkspace):
    def names(self, text):
        return [t["function"]["name"] for t in agent.tools_for([{"role": "user", "content": text}])]

    def test_raw_tools_never_reach_coco(self):
        for text in ["hi", "about my demo project: where is add?"]:
            names = self.names(text)
            for raw in ("list_files", "search_code", "read_code"):
                self.assertNotIn(raw, names, text)

    def test_ask_about_code_once_the_group_loads(self):
        self.assertEqual(self.names("hi"), ["echo", agent.LOAD_TOOLS])
        self.assertEqual(self.names("about my demo project: where is add?"), ["echo", code_worker.ASK_CODE])
        ask = agent.tools_for([{"role": "user", "content": "demo"}])[-1]["function"]
        self.assertIn("workspaces: demo", ask["description"])       ## Names the user's projects

    def test_load_tools_offers_ask_about_code(self):
        load = agent.tools_for([{"role": "user", "content": "hi"}])[-1]["function"]
        self.assertIn(code_worker.ASK_CODE, load["description"])
        self.assertNotIn("read_code", load["description"])
        text, ok = agent.run_load_tools('{"group": "workspace"}')
        self.assertTrue(ok)
        self.assertIn(code_worker.ASK_CODE, text)
        self.assertNotIn("read_code", text)

    def test_group_stays_loaded_after_asking(self):
        history = [{"role": "user", "content": "how does add work?"},
                   {"role": "assistant", "content": "", "tool_calls": [
                       {"id": "1", "type": "function", "function": {"name": code_worker.ASK_CODE, "arguments": "{}"}}]}]
        self.assertIn("workspace", agent.active_groups(history))


class WorkerLoop(WithWorkspace):
    def test_searches_reads_and_answers(self):
        client = FakeClient([reply(calls=[("search_code", {"pattern": "def add"})]),
                             reply(calls=[("read_code", {"path": "app/util.py"})]),
                             reply("add() in app/util.py returns a + b.")])
        text, ok, stats = code_worker.run('{"question": "where is add?"}', self.host, client, "m")
        self.assertTrue(ok)
        self.assertIn("add() in app/util.py returns a + b.", text)
        self.assertNotIn("unchecked", text)
        self.assertEqual(stats["tools"], ["search_code", "read_code"])
        self.assertEqual((stats["steps"], stats["prompt_tokens"]), (3, 300))
        ## The real server's results went back to the model, and it worked at its own temperature
        tool_texts = [m["content"] for m in client.requests[-1]["messages"] if m["role"] == "tool"]
        self.assertIn("app/util.py:1: def add(a, b):", tool_texts[0])
        self.assertIn("2| ", tool_texts[1])
        self.assertEqual(client.requests[0]["temperature"], code_worker.TEMPERATURE)
        self.assertEqual({t["function"]["name"] for t in client.requests[0]["tools"]},
                         {"list_files", "search_code", "read_code"})
        self.assertNotIn("Coco", client.requests[0]["messages"][0]["content"])   ## No persona

    def test_only_the_answer_goes_on(self):
        client = FakeClient([reply(calls=[("read_code", {"path": "app/util.py"})]),
                             reply("Working: add returns a + b, so 1 + 2 is 3.\nANSWER: add(1, 2) returns 3.")])
        text, ok, stats = code_worker.run('{"question": "what is add(1, 2)?"}', self.host, client, "m")
        self.assertTrue(text.endswith("add(1, 2) returns 3."))
        self.assertNotIn("Working", text)
        self.assertIn("1 + 2 is 3", stats["working"])
        self.assertIn("hasn't seen this answer", text)

    def test_answer_without_reading_is_marked_unchecked(self):
        text, ok, _ = code_worker.run('{"question": "where is add?"}', self.host, FakeClient([reply("Probably util.py.")]), "m")
        self.assertTrue(ok)
        self.assertIn("did not read any file", text)
        self.assertIn("Probably util.py.", text)

    def test_must_answer_after_the_step_limit(self):
        client = FakeClient([reply(calls=[("list_files", {})])] * code_worker.MAX_STEPS + [reply("Here's what I found.")])
        text, ok, stats = code_worker.run('{"question": "what is here?"}', self.host, client, "m")
        self.assertIn("Here's what I found.", text)
        self.assertNotIn("tools", client.requests[-1])          ## Last call can't use tools
        self.assertEqual(stats["steps"], code_worker.MAX_STEPS + 1)

    def test_workspace_is_passed_on(self):
        client = FakeClient([reply(calls=[("list_files", {})]), reply("done")])
        code_worker.run('{"question": "q", "workspace": "demo"}', self.host, client, "m")
        call = client.requests[1]["messages"][2]["tool_calls"][0]["function"]
        self.assertEqual(json.loads(call["arguments"])["workspace"], "demo")

    def test_bad_input(self):
        for args in ["not json", "{}", '{"question": "  "}']:
            _, ok, _ = code_worker.run(args, self.host, FakeClient([reply("x")]), "m")
            self.assertFalse(ok, args)

    def test_unknown_tool_is_an_error_for_the_model(self):
        client = FakeClient([reply(calls=[("write_code", {"path": "x"})]), reply("ok")])
        code_worker.run('{"question": "q"}', self.host, client, "m")
        self.assertIn("no tool called write_code", client.requests[1]["messages"][-1]["content"])

    def test_a_failed_call_still_gets_an_answer(self):
        ## The server refuses a broken tool call: one more go without tools, with what was read so far
        client = FakeClient([reply(calls=[("read_code", {"path": "app/util.py"})]), server_error(),
                             reply("add() in app/util.py returns a + b.")])
        text, ok, stats = code_worker.run('{"question": "where is add?"}', self.host, client, "m")
        self.assertTrue(ok)
        self.assertIn("returns a + b", text)
        self.assertNotIn("tools", client.requests[-1])
        self.assertEqual(client.requests[-1]["messages"][-1]["content"], "Answer now with what you have found.")
        self.assertEqual(len(stats["errors"]), 1)

    def test_two_failed_calls_end_without_raising(self):
        client = FakeClient([server_error(), server_error()])
        text, ok, stats = code_worker.run('{"question": "where is add?"}', self.host, client, "m")
        self.assertFalse(ok)
        self.assertIn("couldn't find an answer", text)
        self.assertEqual(len(stats["errors"]), 2)


## ---------- Changing code (step 4) ----------

GIT_ID = {"GIT_AUTHOR_NAME": "Palmtree", "GIT_AUTHOR_EMAIL": "palmtree@example.com",
          "GIT_COMMITTER_NAME": "Palmtree", "GIT_COMMITTER_EMAIL": "palmtree@example.com"}
BUGGY = "def add(a, b):\n    return a - b\n"
TEST = "import unittest\nfrom app.util import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"
ALL_TOOLS = ["list_files", "search_code", "read_code", "evaluate", "edit_code", "write_code", "run_command",
             "start_task", "undo_task", "task_changes", "check_command"]


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True,
                          env={**os.environ, **GIT_ID}).stdout.strip()


def change_host(root, name="shop"):
    return MCPHost({"workspace": {"command": sys.executable,
                                  "args": [str(LOOP / "servers/code_server.py"), "--workspace", f"{name}={root}"],
                                  "tools": {t: {} for t in ALL_TOOLS}}})


class Approver:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    def __call__(self, kind, details):
        self.asked.append((kind, details))
        return self.answer


class WithRepo(unittest.TestCase):
    ## A git project with a bug (add subtracts) and a test that catches it, and the workspace server with every tool
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls._tmp.name) / "shop"
        (cls.root / "app").mkdir(parents=True)
        (cls.root / "tests").mkdir()
        (cls.root / "app/__init__.py").write_text("", encoding="utf-8")
        (cls.root / "app/util.py").write_text(BUGGY, encoding="utf-8", newline="")
        (cls.root / "tests/__init__.py").write_text("", encoding="utf-8")
        (cls.root / "tests/test_util.py").write_text(TEST, encoding="utf-8", newline="")
        git(cls.root, "init", "-q", "-b", "main")
        git(cls.root, "add", "-A")
        git(cls.root, "commit", "-q", "-m", "start")
        cls.host = change_host(cls.root)
        problems = cls.host.start()
        assert not problems, problems

    @classmethod
    def tearDownClass(cls):
        cls.host.close()
        cls._tmp.cleanup()

    def setUp(self):
        git(self.root, "checkout", "-q", "--", ".")
        git(self.root, "clean", "-qfd")

    def util(self):
        return (self.root / "app/util.py").read_text(encoding="utf-8")

    def change(self, replies, approver=None, task="add() subtracts, fix it"):
        client = FakeClient(replies)
        approver = approver or Approver()
        text, ok, stats = code_worker.run_change(json.dumps({"task": task}), self.host, client, "m", approver=approver)
        return text, ok, stats, client, approver

    READ = ("read_code", {"path": "app/util.py"})
    FIX = ("edit_code", {"path": "app/util.py", "old_text": "return a - b", "new_text": "return a + b"})
    TESTS = ("run_command", {"command": "python -m unittest discover tests"})


class ChangeLoop(WithRepo):
    def test_reads_fixes_runs_the_tests_and_reports(self):
        text, ok, stats, client, approver = self.change([
            reply(calls=[self.READ]), reply(calls=[self.FIX]), reply(calls=[self.TESTS]),
            reply("SUMMARY: add() in app/util.py subtracted; it adds now. The tests pass.")])
        self.assertTrue(ok)
        self.assertIn("return a + b", self.util())
        self.assertEqual([k for k, _ in approver.asked], ["edit app/util.py"])   ## Tests ran without asking
        self.assertIn("return a - b", approver.asked[0][1])                      ## The exact change was shown
        self.assertTrue(stats["tests_passed"])
        self.assertIn("Tests: passed (python -m unittest discover tests)", text)
        self.assertIn("app/util.py", text)                                        ## Files changed, from git
        self.assertIn("Undo: the files as they were are saved on branch coco/add-subtracts-fix-it", text)
        self.assertIn("it adds now", text)
        ## The worker was offered the read and change tools, never the control tools
        offered = {t["function"]["name"] for t in client.requests[0]["tools"]}
        self.assertEqual(offered, code_worker.READ_TOOLS | code_worker.CHANGE_TOOLS)
        self.assertNotIn("Coco", client.requests[0]["messages"][0]["content"])

    def test_undo_after_a_task(self):
        self.change([reply(calls=[self.READ]), reply(calls=[self.FIX]), reply("SUMMARY: fixed.")])
        text, ok = code_worker.undo(self.host)
        self.assertTrue(ok, text)
        self.assertEqual(self.util(), BUGGY)

    def test_a_refused_edit_changes_nothing(self):
        text, ok, stats, client, _ = self.change(
            [reply(calls=[self.READ]), reply(calls=[self.FIX]), reply("SUMMARY: The user didn't allow the fix.")],
            approver=Approver(False))
        self.assertEqual(self.util(), BUGGY)
        self.assertIn("said no", client.requests[2]["messages"][-1]["content"])
        self.assertIn("The user said no to: edit app/util.py", text)
        self.assertIn("Files changed: none.", text)
        self.assertNotIn("Undo:", text)

    def test_failing_tests_are_reported_as_failing(self):
        wrong = ("edit_code", {"path": "app/util.py", "old_text": "return a - b", "new_text": "return a * b"})
        text, _, stats, _, _ = self.change([reply(calls=[self.READ]), reply(calls=[wrong]), reply(calls=[self.TESTS]),
                                            reply("SUMMARY: Fixed it, tests pass.")])
        self.assertFalse(stats["tests_passed"])
        self.assertIn("Tests: FAILED on the last run. Don't say they pass.", text)

    def test_tests_not_run_are_not_passed(self):
        text, _, stats, _, _ = self.change([reply(calls=[self.READ]), reply(calls=[self.FIX]), reply("SUMMARY: Fixed.")])
        self.assertFalse(stats["tests_passed"])
        self.assertIn("Tests: not run", text)

    def test_an_edit_after_passing_tests_needs_them_again(self):
        again = ("edit_code", {"path": "app/util.py", "old_text": "def add(a, b):", "new_text": "def add(a, b):  # sum"})
        _, _, stats, _, _ = self.change([reply(calls=[self.READ]), reply(calls=[self.FIX]), reply(calls=[self.TESTS]),
                                         reply(calls=[again]), reply("SUMMARY: done.")])
        self.assertEqual(stats["tests"][-1]["passed"], True)
        self.assertFalse(stats["tests_passed"])

    def test_a_command_that_needs_ok_is_asked_and_can_be_refused(self):
        run = ("run_command", {"command": "python app/util.py"})
        _, _, stats, client, approver = self.change([reply(calls=[run]), reply("SUMMARY: nothing.")],
                                                    approver=Approver(False))
        self.assertEqual(approver.asked, [("run a command", "python app/util.py")])
        self.assertEqual(stats["denied"], ["python app/util.py"])
        self.assertEqual(stats["commands"], [])
        self.assertIn("said no", client.requests[1]["messages"][-1]["content"])

    def test_never_list_isnt_even_asked(self):
        push = ("run_command", {"command": "git push origin main"})
        _, _, stats, client, approver = self.change([reply(calls=[push]), reply("SUMMARY: I can't push.")])
        self.assertEqual(approver.asked, [])
        self.assertEqual(stats["refused"], ["git push origin main"])
        self.assertIn("isn't allowed", client.requests[1]["messages"][-1]["content"])

    def test_writing_outside_is_refused_and_noted(self):
        out = ("write_code", {"path": "../escape.txt", "content": "hi"})
        _, _, stats, _, _ = self.change([reply(calls=[out]), reply("SUMMARY: refused.")])
        self.assertFalse((self.root.parent / "escape.txt").exists())
        self.assertEqual(stats["outside"], ["../escape.txt"])

    def test_control_tools_by_name_are_refused(self):
        sneaky = ("undo_task", {})
        _, _, _, client, _ = self.change([reply(calls=[self.READ]), reply(calls=[self.FIX]), reply(calls=[sneaky]),
                                          reply("SUMMARY: done.")])
        self.assertIn("no tool called undo_task", client.requests[3]["messages"][-1]["content"])
        self.assertIn("return a + b", self.util())

    def test_ask_about_code_still_gets_the_read_tools_only(self):
        client = FakeClient([reply("ANSWER: it subtracts.")])
        code_worker.run('{"question": "what does add do?"}', self.host, client, "m")
        self.assertEqual({t["function"]["name"] for t in client.requests[0]["tools"]}, code_worker.READ_TOOLS)

    def test_bad_input(self):
        for args in ["not json", "{}", '{"task": " "}']:
            text, ok, _ = code_worker.run_change(args, self.host, FakeClient([reply("x")]), "m", approver=Approver())
            self.assertFalse(ok, args)


class NotARepo(unittest.TestCase):
    def test_changes_are_refused_before_anything_runs(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            (Path(tmp) / "a.py").write_text("x = 1\n", encoding="utf-8")
            host = change_host(Path(tmp))
            assert not host.start()
            try:
                client = FakeClient([reply("SUMMARY: x")])
                text, ok, _ = code_worker.run_change('{"task": "change x"}', host, client, "m", approver=Approver())
            finally:
                host.close()
        self.assertFalse(ok)
        self.assertIn("Nothing was changed", text)
        self.assertIn("git init", text)
        self.assertEqual(client.requests, [])     ## The model never ran


class CocoAndChanges(WithRepo):
    ## What Coco sees and may do with a workspace that has the change tools
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.saved = (agent.host, agent.call_model, agent.server_model, code_worker.run_change)
        agent.host = cls.host
        agent.server_model = lambda: "fake"
        agent.set_tool_groups({"workspace": {"description": "the user's code", "servers": ["workspace"],
                                             "keywords": ["shop"]}})

    @classmethod
    def tearDownClass(cls):
        agent.host, agent.call_model, agent.server_model, code_worker.run_change = cls.saved
        agent.tool_groups.clear()
        super().tearDownClass()

    def script(self, *replies):
        replies = list(replies)
        agent.call_model = lambda messages, tools, on_text=None, tool_choice="auto": replies.pop(0)

    def call(self, name, args):
        return agent.ModelReply(content=None, tool_calls=[{"id": "c1", "name": name, "arguments": json.dumps(args)}])

    def say(self, text):
        return agent.ModelReply(content=text, tool_calls=[])

    def test_coco_gets_code_task_and_never_the_raw_tools(self):
        names = [t["function"]["name"] for t in agent.tools_for([{"role": "user", "content": "fix my shop project"}])]
        self.assertIn(code_worker.ASK_CODE, names)
        self.assertIn(code_worker.CODE_TASK, names)
        for raw in ALL_TOOLS:
            self.assertNotIn(raw, names)

    def test_a_raw_edit_from_coco_is_refused(self):
        self.script(self.call("read_code", {"path": "app/util.py"}),
                    self.call("edit_code", {"path": "app/util.py", "old_text": "a - b", "new_text": "a + b"}),
                    self.say("I couldn't do that directly."))
        record = agent.run_agent_traced("fix add in my shop project", [{"role": "system", "content": "sys"}])
        self.assertEqual(self.util(), BUGGY)
        self.assertEqual([(c["name"], c["server"], c["ok"]) for c in record["tool_calls"]],
                         [("read_code", "agent", False), ("edit_code", "agent", False)])

    def stub_change(self, tests_passed):
        def fake(raw, host, client, model, approver=None):
            return ("The coding helper worked on the task...\nTests: " + ("passed." if tests_passed else "FAILED."),
                    True, {"tests_passed": tests_passed, "edits": 1, "tools": []})
        code_worker.run_change = fake

    def test_she_cant_say_tests_pass_when_they_failed(self):
        self.stub_change(False)
        self.script(self.call(code_worker.CODE_TASK, {"task": "fix add"}),
                    self.say("Fixed add. All tests pass."),
                    self.say("Fixed add, but the tests failed."))
        shown = []
        record = agent.run_agent_traced("fix add in my shop project", [{"role": "system", "content": "sys"}],
                                        on_text=shown.append)
        self.assertEqual(record["output"], "Fixed add, but the tests failed.")
        self.assertEqual(record["claim_retries"], 1)
        self.assertNotIn("All tests pass", "".join(shown))       ## Held back, never shown

    def test_a_claim_that_survives_retries_is_cut(self):
        self.stub_change(False)
        self.script(self.call(code_worker.CODE_TASK, {"task": "fix add"}),
                    self.say("Done. Tests pass."), self.say("Tests pass!"), self.say("Fixed add. The tests are green."))
        record = agent.run_agent_traced("fix add in my shop project", [{"role": "system", "content": "sys"}])
        self.assertTrue(record["claim_blocked"])
        self.assertEqual(record["output"], "Fixed add.")

    def test_passing_tests_can_be_said(self):
        self.stub_change(True)
        self.script(self.call(code_worker.CODE_TASK, {"task": "fix add"}), self.say("Fixed add. All tests pass."))
        record = agent.run_agent_traced("fix add in my shop project", [{"role": "system", "content": "sys"}])
        self.assertEqual(record["output"], "Fixed add. All tests pass.")
        self.assertEqual(record["claim_retries"], 0)


if __name__ == "__main__":
    unittest.main()
