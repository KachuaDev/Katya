# -*- coding: cp1251 -*-
import threading

sr = None
pyttsx3 = None
sd = None


def _load_sr():
    global sr
    if sr is not None:
        return sr
    try:
        import speech_recognition as _sr
        sr = _sr
    except Exception:
        sr = None
    return sr


def _load_pyttsx3():
    global pyttsx3
    if pyttsx3 is not None:
        return pyttsx3
    try:
        import pyttsx3 as _pyttsx3
        pyttsx3 = _pyttsx3
    except Exception:
        pyttsx3 = None
    return pyttsx3


def _load_sd():
    global sd
    if sd is not None:
        return sd
    try:
        import sounddevice as _sd
        sd = _sd
    except Exception:
        sd = None
    return sd


class VoiceEar:
    def __init__(self):
        self.r = None
        self._lock = threading.Lock()

    def _ensure(self):
        if self.r is not None:
            return self.r
        mod = _load_sr()
        if mod is None:
            return None
        with self._lock:
            if self.r is None:
                self.r = mod.Recognizer()
        return self.r

    def listen(self, seconds=5, phrase_time_limit=None):
        recognizer = self._ensure()
        sd_mod = _load_sd()
        sr_mod = _load_sr()
        if recognizer is None or sd_mod is None or sr_mod is None:
            return ""
        fs = 16000
        duration = max(1, float(seconds))
        limit = phrase_time_limit if phrase_time_limit is not None else duration
        try:
            limit = max(1.0, float(limit))
        except Exception:
            limit = duration
        print("Слушаю (%.1f сек.)..." % duration)
        try:
            recording = sd_mod.rec(
                int(duration * fs),
                samplerate=fs,
                channels=1,
                dtype="int16",
            )
            sd_mod.wait()
            audio = sr_mod.AudioData(recording.tobytes(), fs, 2)
            text = recognizer.recognize_google(
                audio,
                language="ru-RU",
                show_all=False,
            )
            if text:
                text = str(text).strip()
                print("Ты сказал:", text)
                return text
            return ""
        except Exception:
            return ""


class VoiceMouth:
    def __init__(self):
        self.engine = None
        self._lock = threading.Lock()

    def _ensure(self):
        if self.engine is not None:
            return self.engine
        mod = _load_pyttsx3()
        if mod is None:
            return None
        with self._lock:
            if self.engine is None:
                engine = mod.init()
                try:
                    engine.setProperty("rate", 185)
                except Exception:
                    pass
                self.engine = engine
        return self.engine

    def say(self, text):
        engine = self._ensure()
        if engine is None:
            return
        with self._lock:
            try:
                engine.say(text)
                engine.runAndWait()
            except Exception:
                pass
