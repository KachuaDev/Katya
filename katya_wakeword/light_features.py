# -*- coding: utf-8 -*-
"""Лёгкое извлечение MFCC + delta на одном numpy (без librosa/scipy/soundfile).

Повторяет признаки из audio_utils.extract_features, чтобы обученная модель
работала в основном приложении «Катя» без тяжёлых зависимостей.
"""
import io
import wave

import numpy as np

SAMPLE_RATE = 16000
TARGET_DURATION = 1.2
FEATURE_DIM = 80
_N_FFT = 400
_HOP = 160
_N_MELS = 128
_N_MFCC = 20


def _hz_to_mel(freq):
    freq = np.atleast_1d(np.asarray(freq, dtype=np.float64))
    f_sp = 200.0 / 3.0
    ml = freq / f_sp
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = np.log(6.4) / 27.0
    t = freq >= min_log_hz
    ml[t] = min_log_mel + np.log(freq[t] / min_log_hz) / logstep
    return ml


def _mel_to_hz(mels):
    f_sp = 200.0 / 3.0
    freqs = f_sp * np.asarray(mels, dtype=np.float64)
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = np.log(6.4) / 27.0
    t = mels >= min_log_mel
    freqs[t] = min_log_hz * np.exp(logstep * (mels[t] - min_log_mel))
    return freqs


def _mel_fb(sr=SAMPLE_RATE, n_fft=_N_FFT, n_mels=_N_MELS):
    mel_pts = _mel_to_hz(np.linspace(_hz_to_mel(0.0)[0], _hz_to_mel(sr / 2.0)[0], n_mels + 2))
    fft_freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    lower, center, upper = mel_pts[:-2], mel_pts[1:-1], mel_pts[2:]
    left = (fft_freqs[None, :] - lower[:, None]) / (center - lower)[:, None]
    right = (upper[:, None] - fft_freqs[None, :]) / (upper - center)[:, None]
    weights = np.maximum(0.0, np.minimum(left, right))
    weights *= (2.0 / (upper - lower))[:, None]
    return weights.astype(np.float32)


_MEL_FB = _mel_fb()
# scipy.signal.windows.hann(400, sym=False)
_WINDOW = (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(_N_FFT) / _N_FFT)).astype(np.float32)
# Savitzky-Golay (width=9, polyorder=1, deriv=1) = [-4..4] / 60
_DELTA_COEF = (np.arange(-4, 5, dtype=np.float32) / 60.0)


def _dct_ortho_20(x):
    n = x.shape[0]
    k = np.arange(_N_MFCC, dtype=np.float64)[:, None]
    t = np.arange(n, dtype=np.float64)[None, :]
    cos_mat = np.cos(np.pi * (2.0 * t + 1.0) * k / (2.0 * n))
    scale = np.full(_N_MFCC, np.sqrt(1.0 / (2.0 * n)))
    scale[0] = np.sqrt(1.0 / (4.0 * n))
    return (2.0 * scale[:, None] * (cos_mat @ x)).astype(np.float32)


def extract_features(arr, sr=SAMPLE_RATE):
    """MFCC + delta -> mean/std -> 80 признаков (совместимо с train.py)."""
    arr = np.asarray(arr, dtype=np.float32).reshape(-1)
    if len(arr) < _N_FFT:
        arr = np.pad(arr, (0, _N_FFT - len(arr)))
    # centered STFT, pad_mode='constant'
    padded = np.pad(arr, (_N_FFT // 2, _N_FFT // 2))
    n_frames = 1 + (len(padded) - _N_FFT) // _HOP
    idx = np.arange(n_frames, dtype=np.int64)[:, None] * _HOP + np.arange(_N_FFT, dtype=np.int64)[None, :]
    frames = padded[idx] * _WINDOW[None, :]
    spec = np.abs(np.fft.rfft(frames, axis=1)).astype(np.float32)
    mel = spec @ _MEL_FB.T
    log_spec = 10.0 * np.log10(np.maximum(mel, 1e-10))
    log_spec = np.maximum(log_spec, float(log_spec.max()) - 80.0)
    mfcc = _dct_ortho_20(log_spec.T)  # (20, frames)

    #_delta
    delta = np.apply_along_axis(
        lambda row: np.convolve(np.pad(row, (4, 4), mode="edge"), _DELTA_COEF, mode="valid"),
        1, mfcc,
    ).astype(np.float32)

    feats = []
    for mat in (mfcc, delta):
        feats.append(np.mean(mat, axis=1))
        feats.append(np.std(mat, axis=1))
    vec = np.nan_to_num(np.concatenate(feats), nan=0.0, posinf=0.0, neginf=0.0)
    return vec.astype(np.float32)[:FEATURE_DIM]


def trim_silence(arr, sr=SAMPLE_RATE, threshold=0.012, pad_ms=60):
    if arr is None or len(arr) == 0:
        return np.zeros(0, dtype=np.float32)
    idx = np.flatnonzero(np.abs(arr) > threshold)
    if len(idx) == 0:
        return arr.copy()
    pad = int(sr * pad_ms / 1000.0)
    return arr[max(0, int(idx[0]) - pad):min(len(arr), int(idx[-1]) + pad)].copy()


def normalize_audio(arr, target_peak=0.92):
    if arr is None or len(arr) == 0:
        return np.zeros(0, dtype=np.float32)
    peak = float(np.max(np.abs(arr)))
    if peak < 1e-5:
        return arr.astype(np.float32)
    return np.clip(arr * min(target_peak / peak, 12.0), -1.0, 1.0).astype(np.float32)


def pad_or_trim(arr, seconds=TARGET_DURATION, sr=SAMPLE_RATE):
    target = int(seconds * sr)
    arr = np.asarray(arr, dtype=np.float32)
    if len(arr) >= target:
        start = (len(arr) - target) // 2
        return arr[start:start + target].copy()
    out = np.zeros(target, dtype=np.float32)
    start = (target - len(arr)) // 2
    out[start:start + len(arr)] = arr
    return out


def decode_pcm_bytes(data):
    """Декодирует байты WAV (16/8/32-bit PCM) во float32, 16 kHz, mono."""
    with wave.open(io.BytesIO(data), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        width = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if width == 2:
        arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 4:
        arr = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError("Unsupported PCM width: %s" % width)
    if nch > 1:
        arr = arr.reshape(-1, nch).mean(axis=1)
    if sr != SAMPLE_RATE:
        # Линейная интерполяция (без scipy) — достаточно для 16k<->48k.
        n = max(1, int(round(len(arr) * SAMPLE_RATE / float(sr))))
        old = np.linspace(0, max(0, len(arr) - 1), n)
        i0 = np.floor(old).astype(np.int64)
        i1 = np.minimum(i0 + 1, max(0, len(arr) - 1))
        f = (old - i0).astype(np.float32)
        arr = arr[i0] * (1.0 - f) + arr[i1] * f
    return arr.astype(np.float32)


def process_audio(data):
    arr = decode_pcm_bytes(data)
    arr = trim_silence(arr)
    arr = normalize_audio(arr)
    return pad_or_trim(arr)
