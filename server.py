# -*- coding: cp1251 -*-
"""Мини-сервер Katya: проверяет лицензионный ключ и проксирует запросы в GigaChat.

Запуск:
    set GIGACHAT_CREDENTIALS=<ваш_authorization_key>
    uvicorn server:app --host 0.0.0.0 --port 8000

Покупателю не нужен .env: приложение шлёт лицензионный ключ на этот сервер,
а сервер сам обращается к GigaChat.
"""
import base64
import datetime
import hashlib
import io
import os
import threading
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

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

app = FastAPI(title="Katya License Proxy")

_clients = {}
_clients_lock = threading.Lock()


class AskRequest(BaseModel):
    license_key: str
    prompt: str
    image_base64: Optional[str] = None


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
