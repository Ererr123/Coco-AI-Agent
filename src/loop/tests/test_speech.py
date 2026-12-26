"""
Speech layer (phase 6): what gets said out loud, and the wake-word stripping. No audio devices or models.

    python -m unittest tests.test_speech -v     (from src/loop)
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from speech.speakable import SpeechChunker, clean, MAX_LIST_ITEMS  # noqa: E402
import numpy as np  # noqa: E402
from speech.listen import LISTEN_TIMEOUT, MIC_LOST, RATE, SILENT_WARN, Listener, strip_wake  # noqa: E402


def spoken(reply: str, piece_size: int = 3) -> list[str]:
    """Feed the reply in small pieces, like the stream does, and collect what would be said."""
    c = SpeechChunker()
    out = []
    for i in range(0, len(reply), piece_size):
        out += c.feed(reply[i:i + piece_size])
    return out + c.flush()


class Clean(unittest.TestCase):
    def test_markdown_goes(self):
        self.assertEqual(clean("**Butter** is on the list."), "Butter is on the list.")
        self.assertEqual(clean("## Shopping"), "Shopping")
        self.assertEqual(clean("- oat milk"), "oat milk")
        self.assertEqual(clean("> quoted"), "quoted")
        self.assertEqual(clean("See [the docs](https://example.com/x)."), "See the docs.")
        self.assertEqual(clean("Open https://example.com/a?b=1 now"), "Open the link now")

    def test_file_names_and_code_words_stay(self):
        self.assertEqual(clean("It's in `shopping.txt`."), "It's in shopping.txt.")
        self.assertEqual(clean("my_notes.txt is there"), "my_notes.txt is there")
        self.assertEqual(clean("3 * 4 is 12"), "3 * 4 is 12")

    def test_emoji_and_dashes(self):
        self.assertEqual(clean("Done ✨\U0001F600"), "Done")
        self.assertEqual(clean("Tea — always tea."), "Tea, always tea.")

    def test_nothing_to_say(self):
        for text in ["", "---", "\U0001F600", "**", "  "]:
            self.assertEqual(clean(text), "", text)


class Chunker(unittest.TestCase):
    def test_sentences_come_out_as_they_finish(self):
        c = SpeechChunker()
        self.assertEqual(c.feed("Hey Palmtree! Your list"), ["Hey Palmtree!"])
        self.assertEqual(c.feed(" has three things."), [])  ## Not final until the next character
        self.assertEqual(c.feed(" Want"), ["Your list has three things."])
        self.assertEqual(c.flush(), ["Want"])

    def test_no_cut_inside_numbers_or_abbreviations(self):
        self.assertEqual(spoken("It costs 3.50 today, e.g. at the shop. Fine."),
                         ["It costs 3.50 today, e.g. at the shop.", "Fine."])

    def test_piece_size_doesnt_matter(self):
        reply = "Sure. Here's the plan:\n- eggs\n- **flour**\n\nAnything else? I can add more."
        expected = ["Sure.", "Here's the plan:", "eggs", "flour", "Anything else?", "I can add more."]
        for size in (1, 2, 5, 17, 1000):
            self.assertEqual(spoken(reply, size), expected, size)

    def test_code_block_is_announced_not_read(self):
        reply = "Try this:\n```python\nprint('hi')\nx = 1\n```\nThen run it."
        for size in (1, 4, 1000):
            self.assertEqual(spoken(reply, size),
                             ["Try this:", "I've put the code on screen.", "Then run it."], size)

    def test_two_code_blocks_announced_once(self):
        reply = "One:\n```\na\n```\nTwo:\n```\nb\n```\nDone."
        self.assertEqual(spoken(reply), ["One:", "I've put the code on screen.", "Two:", "Done."])

    def test_long_list_is_cut_short(self):
        items = [f"item {i}" for i in range(1, MAX_LIST_ITEMS + 5)]
        reply = "Your list:\n" + "\n".join(f"- {i}" for i in items) + "\nThat's all."
        self.assertEqual(spoken(reply),
                         ["Your list:", *items[:MAX_LIST_ITEMS], "And 4 more, on screen.", "That's all."])

    def test_long_list_at_the_end(self):
        reply = "\n".join(f"{n}. thing {n}" for n in range(1, MAX_LIST_ITEMS + 3))
        self.assertEqual(spoken(reply)[-1], "And 2 more, on screen.")

    def test_table_announced_once(self):
        reply = "Here:\n| a | b |\n|---|---|\n| 1 | 2 |\nThat's it."
        self.assertEqual(spoken(reply), ["Here:", "There's a table on screen.", "That's it."])


class StripWake(unittest.TestCase):
    def test_wake_word_tail_removed(self):
        self.assertEqual(strip_wake("Hey Coco, add milk."), "add milk.")
        self.assertEqual(strip_wake("Coco. What's on my list?"), "What's on my list?")
        self.assertEqual(strip_wake("co add oat milk"), "add oat milk")

    def test_only_the_wake_word(self):
        for text in ["Coco.", "Hey Coco.", "co", "Cocoa?", ""]:
            self.assertEqual(strip_wake(text), "", text)

    def test_commands_kept(self):
        self.assertEqual(strip_wake("What's the weather?"), "What's the weather?")
        self.assertEqual(strip_wake("Coconut milk please"), "Coconut milk please")
        self.assertEqual(strip_wake("Could you check my email"), "Could you check my email")


class NeverWakes:
    def __call__(self, samples):
        return None

    def reset(self):
        pass


class HearsNoSpeech:
    """Stands in for Silero VAD: never finds speech, so only the silence handling is exercised."""
    def reset(self): pass
    def accept_waveform(self, samples): pass
    def empty(self): return True
    def is_speech_detected(self): return False
    def flush(self): pass


def seconds(level: float, s: float) -> list[np.ndarray]:
    """s seconds of audio in 0.1 s chunks: zeros, or noise at about this peak level."""
    rng = np.random.default_rng(0)
    n = int(s * 10)
    return [(rng.uniform(-level, level, RATE // 10)).astype(np.float32) for _ in range(n)]


class MicSilence(unittest.TestCase):
    def run_listener(self, chunks, manual=False):
        events = []
        listener = Listener(chunks + [None], on_command=lambda t: events.append(("command", t)),
                            on_nothing=lambda: events.append(("nothing", listener.last.get("silent"))),
                            on_silent=lambda: events.append(("silent",)),
                            on_sound_back=lambda: events.append(("back",)),
                            on_mic_lost=lambda: events.append(("lost",)),
                            on_mic_back=lambda: events.append(("mic back",)),
                            transcriber=lambda s: "", wake=NeverWakes(), vad=HearsNoSpeech())
        if manual:
            listener.listen_now()
        listener.run()
        return events

    def test_dead_mic_warned_once(self):
        self.assertEqual(self.run_listener(seconds(0, SILENT_WARN * 3)), [("silent",)])

    def test_short_silence_is_fine(self):
        self.assertEqual(self.run_listener(seconds(0, SILENT_WARN - 0.5) + seconds(0.01, 1)), [])

    def test_sound_after_the_warning(self):
        chunks = seconds(0, SILENT_WARN + 1) + seconds(0.01, 1)
        self.assertEqual(self.run_listener(chunks), [("silent",), ("back",)])

    def test_noise_suppressed_mic_isnt_nagged(self):
        """Mics with noise suppression send exact zeros between words: not a problem once they've sent sound."""
        chunks = seconds(0.01, 1) + seconds(0, SILENT_WARN * 3) + seconds(0.01, 1) + seconds(0, SILENT_WARN * 3)
        self.assertEqual(self.run_listener(chunks), [])

    def test_real_mic_noise_is_not_silence(self):
        self.assertEqual(self.run_listener(seconds(0.002, SILENT_WARN * 3)), [])

    def test_unplugged_and_back(self):
        chunks = seconds(0.01, 1) + [MIC_LOST] + seconds(0.01, 1)
        self.assertEqual(self.run_listener(chunks), [("lost",), ("mic back",)])

    def test_unplugged_while_listening_starts_over(self):
        """Cut off mid-command: nothing half-heard is kept, and it waits for the wake word again."""
        chunks = seconds(0.01, 1) + [MIC_LOST] + seconds(0.01, LISTEN_TIMEOUT + 1)
        self.assertEqual(self.run_listener(chunks, manual=True), [("lost",), ("mic back",)])

    def test_nothing_heard_says_whether_the_mic_was_silent(self):
        events = self.run_listener(seconds(0, LISTEN_TIMEOUT + 1), manual=True)
        self.assertIn(("nothing", True), events)
        events = self.run_listener(seconds(0.01, LISTEN_TIMEOUT + 1), manual=True)
        self.assertEqual(events, [("nothing", False)])


