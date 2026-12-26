"""
The voice side of a chat session: what agent.py's chat loop talks to when started with --speak or --voice.

  --speak   Coco reads her replies out loud; you type.
  --voice   Also listens: say "hey Coco" and your command, or press Enter on an empty line to talk
            without the wake word. Typing still works. Saying "hey Coco" while she talks cuts her off.
            After the first "hey Coco" it's a conversation: just talk, no wake word, until "Coco, don't
            listen" (said or typed); "Coco, listen" starts it again. While she talks the mic is ignored.

Typed lines and spoken commands go into one queue, so the chat loop handles them the same way.
"""
import queue
import random
import re
import threading
import time

from .speakable import SpeechChunker

## The listen switch, typed or as a transcript ("hey Coco, don't listen" arrives as "don't listen"):
## the whole line has to be the command, so "listen, I need a favour" still goes to her.
## A leading filler is allowed: the tail of "Coco" sometimes comes out as "So" ("So stop listening.")
_COCO = r"(?:(?:hey|hi|ok|okay)[\s,]+)?(?:coco|cocoa|koko)[\s,.!]*"
_FILLER = r"(?:(?:so|oh|uh|um)[\s,]+)?"
LISTEN_ON = re.compile(rf"^\W*{_FILLER}(?:{_COCO})?(?:start\s+)?listen(?:ing)?(?:\s+again)?[\s.!]*$", re.IGNORECASE)
LISTEN_OFF = re.compile(rf"^\W*{_FILLER}(?:{_COCO})?(?:don['’]?t|do\s+not|stop)\s+listen(?:ing)?[\s.!]*$", re.IGNORECASE)

## What she says when switching (short: it's an acknowledgement, not a reply)
LISTEN_ON_LINES = ["I'm listening.", "Okay, I'm listening.", "I'm all ears."]
LISTEN_OFF_LINES = ["Okay, I'm not listening.", "Got it. Not listening.", "Fine, I'll tune you out."]

## After she stops talking, the mic stays ignored this long (the sound card's buffer, the room's echo)
ECHO_TAIL = 0.4


def listen_switch(text: str) -> bool | None:
    """True for "Coco, listen", False for "Coco, don't listen", None for anything else."""
    if LISTEN_OFF.match(text):
        return False
    if LISTEN_ON.match(text):
        return True
    return None


