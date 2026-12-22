# -*- coding: utf-8 -*-
import base64
import datetime
import hashlib
import hmac
import io
import os
import sys
import threading
import time
import uuid
import warnings

warnings.filterwarnings("ignore")

try:
    import requests
except Exception:
    requests = None

try:
    import ollama
except Exception:
    ollama = None

try:
    from gigachat import GigaChat
except Exception:
    GigaChat = None


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------
# Прямой GigaChat API (без внешнего сервера и туннеля).
#
# ENCRYPTED_GIGACHAT_KEY = base64(XOR(ключ, SHA-256(мастер-пароль))).
# Значения ниже автоматически заполняет encrypt_key.py из локального .env.
# Открытый ключ GigaChat в коде и в сборке не хранится.
# ---------------------------------------------------------------------------
ENCRYPTED_GIGACHAT_KEY = "zxlkDr/XVTWpyKqipVhT9hFidjAlaZSCcRernypmDVfYN0oKvepNNqrYi7ymAGKpBEwMbiZ5pZZyF5qAPFgzEdsnSRK8+Vorq9/T4qU9U/IHdhxpMlePmHM5o9spdjxKzAwfWw=="
PRO_KEY_HASH_HEX = "825d2266f2bd035ce48ce3d6e86a059b4b2146037f2dc6ef3d43c0e8700c6623"

GIGACHAT_MODEL = "GigaChat-2"
GIGACHAT_VISION_MODEL = "GigaChat-2-Pro"  # оставлено для совместимости; в PRO-штурмане не используется
GIGACHAT_IMAGE_INTERVAL = 1.2

# PRO-штурман: собственная квантованная VLM в локальной Ollama (без облака).
OLLAMA_URL = "http://localhost:11434"
NAVIGATOR_MODEL = "katya-navigator:q4"
NAVIGATOR_IMAGE_SIZE = (768, 432)
NAVIGATOR_IMAGE_QUALITY = 65
NAVIGATOR_KEEP_ALIVE = "30m"
NAVIGATOR_MOTION_THRESHOLD = 3.0
NAVIGATOR_SYSTEM_PROMPT = (
    "Ты игровой штурман Катя. По скриншоту дай ОДНУ короткую тактическую "
    "команду по-русски (2–7 слов), что делать прямо сейчас: направление, "
    "опасность, действие. Если на экране не игра, пауза или ситуация не "
    "изменилась — ответь строго: ПАУЗА. Без рассуждений."
)
NAVIGATOR_PROMPT = "Что делать прямо сейчас? Дай одну короткую тактическую команду."

FREE_CLOUD_URL = "https://text.pollinations.ai/openai"
KEY_SALT = "KATYA_SECRET_2026"
LICENSE_TERMS = (1, 3, 6, 12)

# Быстрые модели без "размышлений". qwen3-vl тратит весь лимит
# на reasoning и возвращает пустой ответ, поэтому для чата берём Qwen2.5.
FAST_TEXT_MODEL = "qwen2.5:3b"
FAST_VISION_MODEL = "qwen2.5vl:3b"
TEXT_MODEL_CANDIDATES = (FAST_TEXT_MODEL, "qwen2.5:1.5b", "llama3.2:3b")
VISION_MODEL_CANDIDATES = (FAST_VISION_MODEL, "qwen3-vl:4b", "qwen3-vl:2b")


# Живой, харизматичный стиль ответов Кати
KATYA_STYLE = (
    "Ты Катя - живой, харизматичный голосовой помощник на ПК. "
    "Отвечай по-русски кратко: 1-2 предложения, дружелюбно, с лёгким юмором. "
    "Никаких длинных рассуждений, списков и разметки. "
    "Если слова распознаны с ошибками - догадайся по смыслу и ответь по делу."
)


def _xor_bytes(data, key):
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _xor_key():
    """32-байтовый ключ XOR = SHA-256 мастер-пароля."""
    try:
        key = bytes.fromhex(PRO_KEY_HASH_HEX)
    except Exception:
        return b""
    return key if len(key) == 32 else b""


