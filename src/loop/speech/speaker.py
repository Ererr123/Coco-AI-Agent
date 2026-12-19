"""
Plays Coco's sentences in order. Two threads: one makes the audio for the next sentence while the
other plays the current one, so there's no gap while a sentence is synthesized.

The output stream stays open for the whole session: Bluetooth headphones (AirPods) take a moment to
wake up, and a stream opened per reply would cut off her first syllable.

Devices come and go (headphones sleep or disconnect, Windows switches the default). The sound card pulls
audio through a callback that also beats a heartbeat; if it stops beating while she has something to say,
the stream is reopened. With no device named, it opens Windows' Sound Mapper, which goes to whatever the
default device is at that moment, so a reopen follows Windows' current choice without restarting.
"""
import collections
import queue
import threading
import time

import numpy as np
import sounddevice as sd

from . import emotion, lipsync

GAP_SECONDS = 0.12     ## Pause between sentences
STALL_SECONDS = 1.0    ## The device hasn't asked for audio this long: it's gone, reopen it
RETRY_SECONDS = 2.0    ## Between reopen attempts while it's gone


## Where to look for a device, best first. MME converts rates and channel counts for us; WDM-KS also lists
## devices that are gone (Bluetooth headsets paired once), so it's last. Other systems: their own order.
HOSTAPI_ORDER = ["MME", "Windows WASAPI", "Windows DirectSound", "Windows WDM-KS"]


def _channels_key(kind: str) -> str:
    return "max_output_channels" if kind == "output" else "max_input_channels"


def device_names(kind: str) -> list[str]:
    """Names of the devices connected right now, without opening any (opening the AirPods mic would switch
    them to the hands-free profile). WASAPI on Windows: only connected devices, full names (MME cuts them
    at 31 characters). Elsewhere, the system's default host API."""
    apis = [api["name"] for api in sd.query_hostapis()]
    want = "Windows WASAPI" if "Windows WASAPI" in apis else apis[sd.default.hostapi]
    key = _channels_key(kind)
    return list(dict.fromkeys(d["name"] for d in sd.query_devices()
                              if d[key] > 0 and apis[d["hostapi"]] == want))


## Windows' MME "Sound Mapper": opens whatever the default device is at the moment the stream opens
MAPPER = {"input": "Microsoft Sound Mapper - Input", "output": "Microsoft Sound Mapper - Output"}


def full_name(name: str, kind: str) -> str:
    """MME cuts names at 31 characters: the full one when WASAPI knows it."""
    return next((n for n in device_names(kind) if n.startswith(name)), name)


def is_default(dev, kind: str) -> bool:
    return dev is None or sd.query_devices(dev)["name"] == MAPPER[kind]


def device_label(dev, kind: str) -> str:
    """The device's name for people: the actual default device's name when it's the system default."""
    if is_default(dev, kind):
        return full_name(sd.query_devices(kind=kind)["name"], kind)
    return full_name(sd.query_devices(dev)["name"], kind)


def find_device(name: str | None, kind: str):
    """A sound device by part of its name ("AirPods", "USB"). None: the system default (on Windows the
    Sound Mapper, so reopening follows the default if it changes; elsewhere PortAudio's default)."""
    if not name:
        key = _channels_key(kind)
        return next((i for i, d in enumerate(sd.query_devices())
                     if d["name"] == MAPPER[kind] and d[key] > 0), None)
    apis = [api["name"] for api in sd.query_hostapis()]
    key = _channels_key(kind)

    def rank(i: int, dev) -> tuple[int, int]:
        api = apis[dev["hostapi"]]
        return (HOSTAPI_ORDER.index(api) if api in HOSTAPI_ORDER else len(HOSTAPI_ORDER), i)

    matches = [rank(i, d) for i, d in enumerate(sd.query_devices())
               if name.lower() in d["name"].lower() and d[key] > 0]
    if not matches:
        found = "\n".join(f"  - {n}" for n in device_names(kind)) or "  (none)"
        raise ValueError(f"No {kind} device matching {name!r}. Connected now:\n{found}")
    return min(matches)[1]


