"""
Checks a microphone for Coco's voice mode without starting the LLM: is it sending sound, how loud,
and what does Coco hear through it.

    python tools/mic_check.py                      list mics, then a level meter on the default mic
    python tools/mic_check.py --mic USB            the same on another mic (part of its name, any kind)
    python tools/mic_check.py --mic USB --listen
                                                   then "hey Coco" + a command, as Coco would hear it:
                                                   transcript, how long it took, how loud you were

Audio stays in memory: nothing is saved. Ctrl+C to stop.

Bluetooth headsets (AirPods and the like): using their mic switches them to the hands-free profile, so
anything playing through them drops to phone quality while it's open (docs/phase-6-voice.md, section 3).
"""
import argparse
import queue
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "loop"))
from speech.listen import (MIC_LOST_AFTER, SILENT_PEAK, Listener, Mic, NoMic,  # noqa: E402
                          input_devices, level_dbfs)

METER_SECONDS = 10
BAR = 40            ## Characters for -60..0 dBFS


def verdict(peak: float) -> str:
    db = level_dbfs(peak)
    if peak < SILENT_PEAK:
        return ("SILENT: the mic sent nothing at all. It's muted (system sound settings or the device), "
                "or it's an app streaming from another device that isn't connected.")
    if db < -40:
        return f"VERY QUIET (loudest {db:.0f} dBFS): raise the mic level in Windows sound settings, or move closer."
    if db < -20:
        return f"QUIET BUT USABLE (loudest {db:.0f} dBFS). Speech recognition is happiest around -20 to -6."
    if db > -1:
        return f"CLIPPING (loudest {db:.1f} dBFS): lower the mic level, loud parts are being cut off."
    return f"GOOD (loudest {db:.0f} dBFS)."


def meter(mic: Mic, seconds: float) -> float:
    """A live level bar. Returns the loudest sample."""
    print(f"Talking normally for {seconds:.0f} s (say a command, as you would to Coco)...")
    loudest = 0.0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            chunk = mic.chunks.get(timeout=MIC_LOST_AFTER)
        except queue.Empty:
            print("\n  The mic stopped sending audio (unplugged, or the headset turned off?).")
            return loudest
        peak = float(np.abs(chunk).max()) if len(chunk) else 0.0
        loudest = max(loudest, peak)
        db = level_dbfs(peak)
        filled = int(round(BAR * min(max((db + 60) / 60, 0), 1)))
        print(f"\r  {db:6.1f} dBFS |{'#' * filled}{' ' * (BAR - filled)}|", end="", flush=True)
    print()
    return loudest


def listen(mic: Mic) -> None:
    print("Loading the wake word and speech-to-text models...")

    def on_wake():
        print("  [woke: listening...]")

    def on_command(text):
        last = listener.last
        print(f"  heard: {text!r}")
        print(f"         {last['audio_s']} s of speech, transcribed in {last['stt_ms']} ms, "
              f"loudest {level_dbfs(listener.listen_peak):.0f} dBFS")

    def on_nothing():
        why = "the mic sent silence" if listener.last.get("silent") else "no speech after the wake word"
        print(f"  [didn't catch anything: {why}]")

    listener = Listener(mic, on_command=on_command, on_wake=on_wake, on_nothing=on_nothing,
                        on_silent=lambda: print("  [the mic hasn't sent any sound yet]"),
                        on_sound_back=lambda: print("  [sound now]"),
                        on_mic_lost=lambda: print("  [the mic stopped sending audio: unplugged?]"),
                        on_mic_back=lambda: print("  [the mic is back]"))
    listener.start()
    print('Say "hey Coco" and a command (or press Enter, then talk, to skip the wake word). Ctrl+C to stop.')
    try:
        while True:
            input()
            print("  [listening...]")
            listener.listen_now()
    except (KeyboardInterrupt, EOFError):
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mic", default=None, help="Part of the mic's name (default: the Windows default)")
    ap.add_argument("--listen", action="store_true", help='Then test "hey Coco" and transcripts')
    ap.add_argument("--seconds", type=float, default=METER_SECONDS, help="How long the level meter runs")
    args = ap.parse_args()

    print("Mics connected now:")
    for name in input_devices():
        print(f"  - {name}")
    try:
        mic = Mic(args.mic)
    except NoMic as e:
        sys.exit(f"\n{e}")
    print(f"\nUsing: {mic.describe()}")
    try:
        if args.seconds > 0:
            print(verdict(meter(mic, args.seconds)))
        if args.listen:
            print()
            listen(mic)
    except KeyboardInterrupt:
        print()
    finally:
        mic.close()


if __name__ == "__main__":
    main()
