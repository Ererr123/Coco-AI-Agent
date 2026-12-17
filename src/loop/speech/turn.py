"""
End of turn: has the user finished talking, or just paused mid-thought?

Smart Turn v3 (pipecat-ai/smart-turn-v3, BSD-2, ~8 MB int8 ONNX, ~40 ms on CPU) judges the sound of the last
8 s of speech: intonation and rhythm, not the words. With it, a command can end after a short pause
(listen.SHORT_SILENCE) instead of always waiting out listen.END_SILENCE; when it says "not finished" the
listener waits longer for the rest. Without the model file the listener works as before.

The model wants Whisper's log-mel features. transformers isn't a dependency, so they're computed here in numpy,
matching WhisperFeatureExtractor(chunk_length=8) with do_normalize=True: 80 slaney mel bins, n_fft 400,
hop 160, centred reflect-padded frames, log10, clamped to 8 below the max, then (x + 4) / 4.
"""
import numpy as np

from . import MODELS_DIR

RATE = 16000
SECONDS = 8
TURN_MODEL = MODELS_DIR / "turn" / "smart-turn-v3.2-cpu.onnx"
N_FFT, HOP, N_MELS = 400, 160, 80


def _hz_to_mel(f):
    ## Slaney: linear below 1 kHz, logarithmic above
    f = np.asarray(f, dtype=np.float64)
    mel = 3.0 * f / 200.0
    log_part = f >= 1000.0
    return np.where(log_part, 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) * 27.0 / np.log(6.4), mel)


def _mel_to_hz(m):
    m = np.asarray(m, dtype=np.float64)
    f = 200.0 * m / 3.0
    return np.where(m >= 15.0, 1000.0 * np.exp(np.log(6.4) * (m - 15.0) / 27.0), f)


def _mel_filters() -> np.ndarray:
    fft_freqs = np.linspace(0, RATE / 2, N_FFT // 2 + 1)
    filter_freqs = _mel_to_hz(np.linspace(_hz_to_mel(0.0), _hz_to_mel(RATE / 2), N_MELS + 2))
    diff = np.diff(filter_freqs)
    slopes = filter_freqs[None, :] - fft_freqs[:, None]
    down = -slopes[:, :-2] / diff[:-1]
    up = slopes[:, 2:] / diff[1:]
    bank = np.maximum(0.0, np.minimum(down, up))
    bank *= 2.0 / (filter_freqs[2:N_MELS + 2] - filter_freqs[:N_MELS])   ## Slaney area normalisation
    return bank                                                          ## (201, 80)


MEL_FILTERS = _mel_filters()
WINDOW = np.hanning(N_FFT + 1)[:-1]   ## Periodic Hann, like torch.hann_window


def features(audio: np.ndarray) -> np.ndarray:
    """The last 8 s of 16 kHz audio (zeros in front if shorter) as (1, 80, 800) Whisper log-mel."""
    audio = np.asarray(audio, dtype=np.float32)[-SECONDS * RATE:]
    audio = np.pad(audio, (SECONDS * RATE - len(audio), 0))
    audio = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
    padded = np.pad(audio, N_FFT // 2, mode="reflect")
    n_frames = 1 + (len(padded) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n_frames)[:, None]
    spec = np.abs(np.fft.rfft(padded[idx] * WINDOW, n=N_FFT)) ** 2          ## (frames, 201)
    mel = np.log10(np.maximum(spec @ MEL_FILTERS, 1e-10)).T[:, :-1]         ## (80, 800)
    mel = np.maximum(mel, mel.max() - 8.0)
    return ((mel + 4.0) / 4.0)[None].astype(np.float32)


class TurnDetector:
    """detector(audio) -> probability (0-1) that the speaker has finished their turn."""

    def __init__(self, path=TURN_MODEL, threads: int = 1):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])

    def __call__(self, audio: np.ndarray) -> float:
        return float(self.session.run(None, {"input_features": features(audio)})[0].reshape(-1)[0])


def load() -> "TurnDetector | None":
    """The detector, or None when the model isn't downloaded or onnxruntime is missing."""
    if not TURN_MODEL.exists():
        return None
    try:
        return TurnDetector()
    except Exception:
        return None
