"""Stage 2 lip sync (docs/coco-movement-plan.md): turn a sentence's audio into a 60 Hz VRM mouth track.

Pure numpy (no extra dependencies). Each frame holds weights for VRM's five vowel shapes (aa, ih, ou, ee, oh),
plus a jaw-open envelope and stress-beat timestamps (for Stage 3 nods and hand beats).

Typical use:
    track = analyze(samples, sample_rate)
    # {"fps": 60, "frames": [[aa, ih, ou, ee, oh], ...], "open": [...], "stress": [...]}
"""
from __future__ import annotations

import numpy as np

FPS = 60
WIN_MS = 25.0
N_FFT = 512
N_MELS = 24
N_MFCC = 12
VOWELS = ("aa", "ih", "ou", "ee", "oh")

## Adult female formants: (F1, F2, F3) centres and bandwidths in Hz, for the default vowel profiles.
## Good enough for both Pocket and Kokoro voices; calibrate_profiles() refines them from real clips.
FORMANTS = {
    "aa": ((850.0, 1220.0, 2800.0), (90.0, 110.0, 150.0)),
    "ih": ((310.0, 2790.0, 3310.0), (60.0, 120.0, 170.0)),
    "ou": ((370.0, 950.0, 2670.0), (65.0, 100.0, 150.0)),
    "ee": ((530.0, 2200.0, 2900.0), (75.0, 115.0, 160.0)),
    "oh": ((490.0, 910.0, 2700.0), (70.0, 105.0, 150.0)),
}

_FILTER_CACHE: dict[tuple[int, int, int], np.ndarray] = {}
_DCT_CACHE: dict[tuple[int, int], np.ndarray] = {}
_DEFAULT_PROFILES: dict[int, dict[str, np.ndarray]] = {}


def _hz_to_mel(hz: np.ndarray | float) -> np.ndarray | float:
    return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_to_hz(mel: np.ndarray | float) -> np.ndarray | float:
    return 700.0 * (10.0 ** (np.asarray(mel, dtype=np.float64) / 2595.0) - 1.0)


