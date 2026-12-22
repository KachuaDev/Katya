# -*- coding: utf-8 -*-
"""Обработка аудио для wake word «Катя».

Все примеры приводятся к единому формату:
WAV, 16000 Hz, 1 канал (mono), 16-bit PCM; тишина по краям обрезается,
громкость нормализуется. Поддерживаются WAV/WebM/Ogg/MP3 (через ffmpeg,
если доступен, либо через soundfile).
"""
import io
import os
import shutil
import subprocess
import tempfile
import wave

import numpy as np

SAMPLE_RATE = 16000
TARGET_DURATION = 1.2  # секунд для детектора
FEATURE_DIM = 80


def _decode_with_ffmpeg(data):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as inp:
            inp.write(data)
            in_path = inp.name
        out_path = in_path + ".wav"
        proc = subprocess.run(
            [
                ffmpeg, "-y", "-loglevel", "error", "-i", in_path,
                "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", out_path,
            ],
            capture_output=True,
            timeout=30,
        )
        if proc.returncode != 0:
            return None
        wave_arr = read_wave_file(out_path)
        return wave_arr
    except Exception:
        return None
    finally:
        for p in (in_path, out_path):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass


def read_wave_file(path):
    """Читает 16-bit mono WAV в float32 [-1, 1]."""
    with wave.open(path, "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    return _pcm_to_float(raw, sr, nch, sampwidth)


def _pcm_to_float(raw, sr, nch, sampwidth):
    if sampwidth == 2:
        arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 4:
        arr = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError("Unsupported PCM width: %s" % sampwidth)
    if nch > 1:
        arr = arr.reshape(-1, nch).mean(axis=1)
    if sr != SAMPLE_RATE:
        try:
            import scipy.signal as signal
            gcd = np.gcd(sr, SAMPLE_RATE)
            arr = signal.resample_poly(arr, SAMPLE_RATE // gcd, sr // gcd).astype(np.float32)
        except Exception:
            import soundfile as sf
            arr = sf.resample(arr, SAMPLE_RATE, sr).astype(np.float32)
    return arr.astype(np.float32)


def decode_audio(data):
    """Декодирует байты аудио (WAV/WebM/Ogg/...) в float32 16 kHz mono."""
    if not data:
        return np.zeros(0, dtype=np.float32)
    # Сначала пробуем wave (самый частый случай из браузерного PCM).
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            arr = _pcm_to_float(
                wf.readframes(wf.getnframes()),
                wf.getframerate(),
                wf.getnchannels(),
                wf.getsampwidth(),
            )
            return arr
    except Exception:
        pass
    # Затем soundfile (ogg/flac/wav и др.).
    try:
        import soundfile as sf
        arr, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=False)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if sr != SAMPLE_RATE:
            import scipy.signal as signal
            gcd = np.gcd(sr, SAMPLE_RATE)
            arr = signal.resample_poly(arr, SAMPLE_RATE // gcd, sr // gcd).astype(np.float32)
        return arr.astype(np.float32)
    except Exception:
        pass
    out = _decode_with_ffmpeg(data)
    if out is not None:
        return out
    raise ValueError("Не удалось декодировать аудио. Отправьте WAV/Ogg/WebM или включите ffmpeg.")


def trim_silence(arr, sr=SAMPLE_RATE, threshold=0.012, pad_ms=60):
    """Обрезает тишину по краям с небольшим запасом."""
    if arr is None or len(arr) == 0:
        return np.zeros(0, dtype=np.float32)
    abs_arr = np.abs(arr)
    idx = np.flatnonzero(abs_arr > threshold)
    if len(idx) == 0:
        return arr.copy()
    pad = int(sr * pad_ms / 1000.0)
    start = max(0, int(idx[0]) - pad)
    end = min(len(arr), int(idx[-1]) + pad)
    return arr[start:end].copy()


def normalize_audio(arr, target_peak=0.92):
    """Нормализует громкость по пику, не усиливая почти пустой сигнал."""
    if arr is None or len(arr) == 0:
        return np.zeros(0, dtype=np.float32)
    peak = float(np.max(np.abs(arr)))
    if peak < 1e-5:
        return arr.astype(np.float32)
    gain = min(target_peak / peak, 12.0)
    return np.clip(arr * gain, -1.0, 1.0).astype(np.float32)


def pad_or_trim(arr, seconds=TARGET_DURATION, sr=SAMPLE_RATE):
    """Фиксирует длину сигнала (центрирование + паддинг тишиной)."""
    target = int(seconds * sr)
    arr = np.asarray(arr, dtype=np.float32)
    if len(arr) >= target:
        start = (len(arr) - target) // 2
        return arr[start:start + target].copy()
    out = np.zeros(target, dtype=np.float32)
    start = (target - len(arr)) // 2
    out[start:start + len(arr)] = arr
    return out


def process_audio(data, trim=True, normalize=True, fixed_length=True):
    """Полный конвейер: декодирование -> trim -> normalize -> fixed length."""
    arr = decode_audio(data)
    if trim:
        arr = trim_silence(arr)
    if normalize:
        arr = normalize_audio(arr)
    if fixed_length and len(arr) > 0:
        arr = pad_or_trim(arr)
    return arr


def write_wav(path, arr, sr=SAMPLE_RATE):
    """Записывает float32 сигнал как 16-bit mono WAV 16 kHz."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    arr = np.clip(np.asarray(arr, dtype=np.float32), -1.0, 1.0)
    pcm = (arr * 32767.0).astype("<i2")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def encode_wav_bytes(arr, sr=SAMPLE_RATE):
    buf = io.BytesIO()
    pcm = (np.clip(np.asarray(arr, dtype=np.float32), -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def augment(arr, sr=SAMPLE_RATE, rng=None):
    """Создаёт одну аугментированную копию: скорость, тон, шум, громкость, сдвиг."""
    rng = rng or np.random.default_rng()
    out = np.asarray(arr, dtype=np.float32).copy()
    if len(out) < sr // 4:
        return out

    # 1) Лёгкое изменение скорости (time-stretch через resample_poly + обрезка/паддинг).
    speed = float(rng.uniform(0.88, 1.14))
    if abs(speed - 1.0) > 0.01:
        import scipy.signal as signal
        new_len = max(64, int(len(out) / speed))
        old_idx = np.arange(len(out), dtype=np.float64)
        new_idx = np.linspace(0, len(out) - 1, new_len)
        out = np.interp(new_idx, old_idx, out).astype(np.float32)
        if len(out) > len(arr):
            out = out[:len(arr)]
        elif len(out) < len(arr):
            out = pad_or_trim(out, seconds=len(arr) / float(sr), sr=sr)

    # 2) Лёгкий сдвиг высоты тона (resample + восстановление длины).
    pitch = float(rng.uniform(0.94, 1.07))
    if abs(pitch - 1.0) > 0.005:
        import scipy.signal as signal
        gcd = np.gcd(sr, int(sr * pitch))
        shifted = signal.resample_poly(out, int(sr * pitch) // gcd, sr // gcd).astype(np.float32)
        out = pad_or_trim(shifted, seconds=len(arr) / float(sr), sr=sr)

    # 3) Слабый фоновый шум.
    noise_level = float(rng.uniform(0.002, 0.018))
    noise = rng.normal(0.0, noise_level, size=len(out)).astype(np.float32)
    # Сглаживаем шум, чтобы он был похож на комнатний, а не на белый треск.
    try:
        import scipy.ndimage as ndi
        noise = ndi.gaussian_filter1d(noise, sigma=2.0).astype(np.float32)
    except Exception:
        pass
    out = out + noise

    # 4) Изменение громкости.
    out = out * float(rng.uniform(0.65, 1.25))

    # 5) Микро-сдвиг по времени.
    shift = int(rng.integers(-int(sr * 0.04), int(sr * 0.04) + 1))
    if shift != 0:
        shifted_arr = np.zeros_like(out)
        if shift > 0:
            shifted_arr[shift:] = out[:-shift]
        else:
            shifted_arr[:shift] = out[-shift:]
        out = shifted_arr

    return normalize_audio(out)


def extract_features(arr, sr=SAMPLE_RATE):
    """MFCC + delta: 20 coefs * (mean, std, delta mean, delta std) = 80 признаков."""
    import librosa
    arr = np.asarray(arr, dtype=np.float32)
    if len(arr) < 256:
        arr = pad_or_trim(arr)
    with np.errstate(all="ignore"):
        mfcc = librosa.feature.mfcc(
            y=arr, sr=sr, n_mfcc=20, n_fft=400, hop_length=160,
            power=1.0,
        )
        delta = librosa.feature.delta(mfcc)
    feats = []
    for mat in (mfcc, delta):
        feats.append(np.mean(mat, axis=1))
        feats.append(np.std(mat, axis=1))
    vec = np.nan_to_num(np.concatenate(feats), nan=0.0, posinf=0.0, neginf=0.0)
    if len(vec) != FEATURE_DIM:
        vec = np.resize(vec, FEATURE_DIM)
    return vec.astype(np.float32)
