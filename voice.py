# -*- coding: utf-8 -*-
"""Голос Кати 3.0.

VoiceMouth — живой нейронный голос ru-RU-SvetlanaNeural через edge-tts.
Если сети нет или синтез не удался, включается системный pyttsx3.

VoiceEar — офлайн-слух на компактной модели Vosk (русский язык).
Модель ищется рядом с программой, в общей папке или скачивается один раз.
Микрофон автоматически ставится на паузу, пока Катя говорит.
"""
import asyncio
import ctypes
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
import zipfile

try:
    import requests
except Exception:
    requests = None

try:
    import pyttsx3
except Exception:
    pyttsx3 = None

try:
    import sounddevice as sd
except Exception:
    sd = None

try:
    from vosk import Model, KaldiRecognizer, SetLogLevel
except Exception:
    Model = None
    KaldiRecognizer = None
    SetLogLevel = None

try:
    import speech_recognition as sr
except Exception:
    sr = None


VOICE_NAME = "ru-RU-SvetlanaNeural"
VOICE_RATE = "+22%"
VOICE_PITCH = "+4Hz"
VOICE_VOLUME = "+25%"
VOICE_RETRY_RATES = ("+22%", "+15%", "+0%")
GOOGLE_TTS_URL = "https://translate.google.com/translate_tts"
GOOGLE_TTS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0 Safari/537.36"
    )
}

VOSK_MODEL_NAME = "vosk-model-small-ru-0.22"
# Словарь для мгновенного узнавания имени без интернета.
NAME_VARIANTS = ["катя", "катюша", "катенька", "катерина", "кать", "[unk]"]
NAME_GRAMMAR = json.dumps(NAME_VARIANTS, ensure_ascii=False)

MODEL_SOURCES = (
    "https://github.com/KachuaDev/Katya/releases/latest/download/"
    "vosk-model-small-ru-0.22.zip",
    "https://raw.githubusercontent.com/kystt29/capricorn/main/bundled/"
    "vosk-model-small-ru-0.22.zip",
    "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
)

SAMPLE_RATE = 16000
CHUNK_FRAMES = 4000  # 0.25 секунды


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _debug(message):
    if not os.environ.get("KATYA_DEBUG"):
        return
    try:
        root = os.path.join(
            os.environ.get("PUBLIC") or r"C:\Users\Public", "Katya"
        )
        os.makedirs(root, exist_ok=True)
        path = os.path.join(root, "voice_debug.log")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("%s  %s\n" % (time.strftime("%H:%M:%S"), message))
    except Exception:
        pass


def _writable_models_root():
    """Возвращает ASCII-папку для модели.

    Vosk в Windows не умеет открывать путь с кириллицей, поэтому
    сначала пробуем общие папки C:\\Users\\Public и C:\\ProgramData.
    """
    candidates = [
        os.path.join(
            os.environ.get("PUBLIC") or r"C:\Users\Public", "Katya", "models"
        ),
        os.path.join(
            os.environ.get("PROGRAMDATA") or r"C:\ProgramData",
            "Katya",
            "models",
        ),
        os.path.join(
            os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
            "Katya",
            "models",
        ),
        os.path.join(tempfile.gettempdir(), "Katya", "models"),
    ]
    for root in candidates:
        try:
            os.makedirs(root, exist_ok=True)
            probe = os.path.join(root, ".write_test")
            with open(probe, "w", encoding="utf-8") as handle:
                handle.write("1")
            os.remove(probe)
            return root
        except Exception:
            continue
    return os.path.join(tempfile.gettempdir(), "Katya", "models")


def _model_ok(path):
    try:
        return os.path.isfile(os.path.join(path, "am", "final.mdl")) and (
            os.path.isfile(os.path.join(path, "conf", "model.conf"))
            or os.path.isfile(os.path.join(path, "mfcc.conf"))
        )
    except Exception:
        return False


def _model_candidates():
    base = _base_dir()
    meipass = getattr(sys, "_MEIPASS", "")
    local = os.path.join(
        os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
        "Katya",
        "models",
    )
    result = [
        os.path.join(_writable_models_root(), VOSK_MODEL_NAME),
        os.path.join(local, VOSK_MODEL_NAME),
        os.path.join(base, VOSK_MODEL_NAME),
        os.path.join(base, "models", VOSK_MODEL_NAME),
    ]
    if meipass:
        result.append(os.path.join(meipass, VOSK_MODEL_NAME))
        result.append(os.path.join(meipass, "models", VOSK_MODEL_NAME))
    return result