def _mel_filterbank(sample_rate: int, n_fft: int = N_FFT, n_mels: int = N_MELS) -> np.ndarray:
    key = (sample_rate, n_fft, n_mels)
    if key in _FILTER_CACHE:
        return _FILTER_CACHE[key]
    low_mel = float(_hz_to_mel(80.0))
    high_mel = float(_hz_to_mel(min(6000.0, sample_rate * 0.48)))
    mels = np.linspace(low_mel, high_mel, n_mels + 2)
    hz = _mel_to_hz(mels)
    bins = np.floor((n_fft + 1) * hz / sample_rate).astype(int)
    bins = np.clip(bins, 0, n_fft // 2)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center <= left:   ## Low sample rates squeeze bands into one bin: keep every filter non-empty
            center = min(left + 1, n_fft // 2)
        if right <= center:
            right = min(center + 1, n_fft // 2)
        if center > left:
            fb[m - 1, left:center] = np.linspace(0.0, 1.0, center - left, endpoint=False)
        if right > center:
            fb[m - 1, center:right] = np.linspace(1.0, 0.0, right - center, endpoint=False)
        if fb[m - 1].sum() <= 0:
            fb[m - 1, min(center, n_fft // 2)] = 1.0
    _FILTER_CACHE[key] = fb
    return fb


def _dct_matrix(n_mfcc: int = N_MFCC, n_mels: int = N_MELS) -> np.ndarray:
    key = (n_mfcc, n_mels)
    if key in _DCT_CACHE:
        return _DCT_CACHE[key]
    n = np.arange(n_mels, dtype=np.float64)
    k = np.arange(1, n_mfcc + 1, dtype=np.float64)[:, None]   ## Skips c0 (loudness), so vowels match at any volume
    mat = np.cos(np.pi * k * (n + 0.5) / n_mels) * np.sqrt(2.0 / n_mels)
    _DCT_CACHE[key] = mat
    return mat


def synth_vowel(vowel: str, duration: float = 0.25, sample_rate: int = 24000, f0: float = 215.0) -> np.ndarray:
    """Generate a synthetic formant vowel waveform (female voice default f0=215 Hz) for profiles & tests."""
    freqs, bws = FORMANTS[vowel]
    n = max(1, int(round(duration * sample_rate)))
    t = np.arange(n, dtype=np.float64) / sample_rate
    ## Sawtooth glottal source shaped by three formant resonances in the frequency domain
    phase = (f0 * t) % 1.0
    source = 2.0 * phase - 1.0
    spec = np.fft.rfft(source)
    hz = np.fft.rfftfreq(n, d=1.0 / sample_rate)
    env = np.zeros_like(hz)
    for fc, bw in zip(freqs, bws, strict=True):
        env += 1.0 / (1.0 + ((hz - fc) / (bw * 0.5)) ** 2)
    wave = np.fft.irfft(spec * env, n=n)
    peak = float(np.max(np.abs(wave)))
    if peak > 1e-8:
        wave = wave * (0.25 / peak)
    return wave.astype(np.float32)


def _frame_mfcc(frame: np.ndarray, fb: np.ndarray, dct: np.ndarray) -> np.ndarray:
    if frame.shape[0] < N_FFT:
        padded = np.zeros(N_FFT, dtype=np.float64)
        padded[: frame.shape[0]] = frame
        frame = padded
    else:
        frame = frame[:N_FFT]
    spec = np.abs(np.fft.rfft(frame)) ** 2
    mel_e = np.maximum(fb @ spec, 1e-10)
    vec = dct @ np.log(mel_e)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-9 else np.zeros_like(vec)   ## Unit length: a dot product with a profile is cosine similarity


def _win_len(sample_rate: int) -> int:
    return max(16, int(round(sample_rate * WIN_MS / 1000.0)))


def _to_mono(audio: np.ndarray) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    elif arr.ndim > 2:
        arr = arr.reshape(-1)
    return arr


def default_profiles(sample_rate: int = 24000) -> dict[str, np.ndarray]:
    """Normalized MFCC fingerprints for the five VRM vowels, cached per sample rate."""
    if sample_rate in _DEFAULT_PROFILES:
        return _DEFAULT_PROFILES[sample_rate]
    fb = _mel_filterbank(sample_rate)
    dct = _dct_matrix()
    win = np.hanning(_win_len(sample_rate))
    step = max(1, sample_rate // FPS)
    profiles: dict[str, np.ndarray] = {}
    for v in VOWELS:
        sig = _to_mono(synth_vowel(v, duration=0.25, sample_rate=sample_rate))
        vecs = []
        for start in range(0, max(1, len(sig) - len(win)), step):
            seg = sig[start : start + len(win)] * win
            if np.sqrt(np.mean(seg ** 2)) > 0.01:
                vecs.append(_frame_mfcc(seg, fb, dct))
        if not vecs:
            profiles[v] = np.zeros(N_MFCC, dtype=np.float64)
        else:
            mean_v = np.mean(vecs, axis=0)
            norm = float(np.linalg.norm(mean_v))
            profiles[v] = mean_v / norm if norm > 1e-9 else mean_v
    _DEFAULT_PROFILES[sample_rate] = profiles
    return profiles


def calibrate_profiles(samples_by_vowel: dict[str, np.ndarray], sample_rate: int) -> dict[str, np.ndarray]:
    """Build custom vowel MFCC profiles from real voice clips (falling back to defaults for missing vowels)."""
    base = dict(default_profiles(sample_rate))
    fb = _mel_filterbank(sample_rate)
    dct = _dct_matrix()
    win_len = _win_len(sample_rate)
    win = np.hanning(win_len)
    step = max(1, sample_rate // FPS)
    for v in VOWELS:
        if v not in samples_by_vowel:
            continue
        sig = _to_mono(samples_by_vowel[v])
        vecs = []
        for start in range(0, max(1, len(sig) - win_len + 1), step):
            seg = sig[start : start + win_len] * win
            if np.sqrt(np.mean(seg ** 2)) > 0.012:
                vecs.append(_frame_mfcc(seg, fb, dct))
        if vecs:
            mean_v = np.mean(vecs, axis=0)
            norm = float(np.linalg.norm(mean_v))
            if norm > 1e-9:
                base[v] = mean_v / norm
    return base


def _detect_stress(open_env: np.ndarray, fps: int) -> list[float]:
    """Find syllable stress peaks (seconds) separated by at least 0.25 s."""
    if len(open_env) < 3:
        return []
    min_gap = max(1, int(round(0.25 * fps)))
    thresh = max(0.35, float(np.percentile(open_env, 70)) * 0.9)
    peaks: list[float] = []
    last = -min_gap
    for i in range(1, len(open_env) - 1):
        val = float(open_env[i])
        if val >= thresh and val >= open_env[i - 1] and val >= open_env[i + 1] and (i - last) >= min_gap:
            peaks.append(round(i / fps, 3))
            last = i
    return peaks


def analyze(
    audio: np.ndarray,
    sample_rate: int,
    fps: int = FPS,
    profiles: dict[str, np.ndarray] | None = None,
    silence_rms: float = 0.012,
    temperature: float = 9.0,
) -> dict:
    """Analyze a sentence's PCM audio into a 60 Hz mouth track for VRM avatars."""
    sig = _to_mono(audio)
    if sig.size == 0 or sample_rate <= 0 or fps <= 0:
        return {"fps": fps, "frames": [], "open": [], "stress": []}

    win_len = _win_len(sample_rate)
    hop = max(1, int(round(sample_rate / fps)))
    win = np.hanning(win_len)
    fb = _mel_filterbank(sample_rate)
    dct = _dct_matrix()
    profs = profiles if profiles is not None else default_profiles(sample_rate)
    prof_mat = np.stack([profs[v] for v in VOWELS], axis=0)   ## (5, N_MFCC)

    n_frames = max(1, int(np.ceil(sig.size / hop)))
    raw_open = np.zeros(n_frames, dtype=np.float64)
    weights = np.zeros((n_frames, len(VOWELS)), dtype=np.float64)

    for idx in range(n_frames):
        center = idx * hop + hop // 2
        start = max(0, center - win_len // 2)
        end = start + win_len
        seg = sig[start:end]
        if seg.size < win_len:
            pad = np.zeros(win_len, dtype=np.float64)
            pad[: seg.size] = seg
            seg = pad
        rms = float(np.sqrt(np.mean(seg ** 2)))
        if rms <= silence_rms:
            continue   ## Silent: mouth shut, no vowel
        ## Capped below 1 so loud speech never unhinges the jaw
        raw_open[idx] = min(0.92, max(0.0, (rms - silence_rms) * 9.5))
        mfcc = _frame_mfcc(seg * win, fb, dct)
        sims = prof_mat @ mfcc
        logits = (sims - float(np.max(sims))) * temperature   ## Softmax over vowels; max subtracted so exp can't overflow
        exps = np.exp(logits)
        denom = float(exps.sum())
        if denom > 1e-12:
            weights[idx] = exps / denom

    ## Jaw opens fast and closes slower, like a real one
    open_env = np.zeros(n_frames, dtype=np.float64)
    cur = 0.0
    attack, release = 0.68, 0.48
    for i in range(n_frames):
        target = raw_open[i]
        k = attack if target > cur else release
        cur += (target - cur) * k
        open_env[i] = 0.0 if target == 0.0 and cur < 0.03 else cur   ## Snap shut instead of a long tail

    ## Coarticulation: neighbouring vowels blend over 3 frames, then the jaw envelope scales them
    if n_frames >= 3:
        kernel = np.array([0.2, 0.6, 0.2], dtype=np.float64)
        for v_i in range(len(VOWELS)):
            weights[:, v_i] = np.convolve(weights[:, v_i], kernel, mode="same")
    frames_arr = weights * open_env[:, None]

    return {
        "fps": fps,
        "frames": [[round(float(x), 3) for x in row] for row in frames_arr],
        "open": [round(float(x), 3) for x in open_env],
        "stress": _detect_stress(open_env, fps),
    }
