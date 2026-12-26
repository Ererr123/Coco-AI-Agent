"""
Listening: mic -> "hey Coco" -> your command until you stop talking -> transcript.

After the first "hey Coco" (or "Coco, listen") it's a conversation: everything you say goes to her, no
wake word needed, until "Coco, don't listen". While she's talking the mic is ignored (except "hey Coco",
which cuts her off), so with speakers she doesn't answer her own voice.

  Wake word  sherpa-onnx keyword spotter (zipformer, GigaSpeech, 3.3 M parameters). It takes any phrase
             made of its word pieces, so "hey Coco" works without training a model. Only this tiny model
             runs all the time; nothing is transcribed until it fires.
  End of     Silero VAD: the command ends after END_SILENCE seconds of quiet. With Smart Turn (speech/turn.py,
  speech     models/turn/), after only SHORT_SILENCE when it hears a finished sentence; when it hears an
             unfinished one, it waits UNFINISHED_WAIT more for the rest.
  Speech to  Parakeet TDT 0.6B (int8, sherpa-onnx), ~12x real time on this CPU, the same words as
  text       Whisper large-v3-turbo on the dataset check (tools/voice_dataset_transcribe.py).

Audio stays in memory: nothing is written to disk or logged. Models are in models/ (see
tools/download_speech_models.py).
"""
import collections
import queue
import re
import threading
import time

import numpy as np

from . import MODELS_DIR

RATE = 16000
KWS_DIR = MODELS_DIR / "kws" / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
VAD_MODEL = MODELS_DIR / "vad" / "silero_vad.onnx"
STT_DIR = MODELS_DIR / "stt" / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"

## The spotter's word pieces for each wake phrase (from its bpe.model). Two spellings, so the phrase
## is caught however the model splits it. Format: pieces, then @label.
WAKE_KEYWORDS = "▁HE Y ▁CO CO @hey_coco\n▁O K ▁CO CO @ok_coco\n"
## "Coco, listen" / "Coco, don't listen" switch listening on and off. They're spotted like the wake word,
## so "Coco, listen" is heard while she isn't listening (only these phrases are; nothing is transcribed).
## Not "start/stop listening": the spotter heard "Coco, stop listening" as START (1 of 4 test voices), the
## opposite command. Those still work after "hey Coco", where speech-to-text tells them apart.
LISTEN_KEYWORDS = ("▁CO CO ▁LI S T EN @listen_on\n"
                   "▁CO CO ▁DON ' T ▁LI S T EN @listen_off\n"
                   "▁CO CO ▁DON T ▁LI S T EN @listen_off\n"
                   "▁CO CO ▁DO ▁NOT ▁LI S T EN @listen_off\n")

LISTEN_TIMEOUT = 6.0   ## After the wake word: give up if no speech starts within this many seconds
END_SILENCE = 0.9      ## Quiet this long ends the command (short pauses mid-sentence don't)
## With Smart Turn: a stretch of speech ends after this much quiet, and the turn model decides whether the user
## is done (sent ~0.5 s sooner than END_SILENCE) or mid-thought (wait UNFINISHED_WAIT more, then send anyway)
SHORT_SILENCE = 0.4
UNFINISHED_WAIT = 1.2
TURN_DONE = 0.5        ## Smart Turn's own threshold
## A command that stops on a word like "for" or "from" isn't finished ("search my email for... [thinking]"):
## wait this much longer for the rest, and join the two
CONTINUE_WAIT = 4.0
DANGLING = {"for", "from", "to", "about", "with", "the", "a", "an", "my", "your", "and", "or", "of", "in",
            "on", "at", "by", "called", "named", "titled", "like", "is", "are", "was", "that", "but",
            "because", "if", "when", "where", "what", "which", "who", "subject", "mean", "says", "say", "than"}
