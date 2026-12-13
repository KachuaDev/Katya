# -*- coding: utf-8 -*-
import base64
import datetime
import hashlib
import hmac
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
GIGACHAT_VISION_MODEL = "GigaChat-2-Pro"
GIGACHAT_IMAGE_INTERVAL = 4.0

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

        self.hwid = get_hwid()

        self._image_lock = threading.Lock()
        self._last_image_at = 0.0
        self._last_image_answer = None
        self.image_interval = GIGACHAT_IMAGE_INTERVAL

        self.last_error = ""

    # ------------------------------------------------------------------
    # Модели Ollama (Free-режим)
    # ------------------------------------------------------------------
    def _installed_models(self):
        if ollama is None:
            return set()
        try:
            data = ollama.list()
        except Exception:
            return set()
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
        return names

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
        vision = self.vision_model
        if vision not in installed:
            for name in VISION_MODEL_CANDIDATES:
                if name in installed:
                    vision = name
                    break
        need_pull = False
        with self._models_lock:
            self.text_model = text
            self.vision_model = vision
            self._models_resolved = True
            if allow_pull and not text and not self._autopull_started:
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
            ollama.pull(FAST_TEXT_MODEL)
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

    def _ask_gigachat(self, prompt, image_path=None):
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

        has_image = bool(image_path and os.path.exists(image_path))
        model = GIGACHAT_VISION_MODEL if has_image else GIGACHAT_MODEL
        messages = [
            {"role": "system", "content": KATYA_STYLE},
            {"role": "user", "content": prompt},
        ]
        try:
            client = self._gigachat_client(model)
            if has_image:
                with open(image_path, "rb") as handle:
                    uploaded = client.upload_file(handle)
                messages[1]["attachments"] = [uploaded.id_]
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
                if has_image:
                    return None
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
            self._log("gigachat", model, error)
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

    def _ask_ollama(self, prompt, image_path=None):
        if ollama is None:
            return None
        has_image = bool(image_path and os.path.exists(image_path))
        if not self._models_resolved:
            self._resolve_models()
        model = self.vision_model if has_image else (self.text_model or self.model_name)
        messages = [
            {"role": "system", "content": KATYA_STYLE},
            {"role": "user", "content": prompt},
        ]
        if has_image:
            messages[1]["images"] = [image_path]
        options = {
            "temperature": 0.4,
            "num_predict": 180 if has_image else 350,
        }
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
            return text or None
        except Exception as error:
            self._log("ollama", model, error)
            return None

    def _ask_free_cloud(self, prompt):
        """Бесплатный облачный резерв, если локальная Ollama не ответила."""
        if requests is None:
            return None
        try:
            response = requests.post(
                FREE_CLOUD_URL,
                json={
                    "model": "openai",
                    "messages": [
                        {"role": "system", "content": KATYA_STYLE},
                        {"role": "user", "content": prompt},
                    ],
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

    def ask(self, prompt, image_path=None):
        # Pro   -> прямой GigaChat API (GigaChat-2 / GigaChat-2-Pro).
        # Free  -> локальная Ollama и бесплатный облачный резерв.
        if self.is_pro:
            answer = self._ask_gigachat(prompt, image_path=image_path)
            if answer:
                return answer
            reason = (self.last_error or "нет связи")[:90]
            # Не оставляем пользователя без ответа, если GigaChat недоступен.
            answer = self._ask_ollama(prompt, image_path=image_path)
            if answer:
                return answer
            if not image_path:
                answer = self._ask_free_cloud(prompt)
                if answer:
                    return answer
            return (
                "Не получилось получить ответ от GigaChat (%s). "
                "Проверь интернет и правильность Pro-ключа." % reason
            )

        answer = self._ask_ollama(prompt, image_path=image_path)
        if answer:
            return answer
        if not image_path:
            answer = self._ask_free_cloud(prompt)
            if answer:
                return answer
        return (
            "Локальная модель не ответила. Проверь, запущен ли Ollama."
        )

    def check_fight(self, image_path):
        prompt = (
            "Ты игровой штурман Кати. "
            "Текущая игра: %s. "
            "Посмотри на скриншот и помоги игроку. "
            "Если на экране бой, опасность, враги, таймер или нужно срочно "
            "действовать - ответь коротко и начни ответ со слова ПАУЗА. "
            "Если по скриншоту нельзя понять, что это за игра, или игра "
            "не распознана - ответь ровно: СПРОСИ_ИГРУ. "
            "Если это спокойная сцена и подсказка не нужна - ответь одной "
            "короткой фразой, что сейчас можно делать. "
            "Отвечай по-русски, живо и коротко (1-2 предложения)."
        ) % self.current_game

        answer = self.ask(prompt, image_path=image_path)
        clean = (answer or "").strip()
        upper = clean.upper()
        if upper.startswith("СПРОСИ_ИГРУ"):
            return "СПРОСИ_ИГРУ"
        return clean

    def chat_only(self, user_text):
        prompt = "Запрос пользователя: %s" % user_text
        return self.ask(prompt)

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
            if GigaChat is None or not self._gigachat_credentials:
                return False
            try:
                client = self._gigachat_client(GIGACHAT_MODEL)
                get_token = getattr(client, "get_token", None)
                if callable(get_token):
                    get_token()
                return True
            except Exception as error:
                self._log("gigachat:warm_up", GIGACHAT_MODEL, error)
                return False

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
