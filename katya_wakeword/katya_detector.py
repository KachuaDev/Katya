# -*- coding: utf-8 -*-
"""Готовый модуль детектора wake word «Катя» для импорта в основной проект.

Пример использования:
    from katya_wakeword.katya_detector import KatyaWakeWordDetector
    detector = KatyaWakeWordDetector()
    if detector.is_wake_word(audio_bytes):
        print("Катя услышана!")

audio_bytes — WAV/WebM/Ogg, numpy-массив float32 16 kHz или путь к файлу.
"""
import os
import pickle

import numpy as np

from audio_utils import FEATURE_DIM, SAMPLE_RATE, TARGET_DURATION, extract_features, process_audio

DEFAULT_MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "katya_wakeword.pkl")


class KatyaWakeWordDetector:
    """Лёгкий CPU-детектор ключевого слова «Катя» (MFCC + MLP)."""

    def __init__(self, model_path=None, threshold=0.65, sample_rate=SAMPLE_RATE):
        self.model_path = model_path or DEFAULT_MODEL
        self.threshold = float(threshold)
        self.sample_rate = int(sample_rate)
        self.model = None
        self.last_confidence = 0.0
        if os.path.exists(self.model_path):
            self.load()
        else:
            raise FileNotFoundError(
                "Модель не найдена: %s. Обучите её в веб-интерфейсе «Катя»." % self.model_path
            )

    def load(self, model_path=None):
        if model_path:
            self.model_path = model_path
        with open(self.model_path, "rb") as handle:
            self.model = pickle.load(handle)
        return self

    def _to_audio(self, audio):
        if isinstance(audio, (str, os.PathLike)):
            with open(audio, "rb") as handle:
                audio = handle.read()
        if isinstance(audio, (bytes, bytearray, memoryview)):
            return process_audio(
                bytes(audio),
                trim=True,
                normalize=True,
                fixed_length=True,
            )
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
        if arr.size and float(np.max(np.abs(arr))) > 1.5:
            arr = arr / 32768.0
        arr = process_audio(
            arr.astype(np.float32).tobytes(),
            trim=True,
            normalize=True,
            fixed_length=True,
        )
        return arr

    def _proba(self, vec):
        m = self.model
        out = (np.asarray(vec, dtype=np.float64) - m["scaler_mean"].astype(np.float64)) / m["scaler_scale"].astype(np.float64)
        for w, b in zip(m["weights"][:-1], m["biases"][:-1]):
            out = np.maximum(0.0, out @ w + b)
        logit = (out @ m["weights"][-1] + m["biases"][-1]).reshape(-1)[0]
        return float(1.0 / (1.0 + np.exp(-np.clip(logit, -30.0, 30.0))))

    def predict(self, audio):
        """Возвращает вероятность того, что на аудио сказано «Катя» (0.0..1.0)."""
        if self.model is None:
            self.load()
        arr = self._to_audio(audio)
        if arr is None or len(arr) == 0:
            self.last_confidence = 0.0
            return 0.0
        vec = extract_features(arr)
        if len(vec) != FEATURE_DIM:
            vec = np.resize(vec, FEATURE_DIM)
        conf = self._proba(vec)
        self.last_confidence = conf
        return conf

    def predict_from_file(self, path):
        return self.predict(path)

    def is_wake_word(self, audio, threshold=None):
        """True, если уверенность превышает порог (по умолчанию self.threshold)."""
        conf = self.predict(audio)
        return conf >= (self.threshold if threshold is None else float(threshold))

    def listen(self, callback=None, threshold=None, window_seconds=None, hop_seconds=0.4,
               device=None, stop_event=None):
        """Непрерывная прослушка микрофона через sounddevice.

        Вызывает callback(confidence, detected) для каждого окна.
        Требует установленный sounddevice. Блокирует поток, пока stop_event не установлен.
        """
        import sounddevice as sd

        window = float(window_seconds or TARGET_DURATION)
        size = int(window * self.sample_rate)
        hop = max(1, int(hop_seconds * self.sample_rate))
        buf = np.zeros(size, dtype=np.float32)

        def _on_data(indata, frames, time_info, status):
            chunk = indata.reshape(-1).astype(np.float32)
            buf[:-len(chunk)] = buf[len(chunk):]
            buf[-len(chunk):] = chunk
            conf = self.predict(buf.copy())
            detected = conf >= (self.threshold if threshold is None else float(threshold))
            if callback:
                callback(conf, detected)

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=hop,
            device=device,
            callback=_on_data,
        ):
            while not (stop_event and stop_event.is_set()):
                if stop_event:
                    stop_event.wait(0.1)
                else:
                    import time
                    time.sleep(0.1)


__all__ = ["KatyaWakeWordDetector"]
