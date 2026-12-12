# -*- coding: cp1251 -*-
import base64
import datetime
import hashlib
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


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


REMOTE_SERVER_URL_SOURCES = (
    "https://raw.githubusercontent.com/KachuaDev/Katya/main/server_url.txt",
    "https://cdn.jsdelivr.net/gh/KachuaDev/Katya@main/server_url.txt",
)
DEFAULT_SERVER_URL = "http://127.0.0.1:8000"
FREE_CLOUD_URL = "https://text.pollinations.ai/openai"
KEY_SALT = "KATYA_SECRET_2026"
LICENSE_TERMS = (1, 3, 6, 12)


# Живой, харизматичный стиль ответов Кати
KATYA_STYLE = (
    "Ты Катя - живой, харизматичный голосовой помощник на ПК. "
    "Отвечай по-русски кратко: 1-2 предложения, дружелюбно, с лёгким юмором. "
    "Никаких длинных рассуждений, списков и разметки. "
    "Если слова распознаны с ошибками - догадайся по смыслу и ответь по делу."
)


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
        self.current_game = "Неизвестная игра"
        self.is_pro = False
        self.license_key = ""
        self.hwid = get_hwid()
        self.server_rejected = False

        env_server = (os.getenv("KATYA_SERVER_URL") or "").strip()
        self.server_url = env_server.rstrip("/") if env_server else ""
        self._server_url_resolved = bool(env_server)

        self._image_lock = threading.Lock()
        self._last_image_at = 0.0
        self._last_image_answer = None
        try:
            self.image_interval = float(
                os.getenv("GIGACHAT_IMAGE_INTERVAL") or 4.0
            )
        except Exception:
            self.image_interval = 4.0

        self.last_error = ""

    def set_pro(self, status, license_key=None):
        if license_key is not None:
            self.license_key = (license_key or "").strip().upper()
        self.is_pro = bool(status) and bool(self.license_key)
        if not self.is_pro:
            self.license_key = ""
        return self.is_pro

    def set_game(self, game_name):
        name = (game_name or "").strip()
        if name:
            self.current_game = name

    def _log(self, where, model, error):
        self.last_error = str(error)[:200]
        try:
            print("[katya:%s:%s] %s" % (where, model, self.last_error))
        except Exception:
            pass

    def _read_local_server_url(self):
        try:
            path = os.path.join(_base_dir(), "server_url.txt")
            with open(path, "r", encoding="utf-8") as handle:
                url = (handle.read() or "").strip()
            if (
                url.startswith("http")
                and "." in url
                and " " not in url
                and "\n" not in url
            ):
                return url.rstrip("/")
        except Exception:
            pass
        return ""

    def _fetch_remote_server_url(self):
        if requests is None:
            return ""
        for source in REMOTE_SERVER_URL_SOURCES:
            try:
                response = requests.get(source, timeout=3)
            except Exception:
                continue
            if not response.ok:
                continue
            url = (response.text or "").strip()
            if (
                url.startswith("http")
                and "." in url
                and " " not in url
                and "\n" not in url
            ):
                return url.rstrip("/")
        return ""

    def _ensure_server_url(self):
        if self.server_url:
            return self.server_url
        if not self._server_url_resolved:
            self._server_url_resolved = True
            self.server_url = (
                self._read_local_server_url()
                or self._fetch_remote_server_url()
                or DEFAULT_SERVER_URL
            )
        return self.server_url

    def verify_license(self, key):
        """Проверяет ключ на сервере и привязывает его к HWID этого ПК."""
        key = (key or "").strip().upper()
        local_expiry = _local_expiry(key)
        result = {
            "ok": False,
            "error": "",
            "rejected": False,
            "offline": False,
            "expiry": None,
            "hwid": self.hwid,
        }
        if not key:
            result["error"] = "Введите ключ активации."
            return result
        if requests is None:
            if local_expiry is not None:
                self.set_pro(True, key)
                result.update(ok=True, offline=True, expiry=local_expiry)
            else:
                result["error"] = "Неверный или истёкший ключ."
            return result

        server_url = self._ensure_server_url()
        try:
            response = requests.post(
                server_url + "/verify",
                json={"license_key": key, "hwid": self.hwid},
                timeout=(5, 25),
            )
        except Exception as error:
            self._log("verify", server_url, error)
            if local_expiry is not None:
                self.set_pro(True, key)
                result.update(
                    ok=True,
                    offline=True,
                    expiry=local_expiry,
                    error="Сервер недоступен, ключ проверен локально.",
                )
            else:
                result["error"] = (
                    "Сервер недоступен. Проверьте интернет и повторите."
                )
            return result

        if response.status_code == 403:
            detail = "Ключ уже активирован на другом ПК."
            try:
                detail = response.json().get("detail") or detail
            except Exception:
                pass
            self.set_pro(False, "")
            result.update(rejected=True, error=str(detail))
            return result
        if not response.ok:
            result["error"] = (
                "Сервер проверки вернул ошибку %s." % response.status_code
            )
            return result

        try:
            data = response.json()
        except Exception:
            data = {}
        expiry = _parse_expiry(data.get("expiry")) or local_expiry
        if expiry is None:
            self.set_pro(False, "")
            result["error"] = "Сервер не подтвердил срок действия ключа."
            return result
        self.set_pro(True, key)
        result.update(ok=True, expiry=expiry)
        return result

    def _ask_server(self, prompt, image_path=None):
        if not self.is_pro or not self.license_key:
            return None
        if requests is None:
            return None
        server_url = self._ensure_server_url()
        if not server_url:
            return None
        payload = {
            "license_key": self.license_key,
            "prompt": prompt,
            "image_base64": None,
            "hwid": self.hwid,
        }
        if image_path and os.path.exists(image_path):
            try:
                with open(image_path, "rb") as handle:
                    payload["image_base64"] = base64.b64encode(
                        handle.read()
                    ).decode("ascii")
            except Exception as error:
                self._log("сервер:картинка", "base64", error)
                payload["image_base64"] = None
        self.server_rejected = False
        try:
            response = requests.post(
                server_url + "/ask",
                json=payload,
                timeout=(5, 90),
            )
        except Exception as error:
            self._log("сервер", server_url, error)
            return None
        if response.status_code == 403:
            detail = "ключ отклонён"
            try:
                detail = response.json().get("detail") or detail
            except Exception:
                pass
            self.server_rejected = True
            self._log("сервер", server_url, "403: %s" % detail)
            return None
        if not response.ok:
            self._log("сервер", server_url, "%s" % response.status_code)
            return None
        try:
            data = response.json()
        except Exception as error:
            self._log("сервер", server_url, error)
            return None
        text = self._clean_reply(data.get("answer"))
        return text or None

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
        messages = [
            {"role": "system", "content": KATYA_STYLE},
            {"role": "user", "content": prompt},
        ]
        if image_path and os.path.exists(image_path):
            messages[1]["images"] = [image_path]
        options = {"temperature": 0.4, "num_predict": 900}
        try:
            try:
                response = ollama.chat(
                    model=self.model_name,
                    messages=messages,
                    think=False,
                    options=options,
                    keep_alive="30m",
                )
            except TypeError:
                response = ollama.chat(
                    model=self.model_name,
                    messages=messages,
                    options=options,
                    keep_alive="30m",
                )
            reply = response["message"]
            raw = (reply.get("content") or "").strip()
            text = self._clean_reply(raw)
            return text or None
        except Exception as error:
            self._log("ollama", self.model_name, error)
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
        # Жёсткое разделение режимов:
        #  - Pro   -> только облачный сервер Кати (без локальной Ollama);
        #  - Free  -> только локальная Ollama и бесплатный облачный резерв.
        if self.is_pro:
            answer = self._ask_server(prompt, image_path=image_path)
            if answer:
                return answer
            if self.server_rejected:
                return (
                    "Pro-ключ отклонён сервером: %s"
                    % (self.last_error or "ключ привязан к другому ПК")
                )
            return (
                "Не получилось получить ответ от Pro-сервера. "
                "Проверь интернет или связь с сервером Кати."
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
        if self.is_pro and self.license_key:
            if requests is None:
                return False
            try:
                response = requests.get(
                    self._ensure_server_url() + "/", timeout=(3, 8)
                )
                return bool(response.ok)
            except Exception:
                return False
        if ollama is None:
            return False
        try:
            ollama.chat(
                model=self.model_name,
                messages=[{"role": "user", "content": "ok"}],
                think=False,
                options={"num_predict": 1, "temperature": 0.0},
                keep_alive="30m",
            )
            return True
        except Exception:
            return False