class VoiceSession:
    keyboard = True                 ## Defaults here too, for sessions built without __init__ (tests)
    on_status = on_heard = on_awake = None

    def __init__(self, listen: bool, tts: str | None = None, mic: str | None = None,
                 speaker: str | None = None, agent_name: str = "Coco", keyboard: bool = True):
        from .speaker import Speaker
        from .tts import load_tts
        self.agent_name = agent_name
        self.inputs: queue.Queue = queue.Queue()   ## ("text" | "voice" | "eof", text)
        self.engine = load_tts(tts)
        self.speaker = Speaker(self.engine, speaker)
        self.chunker = SpeechChunker()
        self._chunker_lock = threading.Lock()
        self._reply_cancelled = False
        self.keyboard_waiting = False
        ## keyboard=False: her window feeds typed lines into self.inputs, so nothing reads the console
        self.keyboard = keyboard
        ## The window shows these instead of printing them (None: print, as in the console)
        self.on_status = None   ## (text) a line about listening, the mic, ...
        self.on_heard = None    ## (text) what she heard you say
        self.on_awake = None    ## () you called her: wake word or talk-now
        self.mic = self.listener = None
        self.mic_problem = None
        self.quiet_from = 0.0      ## When the mic may be listened to again after she talked
        self.told_conversation = False
        if listen:
            from . import turn
            from .listen import Listener, Mic, NoMic
            try:
                self.mic = Mic(mic)
            except NoMic as e:
                self.mic_problem = str(e)   ## She still speaks; you type
            else:
                self.listener = Listener(
                    self.mic, on_command=self._heard, on_wake=self._woken, on_nothing=self._nothing,
                    on_silent=self._mic_silent,
                    on_sound_back=lambda: self._status(f"sound from {self.mic.name} now: listening"),
                    on_mic_lost=lambda: self._status(
                        f"{self.mic.name} stopped sending audio (unplugged, or the headset turned off?). "
                        "I'll keep trying to reconnect. You can still type."),
                    on_mic_back=lambda: self._status(f"mic back: {self.mic.describe()}"),
                    on_switch=self._switch, busy=self._busy,
                    on_unsure=lambda text: self._status(f"didn't catch that clearly (\"{text}\"?): say it again"),
                    turn=turn.load())   ## Smart Turn: ends a finished command ~0.5 s sooner (None if not downloaded)
                self.listener.start()

    def describe(self) -> list[str]:
        lines = [f"Voice:       {self.engine.name}, playing on {self.speaker.device_name}"
                 + (" (the Windows default)" if self.speaker.default else "")]
        if self.listener:
            lines.append(f"Listening:   {self.mic.describe()}. Say \"hey Coco\" (or \"Coco, listen\") once,")
            lines.append("             then just talk. \"Coco, don't listen\" stops it. Enter = talk once without it")
        elif self.mic_problem:
            lines.append("Listening:   off (type instead; replies are still spoken)")
            lines += ["             " + line for line in self.mic_problem.splitlines()]
        return lines

    ## ---- input ----
    def next_input(self, prompt: str) -> tuple[str, str]:
        """The next typed line or spoken command: (mode, text). mode is "text", "voice" or "eof".
        "Coco, listen" / "Coco, don't listen" (typed or said) are handled here and never reach the agent."""
        while True:
            ## Inside the loop: a line handled here (Enter-to-talk, the listen switch) needs a new reader
            if self.keyboard and not self.keyboard_waiting:
                self.keyboard_waiting = True
                threading.Thread(target=self._read_keyboard, args=(prompt,), daemon=True).start()
            try:
                ## A timeout, so Ctrl+C still works while waiting (a plain get() blocks it on Windows)
                mode, text = self.inputs.get(timeout=0.25)
            except queue.Empty:
                continue
            if mode == "text" and not text and self.listener:
                self.listener.listen_now()   ## Enter on an empty line: talk without the wake word
                self._status("listening...")
                continue
            switch = listen_switch(text) if mode != "eof" else None
            if switch is not None:
                self._switch(switch)
                continue
            return mode, text

    def _read_keyboard(self, prompt: str) -> None:
        try:
            line = input(prompt)
        except (EOFError, KeyboardInterrupt):
            self.inputs.put(("eof", ""))
            return
        finally:
            self.keyboard_waiting = False
        self.inputs.put(("text", line.strip()))

    def ask_typed(self, question: str) -> bool:
        """A typed yes/no in the middle of a turn (approving one of Coco's code changes). The keyboard reader may
        already be waiting for the next message, and a second input() would race it for the line, so the answer
        comes through the same queue. Spoken words don't count: "yes" is too easy to mishear (phase 6)."""
        print(question, end="", flush=True)
        while True:
            if not self.keyboard_waiting:
                self.keyboard_waiting = True
                threading.Thread(target=self._read_keyboard, args=("",), daemon=True).start()
            try:
                mode, text = self.inputs.get(timeout=0.25)
            except queue.Empty:
                continue
            if mode == "voice":
                self._status(f"heard \"{text}\", but changes are only approved by typing: y or n")
                print(question, end="", flush=True)
                continue
            if mode == "eof":
                self.inputs.put((mode, text))   ## Still quits after this answer
                return False
            return text.strip().lower() in ("y", "yes")

    def prompt_again(self, prompt: str) -> None:
        """After a spoken turn, the typed prompt from before is still waiting: show it again."""
        if self.keyboard_waiting:
            print(prompt, end="", flush=True)

    def _heard(self, text: str) -> None:
        if self.on_heard:
            self.on_heard(text)
        else:
            print(f"\rYou (voice): {text}")
        self.inputs.put(("voice", text))

    def _busy(self) -> bool:
        """She's talking (or just stopped): the mic is ignored, so she doesn't answer her own voice."""
        if not self.speaker.idle.is_set():
            self.quiet_from = time.monotonic() + ECHO_TAIL
            return True
        return time.monotonic() < self.quiet_from

    def _woken(self) -> None:
        was_speaking = not self.speaker.idle.is_set()
        self.speaker.stop()   ## Barge-in: "hey Coco" while she's talking stops her
        with self._chunker_lock:
            self.chunker = SpeechChunker()
            if was_speaking:
                self._reply_cancelled = True
        self.quiet_from = 0.0
        if self.listener.conversation and not self.told_conversation:
            self.told_conversation = True
            self._status("listening: just talk now, no \"hey Coco\" needed. \"Coco, don't listen\" stops it")
        else:
            self._status("listening...")
        if self.on_awake:
            self.on_awake()

    def _switch(self, on: bool) -> None:
        """Listening on or off, from the spotted phrase, a transcript or a typed line."""
        if not self.listener:
            self._status("there's no mic to listen with" + (f": {self.mic_problem}" if self.mic_problem else ""))
            return
        self.stop_speaking()   ## Whatever she was saying, the switch comes first
        ## On = in a conversation (at startup she's only waiting for "hey Coco": not on yet)
        if on == (self.listener.listening and self.listener.conversation):
            self._status("already listening" if on else "already not listening: say \"Coco, listen\" to turn it on")
            return
        self.listener.set_listening(on)
        if on:
            self.told_conversation = True
            self._status("listening: just talk, no \"hey Coco\" needed. \"Coco, don't listen\" stops it")
        else:
            self._status("not listening. Nothing you say is heard or transcribed until \"Coco, listen\" "
                         "(only that phrase is listened for). Typing and Enter-to-talk still work.")
        self.speaker.say(random.choice(LISTEN_ON_LINES if on else LISTEN_OFF_LINES))

    def _nothing(self) -> None:
        if self.listener.last.get("silent"):
            self._status(f"didn't catch anything: {self.mic.name} is sending silence")
        else:
            self._status("didn't catch anything")

    def _mic_silent(self) -> None:
        """The mic sends digital silence: she'd never hear you, so say so instead of just waiting."""
        from .listen import input_devices
        ## MME names (what the mic usually opens as) are cut at 31 characters: compare by prefix
        others = [n for n in input_devices() if not n.startswith(self.mic.name)]
        hint = ("Other mics: " + ", ".join(others) + ". Pick one with --mic <part of its name>."
                if others else "No other mics are connected.")
        self._status(f"{self.mic.name} hasn't sent any sound yet, so I can't hear you. Check it isn't muted "
                     f"(in the system's sound settings or on the device itself); if it's an app that streams "
                     f"from another device, check that app is connected. {hint} You can still type.")

    def _status(self, text: str) -> None:
        if self.on_status:
            self.on_status(text)
        else:
            print(f"\r[{text}]")

    ## ---- output ----
    def on_text(self, piece: str) -> None:
        """Gets the reply as it streams (next to the terminal printer) and speaks each finished sentence."""
        with self._chunker_lock:
            if self._reply_cancelled:
                return
            sentences = self.chunker.feed(piece)
        for sentence in sentences:
            self.speaker.say(sentence)

    def end_reply(self, response: str | None = None, streamed: bool = True) -> None:
        with self._chunker_lock:
            cancelled = self._reply_cancelled
            self._reply_cancelled = False
            if cancelled:
                self.chunker = SpeechChunker()
                return
            sentences = self.chunker.feed(response) if (not streamed and response) else []
            sentences += self.chunker.flush()
            self.chunker = SpeechChunker()
        for sentence in sentences:
            self.speaker.say(sentence)

    def read_aloud(self, text: str) -> None:
        """Says a whole reply again (the window's read-aloud button), cleaned the same way as a live one."""
        self.stop_speaking()
        chunker = SpeechChunker()
        for sentence in chunker.feed(text) + chunker.flush():
            self.speaker.say(sentence)

    def stop_speaking(self) -> None:
        self.speaker.stop()
        with self._chunker_lock:
            self.chunker = SpeechChunker()
            self._reply_cancelled = False

    def close(self) -> None:
        if self.listener:
            self.listener.stop()
        if self.mic:
            self.mic.close()
        self.speaker.wait(timeout=10)   ## Let her finish the last sentence ("Bye!")
        self.speaker.close()