class Speaker:
    def __init__(self, tts, device: str | None = None, on_track=None):
        self.tts = tts
        self.device = device         ## As asked for (part of a name, or None for the system default)
        self.on_track = on_track     ## Optional callback(track_or_None): Stage 2 60 Hz lip-sync mouth track
        self.texts: queue.Queue = queue.Queue()
        self.audio: queue.Queue = queue.Queue()
        self.generation = 0          ## Bumped by stop(): anything queued before it is dropped
        self.pending = 0             ## Sentences queued or playing
        self.lock = threading.Lock()
        self.idle = threading.Event()
        self.idle.set()
        self.buffer: collections.deque = collections.deque()   ## Audio waiting for the sound card
        self.buffered = 0            ## Samples in self.buffer
        self.buffer_lock = threading.Lock()
        self.heartbeat = time.monotonic()   ## Last time the sound card asked for audio
        self.level = 0.0             ## Loudness (RMS) of the audio the sound card just took: her avatar's mouth
        self.stream = None
        self._open()                 ## Raises if there's no output device at all
        self.timings = []            ## (sentence, seconds to synthesize, seconds of audio): for measuring
        threading.Thread(target=self._synth_loop, daemon=True, name="tts-synth").start()
        threading.Thread(target=self._play_loop, daemon=True, name="tts-play").start()

    def _open(self) -> None:
        dev = find_device(self.device, "output")
        stream = sd.OutputStream(samplerate=self.tts.sample_rate, channels=1, dtype="float32", device=dev,
                                 latency="low", callback=self._callback)
        stream.start()
        self.heartbeat = time.monotonic()
        self.stream = stream
        self.default = is_default(dev, "output")
        self.device_name = device_label(dev, "output")

    def say(self, sentence: str) -> None:
        with self.lock:
            self.pending += 1
            self.idle.clear()
            self.texts.put((self.generation, sentence))

    def stop(self) -> None:
        """Stop talking now and forget everything queued (the wake word cuts her off)."""
        with self.lock:
            self.generation += 1
            for q in (self.texts, self.audio):
                while True:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break
            with self.buffer_lock:
                self.buffer.clear()
                self.buffered = 0
            self.pending = 0
            self.level = 0.0
            self.idle.set()
        if self.on_track:
            try:
                self.on_track(None)
            except Exception:
                pass

    def wait(self, timeout: float | None = None) -> bool:
        """Block until everything queued has been played (True) or the timeout passed (False)."""
        return self.idle.wait(timeout)

    def close(self) -> None:
        self.stop()
        time.sleep(0.15)   ## The sound card's own buffer: let the last syllable out
        _close_quietly(self.stream)

    def _done_one(self, generation: int) -> None:
        with self.lock:
            if generation == self.generation:
                self.pending -= 1
                if self.pending <= 0:
                    self.pending = 0
                    self.idle.set()

    def _callback(self, outdata, frames, time_info, status) -> None:
        """Called by the sound card for the next `frames` samples. Silence when there's nothing to say."""
        self.heartbeat = time.monotonic()
        out = outdata[:, 0]
        filled = 0
        with self.buffer_lock:
            while filled < frames and self.buffer:
                chunk = self.buffer[0]
                n = min(len(chunk), frames - filled)
                out[filled:filled + n] = chunk[:n]
                if n == len(chunk):
                    self.buffer.popleft()
                else:
                    self.buffer[0] = chunk[n:]
                filled += n
                self.buffered -= n
        out[filled:] = 0
        self.level = float(np.sqrt(np.mean(np.square(out[:filled])))) if filled else 0.0

    def _synth_loop(self) -> None:
        while True:
            generation, sentence = self.texts.get()
            if generation != self.generation:
                continue
            t0 = time.perf_counter()
            try:
                samples = self.tts.synth(sentence)
            except Exception as e:  ## One bad sentence must not kill her voice for the session
                print(f"\n[voice: couldn't say {sentence[:40]!r}: {e}]")
                self._done_one(generation)
                continue
            self.timings.append((sentence, time.perf_counter() - t0, len(samples) / self.tts.sample_rate))
            self.audio.put((generation, samples, sentence))

    def _play_loop(self) -> None:
        gap = np.zeros(int(self.tts.sample_rate * GAP_SECONDS), np.float32)
        while True:
            item = self.audio.get()
            generation, samples, sentence = item if len(item) == 3 else (item[0], item[1], "")
            with self.lock:
                if generation != self.generation:
                    continue
                with self.buffer_lock:
                    self.buffer.append(np.concatenate([samples, gap]))
                    self.buffered += len(samples) + len(gap)
            # Analyze AFTER audio is queued so lip sync adds zero latency to first-audio playback;
            # attach emotion tag from Coco's own sentence and emit None on failure for loudness fallback.
            if self.on_track:
                try:
                    track = lipsync.analyze(samples, self.tts.sample_rate)
                    tag = emotion.classify(sentence)
                    if tag != "neutral":
                        track["emotion"] = tag
                except Exception:
                    track = None
                with self.lock:
                    still_current = generation == self.generation
                if still_current:
                    try:
                        self.on_track(track)
                    except Exception:
                        pass
            while generation == self.generation:   ## Until the sound card has taken it all, or stop()
                with self.buffer_lock:
                    if self.buffered <= 0:
                        break
                if time.monotonic() - self.heartbeat > STALL_SECONDS:
                    self._reconnect()
                time.sleep(0.02)
            self._done_one(generation)

    def _reconnect(self) -> None:
        """The device stopped asking for audio (unplugged, headphones asleep or switched). Reopen it, and keep
        trying while she has something to say; what she was saying carries on from where it stopped."""
        where = "the Windows default output" if self.default else self.device_name
        print(f"\n[voice: {self.device_name} stopped playing. Reconnecting to {where}...]")
        while True:
            _close_quietly(self.stream)
            try:
                self._open()
            except Exception:
                with self.lock:
                    if self.pending <= 0:   ## Nothing left to say: try again with the next sentence
                        self.heartbeat = time.monotonic()
                        return
                time.sleep(RETRY_SECONDS)
                continue
            print(f"[voice: playing on {self.device_name}]")
            return


def _close_quietly(stream) -> None:
    """Close a stream whose device may be gone, without waiting on it: closing one can hang."""
    if stream is None:
        return

    def close():
        try:
            stream.abort()
            stream.close()
        except Exception:
            pass
    threading.Thread(target=close, daemon=True, name="close-stream").start()