class ListenSwitch(unittest.TestCase):
    def test_commands(self):
        from speech.session import listen_switch
        for text in ["Coco, don't listen", "coco dont listen", "Don't listen.", "Coco, stop listening!",
                     "hey Coco do not listen", "Coco don’t listen", "So stop listening."]:
            self.assertIs(listen_switch(text), False, text)
        for text in ["Coco, listen", "coco listen", "Listen.", "Coco, start listening", "listen again"]:
            self.assertIs(listen_switch(text), True, text)

    def test_ordinary_lines_go_to_her(self):
        from speech.session import listen_switch
        for text in ["Listen, I need a favour", "Do you listen to music?", "don't listen to him",
                     "Coco, what's on my list?", "I stopped listening to that podcast", ""]:
            self.assertIsNone(listen_switch(text), text)


class Hears:
    """A wake word stand-in that 'hears' the given labels at the given chunk numbers."""
    def __init__(self, at: dict):
        self.at, self.n = at, 0

    def __call__(self, samples):
        self.n += 1
        return self.at.get(self.n)

    def reset(self):
        pass


class NotListening(unittest.TestCase):
    def run_listener(self, at: dict, muted=False, frames=200):
        events = []
        listener = Listener([np.full(512, 0.01, np.float32)] * frames + [None],
                            on_command=lambda t: events.append(("command", t)),
                            on_wake=lambda: events.append(("wake",)),
                            on_switch=lambda on: (events.append(("switch", on)), listener.set_listening(on)),
                            transcriber=lambda s: "", wake=Hears(at), vad=HearsNoSpeech())
        if muted:
            listener.set_listening(False)
        listener.run()
        return events

    def test_switch_phrases_reported(self):
        self.assertEqual(self.run_listener({5: "listen_off", 10: "listen_on"}),
                         [("switch", False), ("switch", True)])

    def test_hey_coco_ignored_while_not_listening(self):
        self.assertEqual(self.run_listener({5: "hey_coco"}, muted=True), [])

    def test_back_on_then_hey_coco_works(self):
        self.assertEqual(self.run_listener({5: "hey_coco", 10: "listen_on", 20: "hey_coco"}, muted=True),
                         [("switch", True), ("wake",)])


