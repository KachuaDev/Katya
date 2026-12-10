# -*- coding: cp1251 -*-
import speech_recognition as sr
import pyttsx3
import sounddevice as sd


class VoiceEar:
    def __init__(self):
        self.r = sr.Recognizer()

    def listen(self, seconds=5):
        fs = 16000
        print("Слушаю (%d сек.)..." % seconds)
        try:
            recording = sd.rec(int(seconds * fs), samplerate=fs, channels=1, dtype="int16")
            sd.wait()
            audio = sr.AudioData(recording.tobytes(), fs, 2)
            text = self.r.recognize_google(audio, language="ru-RU")
            print("Ты сказал:", text)
            return text
        except Exception:
            return ""


class VoiceMouth:
    def __init__(self):
        self.engine = pyttsx3.init()
        try:
            self.engine.setProperty("rate", 185)
        except Exception:
            pass

    def say(self, text):
        try:
            self.engine.say(text)
            self.engine.runAndWait()
        except Exception:
            pass