def _looks_like_credentials(value):
    if not value or len(value) < 16 or len(value) > 4096:
        return False
    if any(not (32 <= ord(ch) < 127) for ch in value):
        return False
    if any(ch.isspace() for ch in value):
        return False
    return any(ch.isalnum() for ch in value)


def _decrypt_gigachat_credentials():
    """Расшифровывает GIGACHAT_CREDENTIALS встроенным ключом."""
    if not ENCRYPTED_GIGACHAT_KEY:
        return ""
    key = _xor_key()
    if not key:
        return ""
    try:
        raw = base64.b64decode(ENCRYPTED_GIGACHAT_KEY.encode("ascii"))
    except Exception:
        return ""
    try:
        plain = _xor_bytes(raw, key).decode("utf-8").strip()
    except Exception:
        return ""
    return plain if _looks_like_credentials(plain) else ""


def _password_matches(password):
    key = _xor_key()
    if not key or not password:
        return False
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return hmac.compare_digest(digest, key)


def get_hwid():
    """Стабильный идентификатор компьютера для привязки лицензии."""
    try:
        import winreg

        access = winreg.KEY_READ
        try:
            access |= winreg.KEY_WOW64_64KEY
        except Exception:
            pass
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            access,
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "MachineGuid")
        value = str(value or "").strip()
        if value:
            return hashlib.sha256(
                ("KATYA-HWID-" + value).encode("utf-8")
            ).hexdigest()[:32].upper()
    except Exception:
        pass
    try:
        return hashlib.sha256(
            ("KATYA-HWID-" + str(uuid.getnode())).encode("utf-8")
        ).hexdigest()[:32].upper()
    except Exception:
        return "UNKNOWN"


def _parse_expiry(value):
    try:
        return datetime.date.fromisoformat(str(value or "")[:10])
    except Exception:
        return None


def _local_expiry(key):
    """Локальная проверка формата и срока - запасной вариант без сети."""
    parts = (key or "").strip().upper().split("-")
    if len(parts) != 4 or parts[0] != "KATYA":
        return None
    term = parts[1]
    if len(term) < 2 or not term.endswith("M") or not term[:-1].isdigit():
        return None
    months = int(term[:-1])
    if months not in LICENSE_TERMS:
        return None
    date_str = parts[2]
    if len(date_str) != 8 or not date_str.isdigit():
        return None
    try:
        expiry = datetime.date(
            int(date_str[:4]), int(date_str[4:6]), int(date_str[6:8])
        )
    except ValueError:
        return None
    raw = "%dM-%s-%s" % (months, date_str, KEY_SALT)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4].upper()
    if digest != parts[3]:
        return None
    if expiry < datetime.date.today():
        return None
    return expiry


