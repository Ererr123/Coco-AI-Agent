"""
The three fixes for her slowest replies (2026-12-18):
  - web pages cut to the parts about the question (page_focus, mcp_host "focus_chars")
  - tools loaded mid-chat shown where they loaded, so the top of the prompt never changes (late tools)
  - her place in the conversation saved to disk and loaded back after the server sleeps

    python -m unittest tests.test_speed_fixes -v     (from src/loop)
"""
import json
import sys
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP), str(LOOP / "evals")]
import agent  # noqa: E402
import page_focus  # noqa: E402
from mcp_host import MCPHost  # noqa: E402
from tests.test_mcp_host import fake  # noqa: E402

FILLER = ("The museum shop sells postcards, mugs and tote bags. Parking is available behind the building "
          "on weekends. School groups should book two weeks ahead through the education office. ")


def page(answer_at: int, paragraphs: int = 60) -> str:
    parts = ["# Riverside Museum\n\nA small museum about the history of the river valley, open since 1952."]
    for i in range(paragraphs):
        parts.append(f"## Section {i}\n\n" + (
            "Opening hours: the museum is open Tuesday to Sunday, 10am to 5pm. Closed on Mondays."
            if i == answer_at else FILLER))
    return "\n\n".join(parts)


class PageFocus(unittest.TestCase):
    def test_short_pages_are_untouched(self):
        self.assertEqual(page_focus.focus("short page", "anything", 3500), "short page")

    def test_keeps_the_opening_and_the_part_that_answers(self):
        text = page(answer_at=45)
        out = page_focus.focus(text, "what are the riverside museum opening hours on monday", 3500)
        self.assertIn("A small museum about the history", out)   ## The opening
        self.assertIn("Closed on Mondays", out)                  ## Deep in the page, still found
        self.assertLess(len(out), 3800)
        self.assertIn("[...]", out)
        self.assertIn(f"of {len(page_focus.clean(text)):,} characters", out)

    def test_parts_stay_in_page_order(self):
        text = page(answer_at=45).replace("## Section 10\n\n" + FILLER, "## Section 10\n\nTickets cost 8 dollars.")
        out = page_focus.focus(text, "museum opening hours and ticket price dollars", 3500)
        self.assertLess(out.index("Tickets cost"), out.index("Opening hours"))

    def test_no_match_falls_back_to_a_plain_cut(self):
        text = page(answer_at=45)
        out = page_focus.focus(text, "zebra quantum", 2000)
        self.assertTrue(out.startswith(page_focus.clean(text)[:2000]))
        self.assertIn("cut off at 2000", out)

    def test_link_addresses_are_dropped(self):
        text = "# Title\n\n" + "\n".join(f"* [Item {i}](https://example.com/a/very/long/path/{i} \"tip\")"
                                       for i in range(400))
        out = page_focus.focus(text, "item 7", 100000)
        self.assertIn("* Item 7", out)
        self.assertNotIn("https://", out)

    def test_menus_lose_to_running_text(self):
        menu = "\n".join(f"* News {i}" for i in range(80))
        story = ("The council voted on Tuesday to extend the late-night bus service to the airport, "
                 "starting next month, after two years of complaints from night-shift workers. ") * 3
        text = f"{menu}\n\n# News\n\n" + "\n\n".join([FILLER * 2] * 30 + [story] + [FILLER * 2] * 30)
        out = page_focus.focus(text, "latest news about the airport bus", 1500)
        self.assertIn("airport", out)
        self.assertNotIn("* News 40", out)

    def test_one_huge_paragraph_is_still_split(self):
        text = "Intro line.\n" + ". ".join(f"Sentence {i} about nothing much" for i in range(800)) + \
               ". The secret code word is pineapple. " + ". ".join("More filler here" for _ in range(300))
        out = page_focus.focus(text, "what is the secret code word", 3000)
        self.assertIn("pineapple", out)
        self.assertLess(len(out), 3300)


class HostFocus(unittest.TestCase):
    def test_a_focus_tool_is_cut_to_the_question(self):
        text = page(answer_at=50)
        with MCPHost({"fake": fake(tools={"echo": {"focus_chars": 2500}, "add": {}})}) as host:
            result = host.call("echo", json.dumps({"text": text}), focus="museum opening hours")
            self.assertTrue(result.ok)
            self.assertIn("Closed on Mondays", result.text)
            self.assertLess(len(result.text), 2900)

    def test_other_tools_are_not_cut(self):
        with MCPHost({"fake": fake(tools={"echo": {}})}) as host:
            result = host.call("echo", json.dumps({"text": page(answer_at=50)}), focus="museum opening hours")
            self.assertGreater(len(result.text), 10000)

    def test_page_question_has_the_message_and_the_searches(self):
        turn = [{"role": "assistant", "content": "", "tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "web_search",
                                                         "arguments": '{"query": "riverside museum hours"}'}}]}]
        self.assertEqual(agent.page_question("when can I go?", turn), "when can I go? riverside museum hours")