PAD_BEFORE = 0.25      ## Audio kept from before the VAD's start of speech (it starts ~30 ms late)
## Garbage filter (speech-to-text's own confidence: mean token probability). Measured on synthetic speech:
## real commands 0.89-0.99 even quiet and noisy, far-off chatter 0.42, mumbling 0.60, short garbage 0.81
MIN_CONFIDENCE = 0.70
MIN_CONFIDENCE_SHORT = 0.88   ## For 1-3 words, where a misheard fragment ("Beat.") does the most harm
MAX_COMMAND = 25.0     ## Longest command, in seconds
## Audio kept from just before the wake word fired, for "hey Coco add milk" in one breath. 1 s, because the
## wake word's later streams (see WakeWord) can report it up to 0.48 s late, with the command under way
PRE_ROLL = 1.0
## A mic that sends digital silence (a virtual mic whose app isn't connected, a muted device). Any real mic's
## noise floor peaks well above this (-80 dBFS); the Micstream virtual mic with its phone app off peaks at 3e-5.
## Mics with noise suppression (NVIDIA Broadcast, Krisp, some headsets) also send exact zeros between words,
## so silence only counts as a problem if the mic hasn't sent any sound at all since it opened.
SILENT_PEAK = 1e-4
SILENT_WARN = 5.0      ## Seconds of digital silence from the start before saying so
MIC_LOST_AFTER = 2.0   ## No audio at all (not even zeros) for this long: the mic is gone
MIC_LOST = object()    ## Yielded by Mic when that happens

## The transcript can start with the tail of the wake word (it's in the pre-roll): strip it
WAKE_PREFIX = re.compile(r"^\W*(?:(?:hey|hi|okay|ok|a)[\s,]+)?(?:coco|cocoa|koko|co co|co)\b[\s,.!?]*", re.I)
FRAGMENTS = {"", "co", "coco", "cocoa", "koko", "hey", "oh", "okay", "ok"}


def strip_wake(text: str) -> str:
    text = WAKE_PREFIX.sub("", text.strip(), count=1).strip()
    return "" if text.lower().strip(" .,!?") in FRAGMENTS else text


def dangling(text: str) -> bool:
    """The command stops mid-thought: on "for", "from", "the"... ("Search my email for.")"""
    words = re.findall(r"[a-z']+", text.lower())
    return bool(words) and words[-1] in DANGLING


def unsure(text: str, confidence: float) -> bool:
    """Too unsure to act on: probably misheard, or someone else talking."""
    return confidence < (MIN_CONFIDENCE_SHORT if len(text.split()) <= 3 else MIN_CONFIDENCE)


class Transcriber:
    def __init__(self, threads: int = 4):
        import sherpa_onnx
        d = STT_DIR
        self.rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"),
            model_type="nemo_transducer", num_threads=threads)

    def __call__(self, samples: np.ndarray) -> str:
        """The transcript; its confidence (mean token probability, 0-1) is left in self.last_confidence."""
        stream = self.rec.create_stream()
        stream.accept_waveform(RATE, samples)
        self.rec.decode_stream(stream)
        probs = np.exp(np.asarray(stream.result.ys_log_probs, dtype=np.float64))
        self.last_confidence = float(probs.mean()) if len(probs) else 1.0
        return stream.result.text.strip()