class Segment:
    def __init__(self, start, samples):
        self.start, self.samples = start, samples


class ScriptedVad:
    """Stands in for Silero VAD: a stretch of speech 'ends' at the given frame numbers (counted overall).
    ScriptedText asks it which stretch was handed over last (popped), and turns that into words."""
    def __init__(self, ends: dict, clock: list):
        self.ends, self.n, self.queue, self.popped = ends, 0, [], None
        self.clock = clock                            ## The frame number now (the wake stand-in counts)
    def reset(self):
        self.n, self.queue = 0, []
    def accept_waveform(self, samples):
        self.n += 1
        if self.clock[0] in self.ends:
            k = self.ends.pop(self.clock[0])
            self.queue.append((k, Segment(max(self.n - 10, 0) * 512, np.zeros(5120, np.float32))))
    def empty(self): return not self.queue
    @property
    def front(self): return self.queue[0][1]
    def pop(self): self.popped = self.queue.pop(0)[0]
    def is_speech_detected(self): return False
    def flush(self): pass


class ScriptedText:
    def __init__(self, vad, texts: dict, confidence: dict | None = None):
        self.vad, self.texts, self.confidence, self.last_confidence = vad, texts, confidence or {}, 1.0
    def __call__(self, samples):
        k = self.vad.popped
        self.last_confidence = self.confidence.get(k, 0.97)
        return self.texts[k]