class LateTools(unittest.TestCase):
    ## With her server's template (header_tools), loading a group must never change what came before it
    @classmethod
    def setUpClass(cls):
        cls.saved = (agent.host, agent._late_tools)
        cls.host = MCPHost({"core": fake("core", tools={"echo": {}}),
                            "mail": fake("mail", tools={"add": {}}),
                            "code": fake("code", tools={"list_dir": {"name": "find_docs"}})})
        cls.host.start()
        agent.host = cls.host
        agent.set_tool_groups({
            "email": {"description": "the user's mail", "servers": ["mail"], "keywords": ["email", "inbox"]},
            "coding": {"description": "programming help", "servers": ["code"], "keywords": ["c++"]},
        })

    @classmethod
    def tearDownClass(cls):
        cls.host.close()
        agent.host, agent._late_tools = cls.saved
        agent.tool_groups.clear()

    def setUp(self):
        agent._late_tools = True

    def names(self, tools):
        return [t["function"]["name"] for t in tools]

    def notices(self, messages):
        return [m["content"] for m in messages[1:] if m["role"] == "system"]  ## [0] is her instructions

    def test_header_is_the_ungrouped_tools_and_load_tools(self):
        self.assertEqual(agent.header_tool_names(), ["echo", agent.LOAD_TOOLS])
        self.assertEqual(agent.template_kwargs()["header_tools"], ["echo", agent.LOAD_TOOLS])

    def test_load_tools_offers_every_group_even_when_loaded(self):
        tools = agent.tools_for([{"role": "user", "content": "check my email"}])
        self.assertEqual(self.names(tools), ["echo", "add", agent.LOAD_TOOLS])
        load = tools[-1]["function"]
        self.assertEqual(load["parameters"]["properties"]["group"]["enum"], ["email", "coding"])

    def test_a_keyword_shows_the_tools_right_after_that_message(self):
        history = [{"role": "system", "content": "You are Coco."},
                   {"role": "user", "content": "hi"}, {"role": "assistant", "content": "hey"},
                   {"role": "user", "content": "anything in my inbox?"}]
        sent = agent.with_tool_notices(history)
        self.assertEqual(sent[:4], history)
        self.assertEqual(sent[4]["role"], "system")
        self.assertIn('"name": "add"', sent[4]["content"])
        self.assertNotIn("find_docs", sent[4]["content"])

    def test_load_tools_shows_them_after_that_steps_results(self):
        history = [{"role": "system", "content": "You are Coco."},
                   {"role": "user", "content": "what does this function do?"},
                   {"role": "assistant", "content": "", "tool_calls": [
                       {"id": "a", "type": "function",
                        "function": {"name": agent.LOAD_TOOLS, "arguments": '{"group": "coding"}'}},
                       {"id": "b", "type": "function", "function": {"name": "echo", "arguments": "{}"}}]},
                   {"role": "tool", "tool_call_id": "a", "content": "Loaded."},
                   {"role": "tool", "tool_call_id": "b", "content": "echo"}]
        sent = agent.with_tool_notices(history)
        self.assertEqual(sent[:5], history)
        self.assertEqual(len(sent), 6)
        self.assertIn('"name": "find_docs"', sent[5]["content"])

    def test_every_call_extends_the_one_before(self):
        ## The point of it all: what was sent before is an exact prefix of what's sent next, so it stays cached
        history = [{"role": "system", "content": "You are Coco."}, {"role": "user", "content": "hi"}]
        steps = [
            {"role": "assistant", "content": "hey"},
            {"role": "user", "content": "check my email please"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "add", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "a", "content": "3"},
            {"role": "assistant", "content": "One new mail."},
            {"role": "user", "content": "now help with my C++ code"},
            {"role": "assistant", "content": "Sure."},
        ]
        sent_before = agent.with_tool_notices(history)
        for message in steps:
            history.append(message)
            sent = agent.with_tool_notices(history)
            self.assertEqual(sent[:len(sent_before)], sent_before)
            sent_before = sent
        self.assertEqual(len(self.notices(sent)), 2)
        self.assertEqual(self.names(agent.tools_for(history)), ["echo", "add", "find_docs", agent.LOAD_TOOLS])

    def test_without_the_template_nothing_changes(self):
        agent._late_tools = False
        history = [{"role": "user", "content": "check my email"}]
        self.assertIs(agent.with_tool_notices(history), history)
        self.assertNotIn("header_tools", agent.template_kwargs())
        load = agent.tools_for(history)[-1]["function"]
        self.assertEqual(load["parameters"]["properties"]["group"]["enum"], ["coding"])


class CacheAcrossSleep(unittest.TestCase):
    def setUp(self):
        self.saved = agent._server
        self.calls = []

    def tearDown(self):
        agent._server = self.saved

    def server(self, sleeping=False, fail=False):
        def fake(path, body=None, timeout=120):
            self.calls.append((path, body))
            if fail:
                raise OSError("server down")
            return {"is_sleeping": sleeping} if path == "/props" else {"n_saved": 10}
        agent._server = fake

    def test_saves_her_slot(self):
        self.server()
        agent.keep_cache()
        self.assertEqual(self.calls, [("/slots/0?action=save", {"filename": agent.SLOT_FILE})])

    def test_loads_it_back_only_after_sleep(self):
        self.server(sleeping=False)
        self.assertFalse(agent.wake_cache())
        self.assertEqual([p for p, _ in self.calls], ["/props"])
        self.calls.clear()
        self.server(sleeping=True)
        self.assertTrue(agent.wake_cache())
        self.assertEqual(self.calls[-1], ("/slots/0?action=restore", {"filename": agent.SLOT_FILE}))

    def test_saves_only_after_a_quiet_spell(self):
        self.server()
        agent.quiet_save(0.2)
        agent.quiet_save(None)          ## A new turn started: cancelled
        import time
        time.sleep(0.4)
        self.assertEqual(self.calls, [])
        agent.quiet_save(0.05)
        time.sleep(0.4)
        self.assertEqual([p for p, _ in self.calls], ["/slots/0?action=save"])

    def test_a_missing_server_never_fails_a_turn(self):
        self.server(fail=True)
        agent.keep_cache()
        self.assertFalse(agent.wake_cache())


if __name__ == "__main__":
    unittest.main()