class WakeWord:
    """
    The spotter works through audio in fixed chunks, and where a phrase falls across them decides whether
    it's caught. So several streams run on the same model, each a bit further behind (OFFSETS, across one
    0.64 s chunk); when any hears a phrase, all start over, so it isn't reported twice. Measured on 6
    synthetic voices x 16 positions 40 ms apart: "Coco, listen" 87/96 with 2 streams, 93/96 with 4;
    "Coco, don't listen" 88 -> 95; 4 streams use ~9% of one CPU core. "hey Coco" stayed at 80/96: one voice
    is borderline however it's split, and boosting it only added false triggers.
    """
    OFFSETS = (0.0, 0.16, 0.32, 0.48)

    def __init__(self, threshold: float = 0.25, score: float = 1.0):
        import sherpa_onnx
        keywords = MODELS_DIR / "kws" / "coco_keywords.txt"
        keywords.write_text(WAKE_KEYWORDS + LISTEN_KEYWORDS, encoding="utf-8")
        d = KWS_DIR
        self.kws = sherpa_onnx.KeywordSpotter(
            tokens=str(d / "tokens.txt"),
            encoder=str(d / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            decoder=str(d / "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            joiner=str(d / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            keywords_file=str(keywords), num_threads=1,
            keywords_threshold=threshold, keywords_score=score)
        self.reset()

    def __call__(self, samples: np.ndarray) -> str | None:
        """Feed audio; returns the phrase's label when it was just heard."""
        heard = None
        for stream in self.streams:
            stream.accept_waveform(RATE, samples)
            while not heard and self.kws.is_ready(stream):
                self.kws.decode_stream(stream)
                heard = self.kws.get_result(stream) or None
        if heard:
            self.reset()
        return heard

    def reset(self) -> None:
        """All streams start over (new ones, each primed with silence to put it OFFSETS behind again)."""
        self.streams = []
        for offset in self.OFFSETS:
            stream = self.kws.create_stream()
            if offset:
                stream.accept_waveform(RATE, np.zeros(int(offset * RATE), np.float32))
            self.streams.append(stream)


def make_vad(silence: float = END_SILENCE):
    import sherpa_onnx
    config = sherpa_onnx.VadModelConfig(
        silero_vad=sherpa_onnx.SileroVadModelConfig(
            model=str(VAD_MODEL), threshold=0.5, min_silence_duration=silence,
            min_speech_duration=0.25, max_speech_duration=MAX_COMMAND),
        sample_rate=RATE)
    return sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=MAX_COMMAND + 5)


class NoMic(Exception):
    """No microphone could be opened. The message says why, for the user."""


class Mic:
    """
    Any microphone as 16 kHz mono float32 chunks. Mics differ: some take 16 kHz mono directly, some only
    their own rate (resampled here), some only stereo or more channels (a USB interface, a laptop's mic
    array: mixed down to mono here). It tries those in that order.

    With no device named it opens the system default (on Windows the Sound Mapper, which goes to whatever
    the default mic is when it opens). While iterating, yields MIC_LOST once if the mic stops delivering
    audio (unplugged, Bluetooth headset put away), then keeps reopening it; on the default, that picks up
    whichever mic Windows switched to.
    """

    def __init__(self, device: str | None = None):
        self.device = device
        self.chunks: queue.Queue = queue.Queue()
        self.stream = None
        self._closed = threading.Event()
        self._open()

    def _open(self) -> None:
        import sounddevice as sd

        from .speaker import device_label, find_device, is_default
        try:
            dev = find_device(self.device, "input")
            info = sd.query_devices(dev, "input")
        except (ValueError, sd.PortAudioError) as e:
            raise NoMic(str(e) if self.device else "No microphone found: none is connected, "
                        "or none is set as the default in the system's sound settings.") from e
        native = int(info["default_samplerate"])
        most = max(int(info["max_input_channels"]), 1)
        tries = dict.fromkeys([(RATE, 1), (native, 1), (RATE, most), (native, most)])
        error = None
        for rate, channels in tries:
            ## Set before the stream starts: the callback uses them
            self.rate, self.channels, self.resampler = rate, channels, None
            if rate != RATE:
                import soxr
                self.resampler = soxr.ResampleStream(rate, RATE, 1, dtype="float32")
            stream = None
            try:
                stream = sd.InputStream(samplerate=rate, channels=channels, dtype="float32", device=dev,
                                        blocksize=rate // 10, callback=self._callback)
                stream.start()   ## Can fail even when opening worked (a Bluetooth headset that's gone)
            except sd.PortAudioError as e:
                error = e
                if stream is not None:
                    stream.close()
                continue
            self.stream = stream
            break
        else:
            raise NoMic(f"Couldn't open {info['name']}: {error}")
        self.default = is_default(dev, "input")
        try:
            self.name = device_label(dev, "input")
        except (ValueError, sd.PortAudioError):
            self.name = info["name"]

    def describe(self) -> str:
        how = ["the Windows default"] if self.default else []
        if self.channels > 1:
            how.append(f"{self.channels} channels mixed to mono")
        if self.resampler:
            how.append(f"{self.rate} Hz resampled to 16 kHz")
        return self.name + (f" ({', '.join(how)})" if how else "")

    def _callback(self, indata, frames, time_info, status):
        samples = indata.mean(axis=1, dtype=np.float32) if self.channels > 1 else indata[:, 0].copy()
        if self.resampler is not None:
            samples = self.resampler.resample_chunk(samples)
        self.chunks.put(samples)

    def reopen(self) -> bool:
        """Try to open the mic again (after it was lost). True if it worked."""
        if self._closed.is_set():
            return False
        from .speaker import _close_quietly
        _close_quietly(self.stream)
        try:
            self._open()
            return True
        except NoMic:
            return False

    def __iter__(self):
        lost = False
        while not self._closed.is_set():
            try:
                chunk = self.chunks.get(timeout=MIC_LOST_AFTER)
            except queue.Empty:
                if self._closed.is_set():
                    break
                if not lost:
                    lost = True
                    yield MIC_LOST
                if self._closed.is_set():
                    break
                self.reopen()   ## Every MIC_LOST_AFTER seconds until audio comes again
                continue
            lost = False
            yield chunk

    def close(self) -> None:
        self._closed.set()
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass
        self.chunks.put_nowait(None)   ## Unblock Listener.run() immediately instead of waiting for MIC_LOST_AFTER


def input_devices() -> list[str]:
    """Names of the mics connected right now, for "try --mic ..." hints (none are opened to list them)."""
    from .speaker import device_names
    return device_names("input")


def level_dbfs(peak: float) -> float:
    return 20 * np.log10(max(peak, 1e-10))


class Listener:
    """
    Runs in its own thread. Two ways of listening:
      wake word     waits for "hey Coco"; then one command, until you stop talking
      conversation  after the first "hey Coco" or "Coco, listen": everything you say is a command, until
                    "Coco, don't listen". Speech is ignored while busy() (she's talking), except "hey Coco"

    Callbacks (called from the listener thread):
      on_wake()        "hey Coco" was heard (or Enter pressed): stop talking, listen
      on_command(text) a transcript (the wake word stripped off)
      on_nothing()     woken, but no command followed (or only the wake word itself); self.last["silent"]
                       says whether the mic sent nothing at all while it listened
      on_unsure(text)  heard something, but too unsure to act on it (dropped)
      on_silent()      the mic has sent only digital silence since it opened, for SILENT_WARN seconds
      on_sound_back()  its first sound after on_silent()
      on_mic_lost()    the mic stopped delivering audio (Mic yielded MIC_LOST)
      on_mic_back()    audio again after that
      on_switch(on)    "Coco, listen" (True) or "Coco, don't listen" (False) was heard. The listener doesn't
                       switch itself: the caller decides and calls set_listening()
    listen_now() takes one command without the wake word (Enter); it works even while not listening.
    """

    def __init__(self, source, on_command, on_wake=None, on_nothing=None, transcriber=None, wake=None,
                 on_silent=None, on_sound_back=None, on_mic_lost=None, on_mic_back=None, on_switch=None,
                 on_unsure=None, busy=None, vad=None, turn=None):
        self.source = source
        self.on_command, self.on_wake, self.on_nothing = on_command, on_wake, on_nothing
        self.on_silent, self.on_sound_back = on_silent, on_sound_back
        self.on_mic_lost, self.on_mic_back = on_mic_lost, on_mic_back
        self.on_switch, self.on_unsure = on_switch, on_unsure
        self.busy = busy or (lambda: False)
        self.muted = threading.Event()    ## Set by "Coco, don't listen": only "Coco, listen" gets through
        self.conversation = False         ## After the first "hey Coco" / "Coco, listen": no wake word needed
        self.heard_sound = False          ## Any sound since the mic opened
        self.silent_samples = 0           ## Digital silence since the mic opened, in samples
        self.mic_silent = False           ## on_silent() was called and no sound has come yet
        self.mic_lost = False
        self.listen_peak = 0.0            ## Loudest sample while listening for a command
        self.transcribe = transcriber or Transcriber()
        self.wake = wake or WakeWord()
        self.turn = turn                  ## Smart Turn detector (speech/turn.py), or None: END_SILENCE only
        self.vad = vad or make_vad(SHORT_SILENCE if turn else END_SILENCE)
        self.manual = threading.Event()
        self.paused = threading.Event()   ## Set: the mic is ignored entirely
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last = {}                    ## Timings of the last command, for measuring
        self._reset_capture()

    def listen_now(self) -> None:
        self.manual.set()

    def set_listening(self, on: bool) -> None:
        """On: a conversation (no wake word needed). Off: only "Coco, listen" is listened for."""
        self.conversation = on
        if on:
            self.muted.clear()
        else:
            self.muted.set()

    @property
    def listening(self) -> bool:
        return not self.muted.is_set()

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run, daemon=True, name="listener")
        self._thread = thread
        thread.start()
        return thread

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if hasattr(self.source, "close"):
            try:
                self.source.close()
            except Exception:
                pass
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    ## ---- capture: the VAD, the audio it has been fed (for padding), a half-finished command ----
    def _reset_capture(self) -> None:
        self.vad.reset()
        self.tape = collections.deque(maxlen=int((MAX_COMMAND + 5) * RATE / 512))
        self.fed = 0               ## Samples fed to the VAD since its reset (its segments count from there)
        self.pending = None        ## A command that stopped on "for", "from"...: waiting for the rest
        self.pending_audio = None  ## Its audio, so the turn model hears the whole command
        self.pending_wait = CONTINUE_WAIT
        self.pending_frames = 0
        self.wake_in_speech = False   ## "hey Coco" is in what's being captured: strip it from the transcript

    def _feed(self, frame: np.ndarray) -> None:
        self.vad.accept_waveform(frame)
        self.tape.append(frame)
        self.fed += len(frame)
        if self.pending is not None:
            self.pending_frames += 1

    def _segment_audio(self, segment) -> np.ndarray:
        """The segment with PAD_BEFORE of audio from before it, when the tape still has it."""
        tape = np.concatenate(self.tape) if self.tape else np.zeros(0, np.float32)
        first = self.fed - len(tape)          ## Sample number of the tape's first sample
        start = max(segment.start - int(PAD_BEFORE * RATE), first)
        end = segment.start + len(segment.samples)
        if start >= segment.start or end > self.fed:
            return np.asarray(segment.samples, dtype=np.float32)
        return tape[start - first:end - first]

    def _collect(self, final: bool = False) -> str | None:
        """Transcribe finished stretches of speech. Returns a complete command, or None (nothing yet)."""
        if final:
            self.vad.flush()
        while not self.vad.empty():
            samples = self._segment_audio(self.vad.front)
            self.vad.pop()
            t0 = time.perf_counter()
            text = self.transcribe(samples)
            confidence = getattr(self.transcribe, "last_confidence", 1.0)
            if self.wake_in_speech:
                text = strip_wake(text)
            self.last = {"audio_s": round(len(samples) / RATE, 2), "confidence": round(confidence, 2),
                         "stt_ms": round((time.perf_counter() - t0) * 1000), "text": text}
            if not text:
                continue          ## Only the tail of "hey Coco": keep listening for the command
            self.wake_in_speech = False
            if unsure(text, confidence):
                if self.on_unsure:
                    self.on_unsure(text)
                continue
            ## "Search my email for." + "Palmtree Logbook." -> "Search my email for Palmtree Logbook."
            text = f"{self.pending.rstrip(' .?!,')} {text}" if self.pending else text
            audio = samples if self.pending_audio is None else np.concatenate([self.pending_audio, samples])
            if not final:
                wait = None
                if dangling(text):
                    wait = CONTINUE_WAIT
                elif self.turn:
                    t0 = time.perf_counter()
                    done = self.turn(audio)
                    self.last.update(turn_p=round(done, 2), turn_ms=round((time.perf_counter() - t0) * 1000))
                    if done < TURN_DONE:
                        wait = UNFINISHED_WAIT
                if wait is not None:
                    self.pending, self.pending_audio, self.pending_frames, self.pending_wait = text, audio, 0, wait
                    continue
            self.pending = self.pending_audio = None
            return text
        ## Waited long enough for the rest of a half-finished command: send what there is
        if self.pending is not None and (final or (self.pending_frames * 512 / RATE > self.pending_wait
                                                   and not self.vad.is_speech_detected())):
            text, self.pending, self.pending_audio = self.pending, None, None
            return text
        return None

    def run(self) -> None:
        recent = collections.deque(maxlen=int(PRE_ROLL * RATE / 512) + 1)  ## For the pre-roll
        window = np.zeros(0, np.float32)
        single = None            ## Wake-word mode, one command: frames since woken (None: not capturing)
        for chunk in self.source:
            if self._stop.is_set() or chunk is None:    ## Stopped or end of a test recording
                break
            if chunk is MIC_LOST:
                self.mic_lost = True
                single = None    ## Whatever was being said is cut off: start over when it's back
                self._reset_capture()
                self.wake.reset()
                if self.on_mic_lost:
                    self.on_mic_lost()
                continue
            if self.mic_lost:
                self.mic_lost = False
                if self.on_mic_back:
                    self.on_mic_back()
            self._watch_silence(chunk)
            if self.paused.is_set():
                continue
            if len(chunk):
                self.listen_peak = max(self.listen_peak, float(np.abs(chunk).max()))
            window = np.concatenate([window, chunk])
            while len(window) >= 512:  ## Silero works on 512-sample windows at 16 kHz
                frame, window = window[:512], window[512:]
                recent.append(frame)
                heard = self.wake(frame)
                if heard in ("listen_on", "listen_off"):
                    single = None
                    self._reset_capture()   ## The phrase itself isn't a command
                    recent.clear()
                    if self.on_switch:
                        self.on_switch(heard == "listen_on")
                    continue
                if heard and self.muted.is_set():
                    heard = None     ## Not listening: "hey Coco" is ignored (Enter still works)

                if self.conversation and not self.muted.is_set():
                    single = None
                    self.manual.clear()   ## Enter mid-conversation: already listening
                    if heard:        ## "hey Coco" mid-conversation: cut her off; the command follows
                        if self.on_wake:
                            self.on_wake()
                        if self.fed == 0:            ## Was ignoring her voice: catch what came with it
                            for f in list(recent)[:-1]:
                                self._feed(f)
                        self.wake_in_speech = True
                    elif self.busy():
                        if self.fed:
                            self._reset_capture()    ## Her own voice (or talk over it): not a command
                        continue
                    self._feed(frame)
                    text = self._collect()
                    if text:
                        self._send(text)
                    continue

                if single is None:
                    if heard or self.manual.is_set():
                        self.manual.clear()
                        if heard:
                            self.conversation = True   ## From now on, no wake word needed
                        if self.on_wake:
                            self.on_wake()
                        single = 0
                        self.listen_peak = 0.0
                        self._reset_capture()
                        if heard:
                            self.wake_in_speech = True
                            for f in recent:     ## Words said right after "hey Coco", in one breath
                                self._feed(f)
                            recent.clear()
                            continue
                        recent.clear()
                    continue
                self._feed(frame)
                single += 1
                text = self._collect()
                if text:
                    single = self._done(text)
                ## Counted in audio, not wall time, so recordings fed faster than real time behave the same
                elif (self.pending is None and not self.vad.is_speech_detected()
                      and single * 512 / RATE > LISTEN_TIMEOUT):
                    single = self._done(None)
        if not self._stop.is_set() and (single is not None or (self.conversation and self.fed)):
            text = self._collect(final=True)
            if text:
                self._send(text)
            elif single is not None:
                self._done(None)

    def _send(self, text: str) -> None:
        """A command in conversation mode: capture carries on (the VAD keeps going)."""
        self.wake.reset()
        self.on_command(text)

    def _watch_silence(self, chunk: np.ndarray) -> None:
        """Only until the first sound: after that, zeros are a noise-suppressed mic between words.
        A mic that goes silent later shows up in on_nothing (last["silent"]) when you try to talk."""
        if self.heard_sound:
            return
        if len(chunk) and float(np.abs(chunk).max()) >= SILENT_PEAK:
            self.heard_sound = True
            if self.mic_silent:
                self.mic_silent = False
                if self.on_sound_back:
                    self.on_sound_back()
            return
        self.silent_samples += len(chunk)
        if not self.mic_silent and self.silent_samples >= SILENT_WARN * RATE:
            self.mic_silent = True
            if self.on_silent:
                self.on_silent()

    def _done(self, text: str | None):
        """End of a one-command capture (wake-word mode)."""
        self._reset_capture()
        self.wake.reset()
        if text:
            self.on_command(text)
        else:
            self.last = {"silent": self.listen_peak < SILENT_PEAK}
            if self.on_nothing:
                self.on_nothing()
        return None