class ScriptedTurn:
    """Smart Turn stand-in: how finished each stretch of speech sounds, by the VAD's stretch number."""
    def __init__(self, vad, probs: dict):
        self.vad, self.probs = vad, probs
    def __call__(self, audio):
        return self.probs.get(self.vad.popped, 0.9)


class Conversation(unittest.TestCase):
    FRAME_S = 512 / RATE

    def run_listener(self, wake_at: dict, ends: dict, texts: dict, frames=600, busy_frames=(), confidence=None,
                     turn=None):
        events, frame = [], [0]

        def busy():
            return frame[0] in busy_frames

        class CountingWake(Hears):
            def __call__(self, samples):
                frame[0] += 1
                return super().__call__(samples)

        vad = ScriptedVad(dict(ends), frame)
        listener = Listener([np.full(512, 0.01, np.float32)] * frames + [None],
                            on_command=lambda t: events.append(t),
                            on_unsure=lambda t: events.append(("unsure", t)),
                            on_switch=lambda on: listener.set_listening(on),
                            transcriber=ScriptedText(vad, texts, confidence), wake=CountingWake(wake_at),
                            vad=vad, busy=busy, turn=turn and ScriptedTurn(vad, turn))
        listener.run()
        return events, listener

    ## Smart Turn: an unfinished-sounding stretch waits for the rest; a finished one goes straight away
    def test_unfinished_by_sound_waits_for_the_rest(self):
        events, listener = self.run_listener({10: "hey_coco"}, {40: 1, 70: 2},
                                             {1: "So the thing is when I", 2: "get home I want pasta."},
                                             turn={1: 0.1, 2: 0.95})
        self.assertEqual(events, ["So the thing is when I get home I want pasta."])
        self.assertEqual(listener.last["turn_p"], 0.95)

    def test_unfinished_by_sound_sent_if_nothing_follows(self):
        wait = int(1.2 / self.FRAME_S) + 5
        events, _ = self.run_listener({10: "hey_coco"}, {40: 1, 40 + wait + 50: 2},
                                      {1: "So honestly", 2: "Never mind."}, turn={1: 0.1, 2: 0.9})
        self.assertEqual(events, ["So honestly", "Never mind."])

    def test_finished_by_sound_goes_straight_away(self):
        events, _ = self.run_listener({10: "hey_coco"}, {40: 1, 60: 2},
                                      {1: "What time is it?", 2: "Thanks."}, turn={1: 0.97, 2: 0.97})
        self.assertEqual(events, ["What time is it?", "Thanks."])

    def test_dangling_word_still_waits_even_if_it_sounds_finished(self):
        events, _ = self.run_listener({10: "hey_coco"}, {40: 1, 100: 2},
                                      {1: "Search my email for.", 2: "Palmtree Logbook."}, turn={1: 0.95, 2: 0.95})
        self.assertEqual(events, ["Search my email for Palmtree Logbook."])

    def test_after_first_hey_coco_no_wake_word_needed(self):
        events, listener = self.run_listener({10: "hey_coco"}, {40: 1, 120: 2, 200: 3},
                                             {1: "Hey Coco, what's the weather?", 2: "Add milk to my list.",
                                              3: "Thanks."})
        self.assertEqual(events, ["what's the weather?", "Add milk to my list.", "Thanks."])
        self.assertTrue(listener.conversation)

    def test_nothing_transcribed_before_the_first_wake(self):
        events, _ = self.run_listener({}, {40: 1}, {1: "talking to someone else"})
        self.assertEqual(events, [])

    def test_half_finished_command_waits_for_the_rest(self):
        events, _ = self.run_listener({10: "hey_coco"}, {40: 1, 100: 2},
                                      {1: "Search my email for.", 2: "Palmtree Logbook."})
        self.assertEqual(events, ["Search my email for Palmtree Logbook."])

    def test_half_finished_command_sent_if_nothing_follows(self):
        wait = int(4.0 / self.FRAME_S) + 5
        events, _ = self.run_listener({10: "hey_coco"}, {40: 1, 40 + wait + 50: 2},
                                      {1: "Search my email for.", 2: "Never mind."})
        self.assertEqual(events, ["Search my email for.", "Never mind."])

    def test_her_own_voice_is_ignored(self):
        events, _ = self.run_listener({10: "hey_coco"}, {40: 1, 120: 2, 200: 3},
                                      {1: "what's up?", 2: "SHE IS TALKING", 3: "cool"},
                                      busy_frames=range(60, 160))
        self.assertEqual(events, ["what's up?", "cool"])

    def test_unsure_is_dropped(self):
        events, _ = self.run_listener({10: "hey_coco"}, {40: 1, 120: 2},
                                      {1: "Beat.", 2: "What's on my list?"}, confidence={1: 0.8})
        self.assertEqual(events, [("unsure", "Beat."), "What's on my list?"])

    def test_dont_listen_ends_it(self):
        events, listener = self.run_listener({10: "hey_coco", 100: "listen_off"}, {40: 1, 200: 2},
                                             {1: "hi there", 2: "not for you"})
        self.assertEqual(events, ["hi there"])
        self.assertFalse(listener.conversation)

    def test_coco_listen_starts_it_without_hey_coco(self):
        events, _ = self.run_listener({10: "listen_on"}, {60: 1}, {1: "what time is it?"})
        self.assertEqual(events, ["what time is it?"])


