# -*- coding: cp1251 -*-
import base64
import os
import sys
import threading
import time
import warnings

from dotenv import load_dotenv

warnings.filterwarnings("ignore")

try:
    import requests
except Exception:
    requests = None

try:
    from gigachat import GigaChat
except Exception:
    GigaChat = None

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


load_dotenv(os.path.join(_base_dir(), ".env"))


class AiBrain:
    def __init__(self, model_name):
        self.model_name = model_name
        self.current_game = "Неизвестная игра"
        self.is_pro = False
        self.license_key = ""
        env_server = (os.getenv("KATYA_SERVER_URL") or "").strip()
        self.server_url = env_server.rstrip("/") if env_server else ""
        self._server_url_resolved = bool(env_server)

        self.credentials = (
            os.getenv("GIGACHAT_CREDENTIALS")
            or os.getenv("GIGACHAT_AUTH_KEY")
            or os.getenv("GIGACHAT_API_KEY")
            or ""
        ).strip().strip('"').strip("'")
        self.model = (os.getenv("GIGACHAT_MODEL") or "GigaChat-2").strip()
        self.vision_model = (
            os.getenv("GIGACHAT_VISION_MODEL") or "GigaChat-2-Pro"
        ).strip()
        self.enabled = bool(self.credentials) and GigaChat is not None

        self._clients = {}
        self._clients_lock = threading.Lock()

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
            print("[gigachat:%s:%s] %s" % (where, model, self.last_error))
        except Exception:
            pass

    def _is_auth_error(self, error):
        text = str(error).lower()
        for marker in (
            "401",
            "403",
            "unauthorized",
            "forbidden",
            "credentials",
            "invalid_client",
            "authentication",
            "authorization",
            "can't decode",
            "invalid api key",
            '"code":4',
        ):
            if marker in text:
                return True
        return False

    def _get_client(self, model):
        with self._clients_lock:
            client = self._clients.get(model)
            if client is not None:
                return client
            client = GigaChat(
                credentials=self.credentials,
                verify_ssl_certs=False,
                model=model,
                timeout=60,
            )
            self._clients[model] = client
            return client

    def _text_models(self):
        models = []
        for name in (self.model, "GigaChat"):
            if name and name not in models:
                models.append(name)
        return models

    def _vision_models(self):
        models = []
        for name in (self.vision_model, "GigaChat-2-Pro", "GigaChat-Pro"):
            if name and name not in models:
                models.append(name)
        return models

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
                self._fetch_remote_server_url() or DEFAULT_SERVER_URL
            )
        return self.server_url

    def _ask_server(self, prompt, image_path=None):
        if not self.is_pro:
            return None
        if not self.license_key:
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
        }
        if image_path and os.path.exists(image_path):
            try:
                with open(image_path, "rb") as handle:
                    payload["image_base64"] = base64.b64encode(
                        handle.read()
                    ).decode("ascii")
            except Exception as e:
                self._log("сервер:картинка", "base64", e)
                payload["image_base64"] = None
        try:
            response = requests.post(
                server_url + "/ask",
                json=payload,
                timeout=(5, 90),
            )
        except Exception as e:
            self._log("сервер", server_url, e)
            return None
        if response.status_code == 403:
            self._log("сервер", server_url, "403: ключ отклонён")
            return None
        if not response.ok:
            self._log("сервер", server_url, "%s" % response.status_code)
            return None
        try:
            data = response.json()
        except Exception as e:
            self._log("сервер", server_url, e)
            return None
        text = self._clean_reply(data.get("answer"))
        return text or None

    def _ask_gigachat_text(self, prompt):
        if not self.is_pro or not self.license_key:
            return None
        if not self.enabled:
            return None
        for model in self._text_models():
            try:
                client = self._get_client(model)
                result = client.chat({
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.4,
                    "max_tokens": 400,
                })
                text = self._clean_reply(result.choices[0].message.content)
                if text:
                    return text
            except Exception as e:
                self._log("текст", model, e)
                if self._is_auth_error(e):
                    self.enabled = False
                    return None
        return None

    def _ask_gigachat_image(self, prompt, image_path):
        if not self.is_pro or not self.license_key:
            return None
        if not self.enabled:
            return None
        now = time.time()
        with self._image_lock:
            if (
                self._last_image_at
                and now - self._last_image_at < self.image_interval
            ):
                return self._last_image_answer
            self._last_image_at = now
        for model in self._vision_models():
            try:
                client = self._get_client(model)
                with open(image_path, "rb") as handle:
                    uploaded = client.upload_file(handle)
                result = client.chat({
                    "messages": [
                        {
                            "role": "user",
                            "content": prompt,
                            "attachments": [uploaded.id_],
                        }
                    ],
                    "temperature": 0.4,
                    "max_tokens": 400,
                })
                text = self._clean_reply(result.choices[0].message.content)
                if text:
                    with self._image_lock:
                        self._last_image_answer = text
                    return text
            except Exception as e:
                self._log("картинка", model, e)
                if self._is_auth_error(e):
                    self.enabled = False
                    return None
        return None

    def _ask_gigachat(self, prompt, image_path=None):
        if not self.is_pro or not self.license_key:
            return None
        answer = self._ask_server(prompt, image_path=image_path)
        if answer:
            return answer
        if not self.enabled:
            return None
        if image_path and os.path.exists(image_path):
            return self._ask_gigachat_image(prompt, image_path)
        return self._ask_gigachat_text(prompt)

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
        system = {
            "role": "system",
            "content": (
                "Ты Катя, голосовой помощник на компьютере. "
                "Отвечай по-русски кратко и по делу, без рассуждений и без тегов."
            ),
        }
        message = {"role": "user", "content": prompt}
        if image_path and os.path.exists(image_path):
            message["images"] = [image_path]
        messages = [system, message]
        # qwen3-vl сначала тратит токены на внутренние рассуждения,
        # поэтому лимит должен быть с запасом, иначе ответ остаётся пустым.
        options = {"temperature": 0.3, "num_predict": 900}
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
            # Рассуждения модели не выдаём пользователю как ответ.
            return text or None
        except Exception as e:
            self._log("ollama", self.model_name, e)
            return None

    def ask(self, prompt, image_path=None):
        answer = self._ask_gigachat(prompt, image_path=image_path)
        if answer:
            return answer
        answer = self._ask_ollama(prompt, image_path=image_path)
        if answer:
            return answer
        if self.is_pro and (self.license_key or self.enabled):
            return (
                "Не получилось получить ответ. Проверь интернет "
                "или соединение с сервером Katya."
            )
        return "Локальная модель не ответила. Проверь, запущен ли Ollama."

    def check_fight(self, image_path):
        prompt = (
            "Ты игровой штурман Кати. "
            "Текущая игра: %s. "
            "Посмотри на скриншот и помоги игроку. "
            "Если на экране бой, опасность, враги, таймер или нужно срочно действовать, "
            "ответь коротко и начни ответ со слова ПАУЗА. "
            "Если по скриншоту нельзя понять, что это за игра, или игра не распознана, "
            "ответь ровно: СПРОСИ_ИГРУ. "
            "Если это спокойная сцена и подсказка не нужна, ответь одной короткой фразой "
            "что сейчас можно делать. Отвечай по-русски."
        ) % self.current_game

        answer = self.ask(prompt, image_path=image_path)
        clean = (answer or "").strip()
        upper = clean.upper()
        if upper.startswith("СПРОСИ_ИГРУ"):
            return "СПРОСИ_ИГРУ"
        return clean

    def chat_only(self, user_text):
        prompt = (
            "Ты Катя, голосовой помощник на компьютере. "
            "Отвечай по-русски, коротко и по делу. "
            "Запрос пользователя: %s"
        ) % user_text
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
            try:
                self._ensure_server_url()
                return True
            except Exception:
                return False
        if self.is_pro and self.enabled:
            try:
                self._get_client(self.model)
                return True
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
