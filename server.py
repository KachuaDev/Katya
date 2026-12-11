# -*- coding: cp1251 -*-
"""Мини-сервер Katya: проверяет лицензионный ключ и проксирует запросы в GigaChat.

Запуск:
    set GIGACHAT_CREDENTIALS=<ваш_authorization_key>
    set SUPPORT_BOT_TOKEN=<токен_telegram_бота>
    set ADMIN_ID=<ваш_telegram_id>
    uvicorn server:app --host 0.0.0.0 --port 8000

Покупателю не нужен .env: приложение шлёт лицензионный ключ на этот сервер,
а сервер сам обращается к GigaChat. Встроенный чат поддержки пересылает
сообщения покупателей в Telegram админу и возвращает его ответы в приложение.
"""
import base64
import datetime
import hashlib
import io
import os
import re
import threading
import time
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

try:
    import requests as http_requests
except Exception:
    http_requests = None

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

try:
    from gigachat import GigaChat
except Exception:
    GigaChat = None


KEY_SALT = "KATYA_SECRET_2026"
LICENSE_TERMS = (1, 3, 6, 12)

GIGACHAT_CREDENTIALS = (
    os.getenv("GIGACHAT_CREDENTIALS")
    or os.getenv("GIGACHAT_AUTH_KEY")
    or os.getenv("GIGACHAT_API_KEY")
    or ""
).strip().strip('"').strip("'")
GIGACHAT_MODEL = (os.getenv("GIGACHAT_MODEL") or "GigaChat-2").strip()
GIGACHAT_VISION_MODEL = (
    os.getenv("GIGACHAT_VISION_MODEL") or "GigaChat-2-Pro"
).strip()

SUPPORT_BOT_TOKEN = (os.getenv("SUPPORT_BOT_TOKEN") or "").strip()
ADMIN_ID = (os.getenv("ADMIN_ID") or "").strip()

app = FastAPI(title="Katya License Proxy")

_clients = {}
_clients_lock = threading.Lock()

_support_lock = threading.Lock()
_support_chats = {}
_tg_offset = 0


class AskRequest(BaseModel):
    license_key: str
    prompt: str
    image_base64: Optional[str] = None


class SupportSendRequest(BaseModel):
    client_id: str
    name: str = ""
    text: str = ""


def key_hash(months, date_str):
    raw = "%dM-%s-%s" % (months, date_str, KEY_SALT)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4].upper()


def check_license(raw):
    """Возвращает True, если ключ корректен по формату, хэшу и сроку."""
    key = (raw or "").strip().upper()
    parts = key.split("-")
    if len(parts) != 4 or parts[0] != "KATYA":
        return False
    term = parts[1]
    if len(term) < 2 or not term.endswith("M") or not term[:-1].isdigit():
        return False
    months = int(term[:-1])
    if months not in LICENSE_TERMS:
        return False
    date_str = parts[2]
    if len(date_str) != 8 or not date_str.isdigit():
        return False
    try:
        expiry = datetime.date(
            int(date_str[:4]), int(date_str[4:6]), int(date_str[6:8])
        )
    except ValueError:
        return False
    if key_hash(months, date_str) != parts[3]:
        return False
    return expiry >= datetime.date.today()


def get_client(model):
    with _clients_lock:
        client = _clients.get(model)
        if client is not None:
            return client
        client = GigaChat(
            credentials=GIGACHAT_CREDENTIALS,
            verify_ssl_certs=False,
            model=model,
            timeout=90,
        )
        _clients[model] = client
        return client


def decode_image(data):
    text = (data or "").strip()
    if text.lower().startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    raw = base64.b64decode(text)
    buffer = io.BytesIO(raw)
    buffer.name = "image.png"
    return buffer


def ask_gigachat(prompt, image_base64):
    if GigaChat is None:
        raise HTTPException(
            status_code=503,
            detail="Модуль gigachat не установлен на сервере.",
        )
    if not GIGACHAT_CREDENTIALS:
        raise HTTPException(
            status_code=503,
            detail="GIGACHAT_CREDENTIALS не задан на сервере.",
        )

    if image_base64:
        client = get_client(GIGACHAT_VISION_MODEL)
        uploaded = client.upload_file(decode_image(image_base64))
        result = client.chat(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": prompt,
                        "attachments": [uploaded.id_],
                    }
                ],
                "temperature": 0.4,
                "max_tokens": 400,
            }
        )
    else:
        client = get_client(GIGACHAT_MODEL)
        result = client.chat(
            {
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.4,
                "max_tokens": 400,
            }
        )

    return (result.choices[0].message.content or "").strip()