class Helpers(unittest.TestCase):
    def test_dangling(self):
        from speech.listen import dangling
        for t in ["Search my email for.", "Look for an email from", "Search for a message from.", "Add the"]:
            self.assertTrue(dangling(t), t)
        for t in ["Search my email for Palmtree Logbook.", "What's up?", "Never mind.", ""]:
            self.assertFalse(dangling(t), t)

    def test_unsure(self):
        from speech.listen import unsure
        self.assertTrue(unsure("Beat.", 0.81))
        self.assertTrue(unsure("And then suppose you're going to get on the", 0.42))
        self.assertFalse(unsure("Never mind.", 0.97))
        self.assertFalse(unsure("Search for an email from Palmtree Laffer.", 0.89))

    def test_code_fence_without_trailing_newline_keeps_text(self):
        from speech.speakable import SpeechChunker
        c = SpeechChunker()
        out = c.feed("```python\nx = 1\n``` All done.")
        out += c.flush()
        self.assertEqual(out, ["I've put the code on screen.", "All done."])


class TypedApproval(unittest.TestCase):
    """Approving a code change in voice mode: the answer comes through the session's own keyboard queue."""
    def session(self, *items):
        import io
        import queue
        from contextlib import redirect_stdout
        from speech.session import VoiceSession
        s = object.__new__(VoiceSession)       ## No audio devices: only the input queue is used
        s.inputs, s.keyboard_waiting = queue.Queue(), True   ## Its keyboard reader is already waiting
        for item in items:
            s.inputs.put(item)
        self.out = io.StringIO()
        self.quiet = redirect_stdout(self.out)
        return s

    def ask(self, s):
        with self.quiet:
            return s.ask_typed("Allow? [y/N] ")

    def test_typed_yes_and_no(self):
        self.assertTrue(self.ask(self.session(("text", "y"))))
        self.assertTrue(self.ask(self.session(("text", " YES "))))
        self.assertFalse(self.ask(self.session(("text", "n"))))
        self.assertFalse(self.ask(self.session(("text", ""))))

    def test_spoken_yes_doesnt_count(self):
        s = self.session(("voice", "yes"), ("text", "n"))
        self.assertFalse(self.ask(s))
        self.assertIn("only approved by typing", self.out.getvalue())
        self.assertTrue(s.inputs.empty())      ## The spoken "yes" isn't left over as a message to Coco

    def test_quitting_is_no_and_still_quits(self):
        s = self.session(("eof", ""))
        self.assertFalse(self.ask(s))
        self.assertEqual(s.inputs.get_nowait(), ("eof", ""))


if __name__ == "__main__":
    unittest.main()