def _zip_candidates():
    base = _base_dir()
    meipass = getattr(sys, "_MEIPASS", "")
    result = [
        os.path.join(base, VOSK_MODEL_NAME + ".zip"),
        os.path.join(base, "models", VOSK_MODEL_NAME + ".zip"),
        os.path.join(base, "vosk-model.zip"),
    ]
    if meipass:
        result.append(os.path.join(meipass, VOSK_MODEL_NAME + ".zip"))
        result.append(os.path.join(meipass, "vosk-model.zip"))
    return result


def _download_to(url, target):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    part = target + ".part"
    try:
        if requests is not None:
            with requests.get(
                url,
                stream=True,
                timeout=(15, 240),
                headers={"User-Agent": "Katya/3.0"},
            ) as response:
                response.raise_for_status()
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with open(part, "wb") as handle:
                    for chunk in response.iter_content(256 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        done += len(chunk)
                if total and done < total:
                    raise IOError("download interrupted")
        else:
            import urllib.request

            request = urllib.request.Request(
                url, headers={"User-Agent": "Katya/3.0"}
            )
            with urllib.request.urlopen(request, timeout=240) as response:
                with open(part, "wb") as handle:
                    shutil.copyfileobj(response, handle)
        if os.path.getsize(part) < 10 * 1024 * 1024:
            raise IOError("file too small")
        os.replace(part, target)
        return True
    except Exception as error:
        _debug("download failed %s: %s" % (url, error))
        try:
            os.remove(part)
        except Exception:
            pass
        return False


def _install_zip(zip_path, root):
    try:
        target = os.path.join(root, VOSK_MODEL_NAME)
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(root)
        if not _model_ok(target):
            # Иногда архив содержит вложенную папку с другим именем.
            for name in os.listdir(root):
                candidate = os.path.join(root, name)
                if os.path.isdir(candidate) and _model_ok(candidate):
                    if os.path.normcase(candidate) != os.path.normcase(target):
                        if os.path.isdir(target):
                            shutil.rmtree(target, ignore_errors=True)
                        os.replace(candidate, target)
                    break
        return _model_ok(target)
    except Exception as error:
        _debug("unzip failed: %s" % error)
        return False


def ensure_vosk_model():
    """Возвращает путь к модели или None. Может скачать её один раз."""
    root = _writable_models_root()
    target = os.path.join(root, VOSK_MODEL_NAME)

    for candidate in _model_candidates():
        if not _model_ok(candidate):
            continue
        if os.path.normcase(candidate) == os.path.normcase(target):
            return candidate
        # Копируем в ASCII-папку, иначе Vosk не откроет путь с кириллицей.
        try:
            if os.path.isdir(target):
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(candidate, target)
            if _model_ok(target):
                _debug("model copied from %s" % candidate)
                return target
        except Exception as error:
            _debug("model copy failed: %s" % error)

    for zip_path in _zip_candidates():
        if os.path.isfile(zip_path) and _install_zip(zip_path, root):
            _debug("model installed from bundled zip")
            return target

    downloads = os.path.join(
        os.environ.get("PUBLIC") or r"C:\Users\Public",
        "Katya",
        "downloads",
    )
    archive = os.path.join(downloads, VOSK_MODEL_NAME + ".zip")
    for url in MODEL_SOURCES:
        try:
            if not os.path.isfile(archive) or os.path.getsize(archive) < 10 * 1024 * 1024:
                _debug("downloading model: %s" % url)
                if not _download_to(url, archive):
                    continue
            if _install_zip(archive, root):
                _debug("model installed from download")
                return target
        except Exception as error:
            _debug("model source failed: %s" % error)
    return None


def _clean_for_speech(text):
    text = (text or "").strip()
    if not text:
        return ""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "ссылка", text)
    text = re.sub(r"[*_`#>|]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 1000:
        text = text[:1000].rsplit(" ", 1)[0] + "..."
    return text


def _play_mp3(path):
    """Проигрывает MP3 через winmm и ждёт окончания."""
    try:
        winmm = ctypes.WinDLL("winmm", use_last_error=True)
        mci = winmm.mciSendStringW
        mci.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        mci.restype = ctypes.c_uint
        alias = "katya_tts_%s" % uuid.uuid4().hex[:10]
        buffer = ctypes.create_unicode_buffer(512)

        def send(command):
            return mci(command, buffer, 512, None)

        send("close %s" % alias)
        result = send('open "%s" type mpegvideo alias %s' % (path, alias))
        if result != 0:
            result = send('open "%s" alias %s' % (path, alias))
        if result != 0:
            _debug("mci open failed: %s" % buffer.value)
            return False
        try:
            send("setaudio %s volume to 1000" % alias)
            result = send("play %s wait" % alias)
            if result != 0:
                _debug("mci play failed: %s" % buffer.value)
            return result == 0
        finally:
            send("close %s" % alias)
    except Exception as error:
        _debug("mci error: %s" % error)
        return False


class VoiceMouth:
    def __init__(self):
        self._lock = threading.Lock()
        self._engine = None
        self._engine_failed = False
        self.last_error = ""
        self._cache_dir = os.path.join(
            tempfile.gettempdir(), "Katya", "voice_cache"
        )
        # Если edge-tts не отдал аудио, не ждём его снова 3 минуты,
        # чтобы рекламная фраза повторялась мгновенно через Google TTS.
        self._edge_block_until = 0.0
        self._precaching = False
        try:
            os.makedirs(self._cache_dir, exist_ok=True)
        except Exception:
            self._cache_dir = tempfile.gettempdir()

    def say(self, text, quality=False):
        text = _clean_for_speech(text)
        if not text:
            return
        with self._lock:
            # Обычный диалог: сначала быстрый и стабильный Google TTS.
            # Рекламная фраза: сначала более живой нейроголос Светланы.
            if quality:
                if self._say_neural(text, timeout=12.0):
                    return
                if self._say_google(text):
                    return
            else:
                if self._say_google(text):
                    return
                if self._say_neural(text, timeout=20.0):
                    return
            self._say_system(text)

    def _cache_path(self, kind, text):
        digest = hashlib.sha1(
            ("%s|%s" % (kind, text)).encode("utf-8")
        ).hexdigest()[:20]
        return os.path.join(self._cache_dir, "%s_%s.mp3" % (kind, digest))

    def _trim_cache(self):
        try:
            files = [
                os.path.join(self._cache_dir, name)
                for name in os.listdir(self._cache_dir)
                if name.endswith(".mp3")
            ]
            if len(files) <= 80:
                return
            files.sort(key=os.path.getmtime)
            for path in files[: len(files) - 60]:
                try:
                    os.remove(path)
                except Exception:
                    pass
        except Exception:
            pass

    def _ensure_edge_audio(self, text, timeout=30.0, allow_concurrent=False):
        """Синтезирует фразу голосом Светланы и кладёт в кэш.

        Возвращает путь к готовому mp3 или None. Если сервис не отдал
        аудио, ставим паузу на 3 минуты, чтобы не тормозить повторы.
        """
        try:
            import edge_tts
        except Exception as error:
            self.last_error = "edge_tts: %s" % error
            return None

        rates = VOICE_RETRY_RATES
        for rate in rates:
            path = self._cache_path(
                "edge",
                "%s|%s|%s|%s|%s" % (text, VOICE_NAME, rate, VOICE_PITCH, VOICE_VOLUME),
            )
            if os.path.isfile(path) and os.path.getsize(path) > 500:
                self._edge_block_until = 0.0
                return path

        if time.time() < self._edge_block_until:
            self.last_error = "edge_tts: temporarily skipped"
            return None
        # Фоновая подготовка уже идёт — не ждём её, играем Google.
        if self._precaching and not allow_concurrent:
            self.last_error = "edge_tts: preparing"
            return None

        for rate in rates:
            path = self._cache_path(
                "edge",
                "%s|%s|%s|%s|%s" % (text, VOICE_NAME, rate, VOICE_PITCH, VOICE_VOLUME),
            )
            temp_path = "%s.%s.part" % (path, uuid.uuid4().hex[:8])

            async def synth():
                communicate = edge_tts.Communicate(
                    text, VOICE_NAME, rate=rate, pitch=VOICE_PITCH,
                    volume=VOICE_VOLUME,
                )
                await communicate.save(temp_path)

            try:
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
                asyncio.run(asyncio.wait_for(synth(), timeout=timeout))
                if (
                    not os.path.isfile(temp_path)
                    or os.path.getsize(temp_path) < 500
                ):
                    self.last_error = "edge_tts: empty audio"
                    continue
                try:
                    os.replace(temp_path, path)
                except Exception:
                    pass
                self._edge_block_until = 0.0
                self._trim_cache()
                return path
            except Exception as error:
                self.last_error = "edge_tts: %s" % error
                _debug("tts failed (%s): %s" % (rate, error))
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
        self._edge_block_until = time.time() + 180.0
        return None

    def _say_neural(self, text, timeout=30.0):
        path = self._ensure_edge_audio(text, timeout=timeout)
        if not path:
            return False
        if _play_mp3(path):
            self._edge_block_until = 0.0
            return True
        self.last_error = "edge_tts: playback failed"
        return False

    def _google_chunks(self, text):
        # Короткую фразу читаем одним куском без лишних пауз.
        if len(text) <= 170:
            return [text]
        parts = re.split(r"(?<=[.!?;:])\s+", text)
        chunks = []
        for part in parts:
            part = (part or "").strip()
            while len(part) > 170:
                cut = part.rfind(" ", 0, 170)
                if cut <= 0:
                    cut = 170
                chunks.append(part[:cut].strip())
                part = part[cut:].strip()
            if part:
                chunks.append(part)
        return chunks or [text[:170]]

    def _ensure_google_chunk(self, chunk):
        """Возвращает путь к mp3 Google TTS для куска текста или None."""
        if requests is None:
            return None
        path = self._cache_path("google", chunk)
        if os.path.isfile(path) and os.path.getsize(path) > 500:
            return path
        try:
            response = requests.get(
                GOOGLE_TTS_URL,
                params={
                    "ie": "UTF-8",
                    "client": "tw-ob",
                    "tl": "ru",
                    "q": chunk,
                },
                headers=GOOGLE_TTS_HEADERS,
                timeout=(5, 20),
            )
        except Exception as error:
            self.last_error = "google_tts: %s" % error
            _debug("google tts failed: %s" % error)
            return None
        data = response.content or b""
        audio_ok = (
            response.ok
            and len(data) > 800
            and (
                data[:3] == b"ID3"
                or data[:2] in (b"\xff\xfb", b"\xff\xf3")
                or "audio" in (response.headers.get("Content-Type") or "")
            )
        )
        if not audio_ok:
            self.last_error = "google_tts: bad response"
            return None
        temp_path = "%s.%s.part" % (path, uuid.uuid4().hex[:8])
        try:
            with open(temp_path, "wb") as handle:
                handle.write(data)
            os.replace(temp_path, path)
        except Exception as error:
            self.last_error = "google_tts: %s" % error
            return None
        return path

    def _say_google(self, text):
        if requests is None:
            return False
        played = False
        for chunk in self._google_chunks(text):
            path = self._ensure_google_chunk(chunk)
            if not path:
                return False
            # Проигрываем файл ровно один раз: из кэша или после загрузки.
            if not _play_mp3(path):
                self.last_error = "google_tts: playback failed"
                return False
            played = True
        if played:
            self._trim_cache()
        return played

    def precache(self, text):
        """Заранее готовит рекламную фразу, чтобы запись шла без задержек."""
        text = _clean_for_speech(text)
        if not text:
            return

        def worker():
            try:
                # Сначала быстрый Google TTS — им можно озвучить сразу.
                with self._lock:
                    for chunk in self._google_chunks(text):
                        self._ensure_google_chunk(chunk)
                # Затем пробуем живой нейроголос в фоне.
                self._precaching = True
                try:
                    self._ensure_edge_audio(
                        text, timeout=20.0, allow_concurrent=True
                    )
                finally:
                    self._precaching = False
            except Exception:
                self._precaching = False

        threading.Thread(target=worker, daemon=True).start()

    def _ensure_engine(self):
        if self._engine is not None or self._engine_failed:
            return self._engine
        if pyttsx3 is None:
            self._engine_failed = True
            return None
        try:
            try:
                import pythoncom

                pythoncom.CoInitialize()
            except Exception:
                pass
            engine = pyttsx3.init()
            engine.setProperty("rate", 220)
            engine.setProperty("volume", 1.0)
            try:
                for voice in engine.getProperty("voices"):
                    voice_id = (voice.id or "").lower()
                    voice_name = (voice.name or "").lower()
                    if (
                        "ru" in voice_id
                        or "russian" in voice_name
                        or "irina" in voice_name
                        or "pavel" in voice_name
                    ):
                        engine.setProperty("voice", voice.id)
                        break
            except Exception:
                pass
            self._engine = engine
        except Exception as error:
            self.last_error = "pyttsx3: %s" % error
            self._engine_failed = True
            self._engine = None
        return self._engine

    def _say_system(self, text):
        engine = self._ensure_engine()
        if engine is None:
            return
        try:
            engine.say(text)
            engine.runAndWait()
        except Exception as error:
            self.last_error = "pyttsx3: %s" % error
            try:
                engine.stop()
            except Exception:
                pass
            self._engine = None
            engine = self._ensure_engine()
            if engine is None:
                return
            try:
                engine.say(text)
                engine.runAndWait()
            except Exception:
                pass


class VoiceEar:
    def __init__(self):
        self._lock = threading.Lock()
        self._paused = threading.Event()
        self._ready = threading.Event()
        self._model = None
        self._stream = None
        self._sr_recognizer = None
        self._sr_microphone = None
        self.last_error = ""
        threading.Thread(target=self._prepare, daemon=True).start()

    @property
    def available(self):
        return self._model is not None or self._sr_recognizer is not None

    @property
    def ready(self):
        return self._ready.is_set()

    def pause(self):
        self._paused.set()

    def resume(self):
        self._paused.clear()

    def _prepare(self):
        try:
            if Model is not None and sd is not None:
                if SetLogLevel is not None:
                    try:
                        SetLogLevel(-1)
                    except Exception:
                        pass
                path = ensure_vosk_model()
                if path:
                    try:
                        self._model = Model(path)
                        if self._open_stream():
                            _debug("vosk ready: %s" % path)
                        else:
                            _debug("vosk model loaded, но микрофон не открылся")
                    except Exception as error:
                        self.last_error = "vosk: %s" % error
                        _debug("vosk load failed: %s" % error)
                        self._model = None
        finally:
            if self._model is None:
                self._prepare_sr()
            self._ready.set()

    def _open_stream(self):
        if sd is None:
            return False
        try:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=CHUNK_FRAMES,
            )
            stream.start()
            self._stream = stream
            return True
        except Exception as error:
            self.last_error = "microphone: %s" % error
            _debug("microphone open failed: %s" % error)
            self._stream = None
            return False

    def _read_chunk(self):
        if self._stream is None and not self._open_stream():
            return None
        try:
            data, _overflowed = self._stream.read(CHUNK_FRAMES)
            return bytes(data)
        except Exception as error:
            _debug("microphone read failed: %s" % error)
            self._open_stream()
            return None

    def _prepare_sr(self):
        if sr is None:
            return
        try:
            recognizer = sr.Recognizer()
            recognizer.pause_threshold = 0.6
            recognizer.non_speaking_duration = 0.3
            recognizer.dynamic_energy_threshold = True
            recognizer.energy_threshold = 300
            microphone = sr.Microphone()
            try:
                with microphone as source:
                    recognizer.adjust_for_ambient_noise(source, duration=0.3)
            except Exception:
                pass
            self._sr_recognizer = recognizer
            self._sr_microphone = microphone
        except Exception as error:
            self.last_error = "speech_recognition: %s" % error

    def listen(self, seconds=5, phrase_time_limit=6):
        if self._model is not None:
            return self._recognize_vosk(
                seconds, phrase_time_limit, grammar=None
            )
        return self._listen_sr(seconds)

    def listen_for_name(self, seconds=2, phrase_time_limit=6):
        """Быстрое ожидание имени «Катя» по словарю Vosk."""
        if self._model is not None:
            return self._recognize_vosk(
                seconds,
                phrase_time_limit,
                grammar=NAME_GRAMMAR,
                stop_on_name=True,
            )
        return self._listen_sr(seconds)

    def _recognize_vosk(
        self, seconds=5, phrase_time_limit=6, grammar=None, stop_on_name=False
    ):
        if self._model is None or KaldiRecognizer is None:
            return None
        if self._paused.is_set():
            return None
        if not self._lock.acquire(blocking=False):
            return None
        try:
            try:
                full = KaldiRecognizer(self._model, SAMPLE_RATE)
                name_rec = (
                    KaldiRecognizer(self._model, SAMPLE_RATE, grammar)
                    if grammar
                    else None
                )
            except Exception as error:
                self.last_error = "vosk recognizer: %s" % error
                _debug("recognizer failed: %s" % error)
                return None

            wait_until = time.time() + max(1.0, float(seconds or 5))
            speech_started = None
            last_full = ""
            name_hit = None
            name_hit_at = 0.0
            hard_deadline = wait_until + max(1.0, float(phrase_time_limit or 6))

            while True:
                if self._paused.is_set():
                    return None
                now = time.time()
                if speech_started is None and now > wait_until:
                    return None
                if speech_started is not None:
                    if now - speech_started > max(1.0, float(phrase_time_limit or 6)):
                        break
                if now > hard_deadline:
                    break

                chunk = self._read_chunk()
                if chunk is None:
                    time.sleep(0.03)
                    continue

                # Отсекаем тишину, чтобы Vosk не выдумывал слова из шума.
                if _rms(chunk) > 180 and speech_started is None:
                    speech_started = time.time()

                full_text = ""
                try:
                    if full.AcceptWaveform(chunk):
                        full_text = _json_text(full.Result())
                    else:
                        partial = _json_partial(full.PartialResult())
                        if partial:
                            last_full = partial
                except Exception:
                    break

                if name_rec is not None:
                    try:
                        if name_rec.AcceptWaveform(chunk):
                            candidate = _json_text(name_rec.Result())
                        else:
                            candidate = _json_partial(name_rec.PartialResult())
                    except Exception:
                        candidate = ""
                    found = _name_word(candidate)
                    if found and name_hit is None:
                        name_hit = found
                        name_hit_at = time.time()
                        _debug("name detected: %s" % found)

                if stop_on_name and name_hit is not None:
                    # Даём долю секунды, чтобы полный распознаватель
                    # успел захватить команду, сказанную вместе с именем.
                    if full_text:
                        return full_text
                    if time.time() - name_hit_at >= 0.25:
                        return last_full.strip() or name_hit

                if not stop_on_name and full_text:
                    return full_text

            try:
                final_text = _json_text(full.FinalResult())
            except Exception:
                final_text = ""
            result = (final_text or last_full or "").strip()
            if not result and stop_on_name:
                result = name_hit or ""
            return result or None
        finally:
            self._lock.release()

    def _listen_sr(self, seconds=5):
        if self._sr_recognizer is None or self._sr_microphone is None:
            return None
        if self._paused.is_set():
            return None
        if not self._lock.acquire(blocking=False):
            return None
        try:
            with self._sr_microphone as source:
                audio = self._sr_recognizer.listen(
                    source,
                    timeout=max(1, int(seconds or 2)),
                    phrase_time_limit=6,
                )
            try:
                text = self._sr_recognizer.recognize_google(
                    audio, language="ru-RU"
                )
            except Exception:
                return None
            return (text or "").strip() or None
        except Exception:
            return None
        finally:
            self._lock.release()


def _rms(chunk):
    try:
        if not chunk:
            return 0
        total = 0
        count = 0
        for index in range(0, len(chunk) - 1, 2):
            sample = int.from_bytes(chunk[index:index + 2], "little", signed=True)
            total += sample * sample
            count += 1
        if not count:
            return 0
        return int((total / count) ** 0.5)
    except Exception:
        return 0


def _json_text(raw):
    try:
        return (json.loads(raw or "{}").get("text") or "").strip()
    except Exception:
        return ""


def _json_partial(raw):
    try:
        return (json.loads(raw or "{}").get("partial") or "").strip()
    except Exception:
        return ""


def _name_word(text):
    for word in (text or "").lower().replace("ё", "е").split():
        word = word.strip(".,!?;:-")
        if word in ("катя", "катюша", "катенька", "катерина", "кать"):
            return word
    return ""
