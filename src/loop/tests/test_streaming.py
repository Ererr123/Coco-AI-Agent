"""
Streaming: call_model must give the same result streamed as not streamed.
Uses a fake OpenAI client that returns hand-made chunks, so no model server is needed.

    python -m unittest tests.test_streaming -v     (from src/loop)
"""
import sys
import unittest
from pathlib import Path

import httpx2 as httpx  ## The HTTP library the openai package uses
from openai import APIError, APIConnectionError
from openai.types.chat import ChatCompletionChunk

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
agent._late_tools = False  ## Don't depend on the chat template of whatever server is running


def chunk(delta=None, usage=None, timings=None, finish=None):
    data = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m",
            "choices": [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage:
        data["usage"] = usage
    if timings:
        data["timings"] = timings  ## llama-server's extra field
    return ChatCompletionChunk.model_validate(data)


class FakeClient:
    def __init__(self, items):
        self.items, self.kwargs = items, None
        self.chat = self
        self.completions = self

    def create(self, **kwargs):
        self.kwargs = kwargs
        def gen():
            for item in self.items:
                if isinstance(item, Exception):
                    raise item
                yield item
        return gen()


class CallModelStreaming(unittest.TestCase):
    def setUp(self):
        self.real_client = agent.client

    def tearDown(self):
        agent.client = self.real_client

    def run_stream(self, items):
        agent.client = FakeClient(items)
        pieces = []
        reply = agent.call_model([{"role": "user", "content": "hi"}], [], on_text=pieces.append)
        self.assertTrue(agent.client.kwargs["stream"])
        return reply, pieces

    def test_text_is_passed_on_as_it_arrives(self):
        reply, pieces = self.run_stream([
            chunk({"role": "assistant", "content": "Hel"}),
            chunk({"content": "lo, Palmtree"}),
            chunk({}, finish="stop"),
            chunk(usage={"prompt_tokens": 50, "completion_tokens": 4, "total_tokens": 54},
                  timings={"prompt_n": 3, "cache_n": 47, "prompt_ms": 12.5, "predicted_n": 4, "predicted_ms": 200}),
        ])
        self.assertEqual(pieces, ["Hel", "lo, Palmtree"])
        self.assertEqual(reply.content, "Hello, Palmtree")
        self.assertEqual(reply.tool_calls, [])
        self.assertEqual((reply.prompt_tokens, reply.completion_tokens), (50, 4))
        self.assertEqual(reply.timings["cache_n"], 47)

    def test_tool_calls_are_assembled_from_pieces(self):
        reply, pieces = self.run_stream([
            chunk({"role": "assistant", "tool_calls": [
                {"index": 0, "id": "call_a", "type": "function", "function": {"name": "read_file", "arguments": ""}}]}),
            chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"path": '}}]}),
            chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"todo.txt"}'}}]}),
            chunk({"tool_calls": [
                {"index": 1, "id": "call_b", "type": "function", "function": {"name": "current_time", "arguments": "{}"}}]}),
            chunk({}, finish="tool_calls"),
        ])
        self.assertEqual(pieces, [])
        self.assertIsNone(reply.content)
        self.assertEqual(reply.tool_calls, [
            {"id": "call_a", "name": "read_file", "arguments": '{"path": "todo.txt"}'},
            {"id": "call_b", "name": "current_time", "arguments": "{}"},
        ])

    def test_missing_tool_call_id_gets_one(self):
        reply, _ = self.run_stream([
            chunk({"tool_calls": [{"index": 0, "type": "function", "function": {"name": "list_notes", "arguments": "{}"}}]}),
        ])
        self.assertEqual(reply.tool_calls[0]["id"], "call_0")

    def test_error_inside_the_stream_is_an_invalid_tool_call(self):
        request = httpx.Request("POST", "http://localhost/v1/chat/completions")
        with self.assertRaises(agent.InvalidToolCall):
            self.run_stream([chunk({"content": "Let me"}),
                             APIError("Failed to parse tool call", request, body=None)])

    def test_connection_errors_are_not_swallowed(self):
        request = httpx.Request("POST", "http://localhost/v1/chat/completions")
        with self.assertRaises(APIConnectionError):
            self.run_stream([APIConnectionError(request=request)])


class StopButton(unittest.TestCase):
    """The window's stop button (agent.stop_requested): the stream ends between pieces and the turn raises Stopped."""
    def setUp(self):
        self.real_client = agent.client
        self.addCleanup(setattr, agent, "client", self.real_client)
        self.addCleanup(setattr, agent, "stop_requested", None)

    def test_a_stop_ends_the_stream_between_pieces(self):
        pieces = []
        agent.stop_requested = lambda: len(pieces) >= 1
        agent.client = FakeClient([chunk({"content": "Let me "}), chunk({"content": "check"}), chunk({"content": " that."})])
        with self.assertRaises(agent.Stopped):
            agent.call_model([{"role": "user", "content": "hi"}], [], on_text=pieces.append)
        self.assertEqual(pieces, ["Let me "])

    def test_a_stop_during_a_held_back_call_drops_its_reply_and_tools(self):
        from unittest import mock
        flag = []
        agent.stop_requested = lambda: bool(flag)
        def held(messages, tools, on_text=None):   ## Step 0 is held back (not streamed): stop lands mid-call
            flag.append(1)
            return agent.ModelReply(content="Hello there", tool_calls=[{"id": "c1", "name": "read_email", "arguments": "{}"}])
        emitted, history = [], [{"role": "system", "content": "s"}]
        fake_tools = [{"type": "function", "function": {"name": "read_email", "parameters": {}}}]
        with mock.patch.object(agent, "call_model", held), mock.patch.object(agent, "notify") as notify, \
                mock.patch.object(agent, "tools_for", lambda h: fake_tools):
            with self.assertRaises(agent.Stopped):
                agent.run_agent_traced("hi", history, on_text=emitted.append)
        self.assertEqual(emitted, [])
        self.assertNotIn(mock.call("tool", name="read_email"), notify.call_args_list)
        ## A plain answer, no tools: it isn't shown or kept either
        flag.clear()
        def answer(messages, tools, on_text=None):
            flag.append(1)
            return agent.ModelReply(content="Hello there", tool_calls=[])
        with mock.patch.object(agent, "call_model", answer), mock.patch.object(agent, "tools_for", lambda h: fake_tools):
            with self.assertRaises(agent.Stopped):
                agent.run_agent_traced("hi", history, on_text=emitted.append)
        self.assertEqual(emitted, [])

    def test_her_coder_stops_between_steps(self):
        import code_worker
        agent.stop_requested = lambda: True
        with self.assertRaises(agent.Stopped):
            code_worker._check_stop()

    def test_no_stop_without_the_window(self):
        agent.stop_requested = None
        agent.check_stop()   ## The console has no stop button: nothing happens
        agent.stop_requested = lambda: True
        with self.assertRaises(agent.Stopped):
            agent.check_stop()

class ReplyPrinterOutput(unittest.TestCase):
    def test_streamed_reply_is_not_printed_twice(self):
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            p = agent.ReplyPrinter()
            p("Hi ")
            p("there")
            p.finish("Hi there")
        self.assertEqual(out.getvalue(), f"{agent.AGENT_NAME}: Hi there\n\n")

    def test_unstreamed_reply_is_printed_whole(self):
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            agent.ReplyPrinter().finish("Stopped after maximum steps reached.")
        self.assertEqual(out.getvalue(), f"{agent.AGENT_NAME}: Stopped after maximum steps reached.\n\n")


if __name__ == "__main__":
    unittest.main()