class ReadAloud(unittest.TestCase):
    def test_a_reply_is_read_again_cleaned_and_over_whatever_she_was_saying(self):
        import threading
        from unittest import mock
        from speech.session import VoiceSession
        from speech.speakable import SpeechChunker
        s = object.__new__(VoiceSession)       ## No audio devices: a stand-in speaker
        s.speaker, s._chunker_lock, s.chunker, s._reply_cancelled = mock.Mock(), threading.Lock(), SpeechChunker(), False
        s.read_aloud("Two **emails** came in. Check them.\n```\nx = 1\n```")
        s.speaker.stop.assert_called_once()
        said = [c.args[0] for c in s.speaker.say.call_args_list]
        self.assertEqual(said, ["Two emails came in.", "Check them.", "I've put the code on screen."])

class MouthLevel(unittest.TestCase):
    ## Her avatar's mouth follows the loudness of what the sound card just took (speaker.level)
    def test_level_is_the_loudness_of_what_played(self):
        import collections
        import threading
        from speech.speaker import Speaker
        sp = Speaker.__new__(Speaker)   ## No device: only the callback
        sp.buffer, sp.buffered, sp.buffer_lock = collections.deque([np.full(4, 0.5, np.float32)]), 4, threading.Lock()
        sp.level = 0.0
        out = np.zeros((8, 1), np.float32)
        sp._callback(out, 8, None, None)
        self.assertAlmostEqual(sp.level, 0.5, places=5)    ## Only the 4 samples played, not the silence after
        sp._callback(out, 8, None, None)
        self.assertEqual(sp.level, 0.0)                    ## Nothing left: mouth shut


class ShutdownAndGeneration(unittest.TestCase):
    def test_voice_session_close_stops_listener_and_mic_safely(self):
        from unittest import mock
        from speech.session import VoiceSession
        s = object.__new__(VoiceSession)
        s.listener = mock.Mock()
        s.mic = mock.Mock()
        s.speaker = mock.Mock()
        s.close()
        s.listener.stop.assert_called_once()
        s.mic.close.assert_called_once()
        s.speaker.wait.assert_called_once()
        s.speaker.close.assert_called_once()

        ## Safe no-op when listener/mic are None (text/speak-only mode)
        s2 = object.__new__(VoiceSession)
        s2.listener = None
        s2.mic = None
        s2.speaker = mock.Mock()
        s2.close()
        s2.speaker.close.assert_called_once()

    def test_mic_close_stops_iteration_and_prevents_reopen(self):
        import queue
        import threading
        from unittest import mock
        from speech.listen import Mic
        mic = Mic.__new__(Mic)
        mic.chunks = queue.Queue()
        mic.stream = mock.Mock()
        mic._closed = threading.Event()
        mic.close()
        self.assertFalse(mic.reopen())
        self.assertEqual(list(mic), [])

    def test_listener_stop_exits_and_skips_final_collect(self):
        import queue
        import threading
        from speech.listen import Listener
        chunks = queue.Queue()
        collected = []

        class BlockingSource:
            def __iter__(self):
                while True:
                    c = chunks.get()
                    if c is None:
                        break
                    yield c
            def close(self):
                chunks.put_nowait(None)

        listener = Listener(BlockingSource(), on_command=collected.append,
                            transcriber=lambda s: "late", wake=Hears({}), vad=HearsNoSpeech())
        listener.conversation = True
        listener.fed = 1
        t = listener.start()
        listener.stop(timeout=2.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(collected, [])

    def test_speaker_discards_stale_generation_after_synth(self):
        import queue
        import threading
        from speech.speaker import Speaker
        sp = Speaker.__new__(Speaker)
        sp.lock = threading.Lock()
        sp.generation = 1
        sp.texts = queue.Queue()
        sp.audio = queue.Queue()
        sp.timings = []
        sp.pending = 1
        sp.idle = threading.Event()

        class StaleTTS:
            sample_rate = 16000
            def synth(self, sentence):
                ## Simulate stop() called while synth() is in flight
                with sp.lock:
                    sp.generation += 1
                    sp.pending = 0
                    sp.idle.set()
                return np.ones(160, np.float32)

        sp.tts = StaleTTS()
        sp.texts.put((1, "old sentence"))
        t = threading.Thread(target=sp._synth_loop, daemon=True)
        t.start()
        self.assertTrue(sp.idle.wait(timeout=2.0))
        import time
        time.sleep(0.05)
        self.assertTrue(sp.audio.empty())
        self.assertEqual(sp.timings, [])