class AiBrain:
    def __init__(self, model_name):
        self.model_name = model_name
        self.vision_model = model_name
        self.text_model = ""
        self._models_lock = threading.Lock()
        self._models_resolved = False
        self._autopull_started = False
        self.current_game = "Неизвестная игра"

        # Pro выключен до ввода пароля/ключа: зашифрованный ключ остаётся
        # зашифрованным, клиенты GigaChat не создаются.
        self.is_pro = False
        self.license_key = ""
        self.license_expiry = None
        self._gigachat_credentials = ""
        self._giga_lock = threading.Lock()
        self._giga_clients = {}

        # PRO-штурман: локальная квантованная модель или лёгкий резерв.
        self._navigator_lock = threading.Lock()
        self.navigator_mode = "checking"  # "local" | "fallback"
        self._navigator_check_at = 0.0
        self._nav_last_thumb = None
        self.navigator_last_ms = 0.0

        self.hwid = get_hwid()

        self._image_lock = threading.Lock()
        self._last_image_at = 0.0
        self._last_image_answer = None
        self.image_interval = GIGACHAT_IMAGE_INTERVAL

        self.last_error = ""
        self.history = []
        self._history_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Модели Ollama (Free-режим)
    # ------------------------------------------------------------------
    def _installed_models(self):
        # 1) Через python-пакет ollama.
        if ollama is not None:
            try:
                data = ollama.list()
                items = getattr(data, "models", None)
                if items is None and isinstance(data, dict):
                    items = data.get("models", [])
                names = set()
                for item in items or []:
                    if isinstance(item, dict):
                        name = item.get("model") or item.get("name") or ""
                    else:
                        name = getattr(item, "model", "") or getattr(item, "name", "")
                    if name:
                        names.add(str(name))
                if names:
                    return names
            except Exception:
                pass
        # 2) Прямой HTTP fallback (работает без python-пакета ollama).
        if requests is not None:
            try:
                resp = requests.get("http://127.0.0.1:11434/api/tags", timeout=(2, 5))
                if resp.ok:
                    data = resp.json()
                    names = set()
                    for item in (data.get("models") or []):
                        name = (item.get("model") or item.get("name") or "").strip()
                        if name:
                            names.add(name)
                    return names
            except Exception:
                pass
        return set()

    def _resolve_models(self, allow_pull=True):
        installed = self._installed_models()
        text = ""
        env_text = (os.getenv("KATYA_TEXT_MODEL") or "").strip()
        if env_text and env_text in installed:
            text = env_text
        if not text:
            for name in TEXT_MODEL_CANDIDATES:
                if name in installed:
                    text = name
                    break
        if not text and installed:
            # Берём первую доступную модель как текстовую.
            text = sorted(installed)[0]

        vision = ""
        env_vision = (os.getenv("KATYA_VISION_MODEL") or "").strip()
        if env_vision and env_vision in installed:
            vision = env_vision
        if not vision:
            for name in VISION_MODEL_CANDIDATES:
                if name in installed:
                    vision = name
                    break
        # Не используем чисто текстовую модель как vision.
        if not vision:
            # fallback: любая установленная модель с признаками vision
            for name in installed:
                low = name.lower()
                if any(k in low for k in ("vl", "vision", "llava", "moondream", "minicpm-v")):
                    vision = name
                    break
        if not vision:
            vision = self.vision_model or FAST_VISION_MODEL

        need_pull = False
        with self._models_lock:
            self.text_model = text or self.text_model
            self.vision_model = vision
            self._models_resolved = True
            if allow_pull and not self.text_model and not self._autopull_started:
                self._autopull_started = True
                need_pull = True
        if need_pull:
            threading.Thread(target=self._pull_fast_model, daemon=True).start()
        return self.text_model

    def _pull_fast_model(self):
        """Один раз докачивает быструю модель, если её нет на ПК."""
        try:
            import shutil
            free = shutil.disk_usage(_base_dir()).free
            if free < 4 * 1024 ** 3:
                return
            if ollama is not None:
                ollama.pull(FAST_TEXT_MODEL)
                self._resolve_models(allow_pull=False)
                return
            # HTTP fallback
            if requests is not None:
                requests.post(
                    "http://127.0.0.1:11434/api/pull",
                    json={"name": FAST_TEXT_MODEL, "stream": False},
                    timeout=(5, 600),
                )
                self._resolve_models(allow_pull=False)
        except Exception as error:
            self._log("ollama:скачивание", FAST_TEXT_MODEL, error)

    # ------------------------------------------------------------------
    # Pro-режим: прямой GigaChat
    # ------------------------------------------------------------------
    def set_pro(self, status, key_or_pass=None):
        """Включает/выключает Pro.

        Принимает мастер-пароль (KATYA-PRO-2026) или валидный
        лицензионный ключ KATYA-{M}M-{YYYYMMDD}-{HASH}. Ключ GigaChat
        расшифровывается только после успешной проверки.
        """
        if not status:
            self.is_pro = False
            self.license_key = ""
            self.license_expiry = None
            self._gigachat_credentials = ""
            self._reset_gigachat_clients()
            return False

        credential = (key_or_pass or "").strip()
        if not credential:
            self.last_error = "Введите пароль доступа Pro."
            return False

        max_len = 128
        if len(credential) > max_len:
            self.last_error = "Слишком длинный пароль или ключ."
            return False

        # 1) Мастер-пароль Pro.
        if _password_matches(credential):
            credentials = _decrypt_gigachat_credentials()
            if not credentials:
                self.last_error = (
                    "Ключ GigaChat не настроен в этой сборке. "
                    "Запустите encrypt_key.py и пересоберите exe."
                )
                return False
            self._gigachat_credentials = credentials
            self.is_pro = True
            self.license_key = ""
            self.license_expiry = None
            self.last_error = ""
            return True

        # 2) Лицензионный ключ с локальной проверкой срока.
        expiry = _local_expiry(credential)
        if expiry is not None:
            credentials = _decrypt_gigachat_credentials()
            if not credentials:
                self.last_error = "Ключ GigaChat не настроен в этой сборке."
                return False
            self._gigachat_credentials = credentials
            self.is_pro = True
            self.license_key = credential.upper()
            self.license_expiry = expiry
            self.last_error = ""
            return True

        self.last_error = "Неверный пароль доступа или лицензионный ключ."
        return False

    def verify_license(self, key):
        """Локальная проверка ключа (совместимость со старым UI)."""
        key = (key or "").strip()
        result = {
            "ok": False,
            "error": "",
            "rejected": False,
            "offline": True,
            "expiry": None,
            "hwid": self.hwid,
        }
        if not key:
            result["error"] = "Введите ключ активации."
            return result
        if self.set_pro(True, key):
            result.update(
                ok=True,
                expiry=self.license_expiry or _local_expiry(key),
            )
        else:
            result["error"] = self.last_error or "Неверный или истёкший ключ."
        return result

    def _reset_gigachat_clients(self):
        with self._giga_lock:
            clients = list(self._giga_clients.values())
            self._giga_clients = {}
        for client in clients:
            try:
                closer = getattr(client, "close", None)
                if callable(closer):
                    closer()
            except Exception:
                pass

    def _gigachat_client(self, model):
        with self._giga_lock:
            client = self._giga_clients.get(model)
            if client is not None:
                return client
            if GigaChat is None:
                raise RuntimeError("модуль gigachat не установлен")
            if not self._gigachat_credentials:
                raise RuntimeError("ключ GigaChat не расшифрован")
            client = GigaChat(
                credentials=self._gigachat_credentials,
                verify_ssl_certs=False,
                model=model,
                timeout=90,
            )
            self._giga_clients[model] = client
            return client

    # ------------------------------------------------------------------
    # PRO-штурман: локальная квантованная модель katya-navigator:q4
    # GigaChat в PRO используется только для голоса и текстовых запросов.
    # ------------------------------------------------------------------
    @property
    def navigator_local(self):
        """True, если PRO-штурман работает через локальную katya-navigator:q4."""
        return bool(self.is_pro and self._local_navigator_ready())

    def _nav_log(self, message):
        try:
            print("[katya:navigator] %s" % message, flush=True)
        except Exception:
            pass

    def _local_navigator_ready(self, force=False):
        """Авто-выбор под железо: katya-navigator:q4 иначе лёгкий резервный режим."""
        now = time.monotonic()
        if not force and now - self._navigator_check_at < 10.0:
            return self.navigator_mode == "local"
        with self._navigator_lock:
            self._navigator_check_at = now
            ready = False
            if requests is not None:
                try:
                    resp = requests.get(OLLAMA_URL + "/api/tags", timeout=(1, 2))
                    if resp.ok:
                        names = {
                            str(m.get("name") or m.get("model") or "")
                            for m in (resp.json().get("models") or [])
                        }
                        base = NAVIGATOR_MODEL.split(":")[0]
                        ready = any(
                            n == NAVIGATOR_MODEL or n.split(":")[0] == base
                            for n in names
                        )
                except Exception:
                    ready = False
            if ready and self.navigator_mode != "local":
                self.navigator_mode = "local"
                self._nav_log(
                    "%s доступна → PRO-штурман работает через локальную модель"
                    % NAVIGATOR_MODEL
                )
            elif not ready and self.navigator_mode != "fallback":
                self.navigator_mode = "fallback"
                self._nav_log(
                    "%s недоступна → включён лёгкий резервный режим "
                    "(анализ экрана без облачного GigaChat)"
                    % NAVIGATOR_MODEL
                )
            return ready

    def grab_navigator_frame(self, check_motion=True):
        """Скриншот 768x432 JPEG quality=65 в памяти (mss + PIL + io.BytesIO).

        Возвращает None, если кадр почти не изменился (экономия VRAM/CPU).
        """
        import mss
        from PIL import Image, ImageChops, ImageStat

        with mss.mss() as sct:
            shot = sct.grab(sct.monitors[1])
            picture = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        try:
            picture = picture.resize(NAVIGATOR_IMAGE_SIZE, Image.LANCZOS)
            thumb = picture.convert("L").resize((64, 36), Image.BILINEAR)
            if check_motion and self._nav_last_thumb is not None:
                diff = ImageChops.difference(thumb, self._nav_last_thumb)
                score = sum(ImageStat.Stat(diff).mean) / 3.0
                if score < NAVIGATOR_MOTION_THRESHOLD:
                    return None
            self._nav_last_thumb = thumb.copy()
            buf = io.BytesIO()
            picture.save(
                buf, format="JPEG", quality=NAVIGATOR_IMAGE_QUALITY, optimize=True
            )
            return buf.getvalue()
        finally:
            try:
                picture.close()
            except Exception:
                pass

    def ask_navigator(self, image_bytes=None, prompt=None, check_motion=True):
        """Запрос к katya-navigator:q4 через /api/generate с замером в мс."""
        if not self._local_navigator_ready():
            return None
        if image_bytes is None:
            image_bytes = self.grab_navigator_frame(check_motion=check_motion)
        if not image_bytes:
            return ""
        if requests is None:
            self.last_error = "Модуль requests не установлен."
            return None

        payload = {
            "model": NAVIGATOR_MODEL,
            "prompt": prompt or NAVIGATOR_PROMPT,
            "system": NAVIGATOR_SYSTEM_PROMPT,
            "images": [base64.b64encode(image_bytes).decode("ascii")],
            "stream": False,
            "keep_alive": NAVIGATOR_KEEP_ALIVE,
            "options": {"num_predict": 40, "temperature": 0.2},
        }
        started = time.perf_counter()
        try:
            resp = requests.post(
                OLLAMA_URL + "/api/generate",
                json=payload,
                timeout=(3, 30),
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            self.navigator_last_ms = elapsed_ms
            if not resp.ok:
                self._log(
                    "navigator", NAVIGATOR_MODEL,
                    "HTTP %s (%d ms)" % (resp.status_code, elapsed_ms),
                )
                return None
            data = resp.json()
            raw = (data.get("response") or "").strip()
            text = self._clean_reply(raw).strip().strip('"«»').strip()
            eval_ns = float(data.get("eval_duration", 0) or 0)
            gen_ms = int(eval_ns / 1e6) if eval_ns > 0 else elapsed_ms
            if text:
                self._nav_log(
                    "%d ms (генерация %d ms) · %s"
                    % (elapsed_ms, gen_ms, text[:90])
                )
            else:
                self._nav_log("%d ms · пустой ответ" % elapsed_ms)
            return text or None
        except Exception as error:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            self.navigator_last_ms = elapsed_ms
            self._log("navigator", NAVIGATOR_MODEL, "%s (%d ms)" % (error, elapsed_ms))
            self._local_navigator_ready(force=True)
            return None

    def reset_navigator_motion(self):
        with self._navigator_lock:
            self._nav_last_thumb = None

    def _ask_gigachat(self, prompt, history=None):
        """Обычное голосовое общение и текстовые запросы (только текст, без скриншотов)."""
        if not self.is_pro:
            return None
        if GigaChat is None:
            self.last_error = "Модуль gigachat не установлен."
            return None
        if not self._gigachat_credentials:
            self._gigachat_credentials = _decrypt_gigachat_credentials()
        if not self._gigachat_credentials:
            self.last_error = "Ключ GigaChat не расшифрован."
            return None

        messages = [{"role": "system", "content": KATYA_STYLE}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": prompt})
        try:
            client = self._gigachat_client(GIGACHAT_MODEL)
            try:
                result = client.chat(
                    {
                        "messages": messages,
                        "temperature": 0.4,
                        "max_tokens": 400,
                    }
                )
            except Exception:
                # Некоторые версии API не принимают роль system.
                result = client.chat(
                    {
                        "messages": [
                            {
                                "role": "user",
                                "content": KATYA_STYLE + "\n\n" + prompt,
                            }
                        ],
                        "temperature": 0.4,
                        "max_tokens": 400,
                    }
                )
            content = ""
            try:
                content = result.choices[0].message.content or ""
            except Exception:
                content = ""
            text = self._clean_reply(content)
            if not text:
                self.last_error = "GigaChat вернул пустой ответ."
            return text or None
        except Exception as error:
            self._log("gigachat", GIGACHAT_MODEL, error)
            return None

    # ------------------------------------------------------------------
    # Free-режим: локальная Ollama и бесплатный облачный резерв
    # ------------------------------------------------------------------
    def _log(self, where, model, error):
        self.last_error = str(error)[:200]
        try:
            print("[katya:%s:%s] %s" % (where, model, self.last_error))
        except Exception:
            pass

    def _clean_reply(self, text):
        text = (text or "").strip()
        if not text:
            return ""
        while True:
            low = text.lower()
            start = low.find("<think")
            if start == -1:
                break
            end = low.find("</think", start)
            if end == -1:
                text = text[:start].strip()
                break
            close = low.find(">", end)
            if close == -1:
                text = text[:start].strip()
                break
            text = (text[:start] + text[close + 1:]).strip()
        return text.replace("</think>", "").strip()

    def _ask_ollama(self, prompt, image_path=None, history=None):
        has_image = bool(image_path and os.path.exists(image_path))
        if not self._models_resolved:
            self._resolve_models()

        if has_image:
            candidates = []
            for name in [self.vision_model] + list(VISION_MODEL_CANDIDATES):
                if name and name not in candidates:
                    candidates.append(name)
            # Добавим другие установленные vision-модели как запасной вариант.
            for name in self._installed_models():
                low = name.lower()
                if any(k in low for k in ("vl", "vision", "llava", "moondream", "minicpm-v")) and name not in candidates:
                    candidates.append(name)
        else:
            model = self.text_model or self.model_name
            candidates = [model]

        last_error = None
        for model in candidates:
            messages = [{"role": "system", "content": KATYA_STYLE}]
            if history and not has_image:
                messages.extend(history[-6:])
            messages.append({"role": "user", "content": prompt})
            if has_image:
                messages[-1]["images"] = [image_path]
            options = {
                "temperature": 0.2 if has_image else 0.4,
                "num_predict": 180 if has_image else 350,
                "repeat_penalty": 1.15,
            }

            # 1) Через python-пакет ollama (если есть).
            if ollama is not None:
                try:
                    try:
                        response = ollama.chat(
                            model=model,
                            messages=messages,
                            think=False,
                            options=options,
                            keep_alive="30m",
                        )
                    except TypeError:
                        response = ollama.chat(
                            model=model,
                            messages=messages,
                            options=options,
                            keep_alive="30m",
                        )
                    reply = response["message"]
                    raw = (reply.get("content") or "").strip()
                    text = self._clean_reply(raw)
                    if text:
                        return text
                    last_error = "empty response"
                except Exception as error:
                    last_error = error
                    self._log("ollama", model, error)

            # 2) Прямой HTTP fallback к локальному Ollama (без python-пакета).
            if requests is None:
                continue
            try:
                payload = {
                    "model": model,
                    "messages": messages,
                    "stream": False,
                    "options": options,
                    "keep_alive": "30m",
                }
                # Для vision через HTTP API ollama принимает images как base64.
                if has_image:
                    with open(image_path, "rb") as img_f:
                        b64 = base64.b64encode(img_f.read()).decode("ascii")
                    payload["messages"] = [
                        {"role": "system", "content": KATYA_STYLE},
                        {"role": "user", "content": prompt, "images": [b64]},
                    ]
                resp = requests.post(
                    "http://127.0.0.1:11434/api/chat",
                    json=payload,
                    timeout=(5, 120),
                )
                if resp.ok:
                    data = resp.json()
                    raw = ((data.get("message") or {}).get("content") or "").strip()
                    text = self._clean_reply(raw)
                    if text:
                        return text
                    last_error = "empty response"
                    self._log("ollama-http", model, "empty response")
                else:
                    last_error = "HTTP %s" % resp.status_code
                    self._log("ollama-http", model, "HTTP %s" % resp.status_code)
            except Exception as error:
                last_error = error
                self._log("ollama-http", model, error)

        if last_error is not None:
            self.last_error = str(last_error)[:200]
        return None

    def _ask_free_cloud(self, prompt, history=None):
        """Бесплатный облачный резерв, если локальная Ollama не ответила."""
        if requests is None:
            return None
        messages = [{"role": "system", "content": KATYA_STYLE}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": prompt})
        try:
            response = requests.post(
                FREE_CLOUD_URL,
                json={
                    "model": "openai",
                    "messages": messages,
                    "temperature": 0.5,
                },
                timeout=(5, 30),
            )
            if not response.ok:
                self._log("free-cloud", response.status_code, "bad status")
                return None
            data = response.json()
            content = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content")
            )
            text = self._clean_reply(content)
            return text or None
        except Exception as error:
            self._log("free-cloud", FREE_CLOUD_URL, error)
            return None

    def ask(self, prompt, image_path=None, use_history=False, user_text=None):
        # Pro + скриншот -> локальная katya-navigator:q4 (или лёгкий резерв).
        # Pro + текст/голос -> прямой GigaChat API (только текст).
        # Free              -> локальная Ollama и бесплатный облачный резерв.
        history = self._history_snapshot() if (use_history and not image_path) else None
        answer = None
        if self.is_pro:
            if image_path:
                answer = self.check_fight(image_path)
            else:
                answer = self._ask_gigachat(prompt, history=history)
                if not answer:
                    # Для обычного чата можно дать облачный резерв, но НЕ локальную Qwen.
                    answer = self._ask_free_cloud(prompt, history=history)
        else:
            answer = self._ask_ollama(prompt, image_path=image_path, history=history)
            if not answer and not image_path:
                answer = self._ask_free_cloud(prompt, history=history)

        if answer:
            if use_history and not image_path:
                self._remember("user", user_text or prompt)
                self._remember("assistant", answer)
            return answer

        # Никаких «мертвых» ошибок: дружелюбный fallback.
        reason = (self.last_error or "нет связи").strip()
        if len(reason) > 160:
            reason = reason[:160] + "..."
        if image_path:
            return "Не смогла разобрать картинку. Причина: %s" % reason
        return (
            "Сейчас нет связи с мозгами (локально и облако). "
            "Проверь, запущен ли Ollama, или интернет. Причина: %s" % reason
        )

    def check_fight(self, image_path=None):
        if self.is_pro:
            if self._local_navigator_ready():
                # PRO на мощном ПК: собственная квантованная модель, кадр в памяти.
                answer = self.ask_navigator()
            else:
                # Лёгкий резерв на слабом ноутбуке: без тяжёлого vision и без GigaChat.
                answer = "ПАУЗА"
        else:
            prompt = (
                "Ты живой эмоциональный напарник-комментатор в игре. "
                "Текущая игра: %s. "
                "Если на экране игра — дай короткую живую реакцию или совет "
                "(2–5 слов: \"Осторожно, сзади враг!\", "
                "\"Отличный прыжок, жми дальше!\", \"Собирай лут справа!\"). "
                "Если открыт рабочий стол или браузер — ответь строго: ПАУЗА. "
                "Если подсказка не нужна — ответь строго: ПАУЗА. "
                "Если по скриншоту нельзя понять, что это за игра, или игра "
                "не распознана - ответь строго: ПАУЗА. "
                "Без вводных слов и лишних пояснений."
            ) % self.current_game
            answer = self.ask(prompt, image_path=image_path)
        clean = (answer or "").strip()
        upper = clean.upper().replace("Ё", "Е")
        if upper.startswith("СПРОСИ_ИГРУ"):
            return "ПАУЗА"
        if upper.startswith("ПАУЗА"):
            return "ПАУЗА"
        if upper.startswith("ВСЁ_ОК") or upper.startswith("ВСЕ_ОК") or upper.startswith("ВСЕ ОК"):
            return "ПАУЗА"
        # На случай если модель всё же вернула длинный ответ — ужимаем.
        words = clean.split()
        limit = 10 if (self.is_pro and self.navigator_mode == "local") else 7
        if len(words) > limit:
            clean = " ".join(words[:limit - 1]).rstrip(" ,.;:") + "!"
        return clean

    def _history_snapshot(self):
        with self._history_lock:
            return list(self.history[-8:])

    def _remember(self, role, content):
        content = (content or "").strip()
        if not content:
            return
        with self._history_lock:
            self.history.append({"role": role, "content": content[:800]})
            if len(self.history) > 12:
                self.history = self.history[-12:]

    def chat_only(self, user_text):
        prompt = "Запрос пользователя: %s" % user_text
        answer = self.ask(prompt, use_history=True, user_text=user_text)
        return answer

    def decide_action(self, user_text, apps_list):
        prompt = (
            "Список программ: %s. "
            "Запрос: '%s'. "
            "Если пользователь просит открыть программу из списка, "
            "ответь только точным именем из списка. "
            "Иначе ответь: CHAT"
        ) % (apps_list, user_text)
        answer = self.ask(prompt).strip()
        return answer

    def warm_up(self):
        if self.is_pro:
            # Держим katya-navigator:q4 постоянно в VRAM (keep_alive="30m").
            nav_ok = False
            if self._local_navigator_ready() and requests is not None:
                try:
                    resp = requests.post(
                        OLLAMA_URL + "/api/generate",
                        json={
                            "model": NAVIGATOR_MODEL,
                            "prompt": "ok",
                            "stream": False,
                            "keep_alive": NAVIGATOR_KEEP_ALIVE,
                            "options": {"num_predict": 1, "temperature": 0.0},
                        },
                        timeout=(2, 60),
                    )
                    nav_ok = bool(resp.ok)
                    if nav_ok:
                        self._nav_log("модель загружена в VRAM (keep_alive=30m)")
                except Exception as error:
                    self._log("navigator:warm_up", NAVIGATOR_MODEL, error)
                    self._local_navigator_ready(force=True)
            # GigaChat: только для обычного голосового/текстового общения.
            chat_ok = False
            if GigaChat is not None and self._gigachat_credentials:
                try:
                    client = self._gigachat_client(GIGACHAT_MODEL)
                    get_token = getattr(client, "get_token", None)
                    if callable(get_token):
                        get_token()
                    chat_ok = True
                except Exception as error:
                    self._log("gigachat:warm_up", GIGACHAT_MODEL, error)
            return nav_ok or chat_ok

        if ollama is None:
            return False
        self._resolve_models()
        try:
            ollama.chat(
                model=self.text_model or self.model_name,
                messages=[{"role": "user", "content": "ok"}],
                think=False,
                options={"num_predict": 1, "temperature": 0.0},
                keep_alive="30m",
            )
            return True
        except Exception:
            return False