_SUPPORT_TAG_RE = re.compile(r"\[ID:\s*([A-Za-z0-9_-]{1,64})\]", re.IGNORECASE)


def _support_add(client_id, sender, text):
    cid = (client_id or "").strip()
    body = (text or "").strip()
    if not cid or not body:
        return
    entry = {"sender": sender, "text": body, "ts": int(time.time())}
    with _support_lock:
        _support_chats.setdefault(cid, []).append(entry)


def _support_history(client_id):
    with _support_lock:
        return list(_support_chats.get((client_id or "").strip(), []))


def _tg_api(method, payload, timeout=15):
    if not SUPPORT_BOT_TOKEN:
        return None
    url = "https://api.telegram.org/bot%s/%s" % (SUPPORT_BOT_TOKEN, method)
    try:
        if http_requests is not None:
            response = http_requests.post(url, json=payload, timeout=timeout)
            if not response.ok:
                return None
            return response.json()
        import json as _json
        import urllib.request as _urllib
        data = _json.dumps(payload).encode("utf-8")
        request = _urllib.Request(
            url, data=data, headers={"Content-Type": "application/json"}
        )
        with _urllib.urlopen(request, timeout=timeout) as response:
            return _json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def _support_poll_loop():
    global _tg_offset
    while True:
        data = _tg_api(
            "getUpdates",
            {"offset": _tg_offset, "timeout": 25, "allowed_updates": ["message"]},
            timeout=35,
        )
        if not data or not data.get("ok"):
            time.sleep(3)
            continue
        for update in data.get("result") or []:
            try:
                _tg_offset = max(_tg_offset, int(update.get("update_id", 0)) + 1)
            except Exception:
                pass
            message = update.get("message") or {}
            reply = message.get("reply_to_message") or {}
            text = (message.get("text") or "").strip()
            if not text or not reply:
                continue
            chat_id = str((message.get("chat") or {}).get("id", ""))
            if ADMIN_ID and chat_id != str(ADMIN_ID):
                continue
            marker = (reply.get("text") or "")
            match = _SUPPORT_TAG_RE.search(marker)
            if not match:
                continue
            _support_add(match.group(1), "admin", text)


if SUPPORT_BOT_TOKEN and ADMIN_ID:
    threading.Thread(
        target=_support_poll_loop,
        daemon=True,
        name="support-telegram-poll",
    ).start()


@app.post("/support/send")
def support_send(request: SupportSendRequest):
    cid = (request.client_id or "").strip()
    text = (request.text or "").strip()
    if not cid or not text:
        raise HTTPException(status_code=400, detail="Пустой client_id или текст.")
    if not SUPPORT_BOT_TOKEN or not ADMIN_ID:
        raise HTTPException(status_code=503, detail="Поддержка не настроена на сервере.")
    name = (request.name or "").strip()[:100] or "Покупатель"
    _support_add(cid, "client", text)
    payload = {
        "chat_id": ADMIN_ID,
        "text": "[ID: %s] %s: %s" % (cid, name, text[:3500]),
    }
    data = _tg_api("sendMessage", payload)
    if not data or not data.get("ok"):
        raise HTTPException(
            status_code=502,
            detail="Не удалось отправить сообщение в Telegram.",
        )
    return {"ok": True}


@app.get("/support/messages")
def support_messages(client_id: str = ""):
    cid = (client_id or "").strip()
    if not cid:
        raise HTTPException(status_code=400, detail="Не указан client_id.")
    return {"messages": _support_history(cid)}


@app.get("/")
def root():
    return {"status": "ok", "service": "katya-proxy"}


@app.post("/ask")
def ask(request: AskRequest):
    if not check_license(request.license_key):
        raise HTTPException(status_code=403, detail="Неверный или истёкший ключ.")
    if not (request.prompt or "").strip():
        raise HTTPException(status_code=400, detail="Пустой запрос.")
    try:
        answer = ask_gigachat(request.prompt, request.image_base64)
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail="Ошибка GigaChat: %s" % str(error)[:300],
        )
    return {"answer": answer}
