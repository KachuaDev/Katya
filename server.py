# -*- coding: cp1251 -*-
"""Мини-сервер Katya: проверяет лицензионный ключ и проксирует запросы в GigaChat.

Запуск:
    set GIGACHAT_CREDENTIALS=<ваш_authorization_key>
    uvicorn server:app --host 0.0.0.0 --port 8000

Покупателю не нужен .env: приложение шлёт лицензионный ключ на этот сервер,
а сервер сам обращается к GigaChat. Встроенный чат поддержки работает напрямую
через этот сервер: покупатель пишет в приложении, админ отвечает в веб-панели.

Админ-панель:
    http://127.0.0.1:8000/admin?key=KATYA_ADMIN_2026
"""
import base64
import datetime
import hashlib
import io
import json
import os
import threading
import time
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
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

ADMIN_PANEL_KEY = (
    os.getenv("ADMIN_PANEL_KEY") or ""
).strip()

ACTIVATED_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "activated_keys.json"
)

app = FastAPI(title="Katya License Proxy")

_clients = {}
_clients_lock = threading.Lock()

_support_lock = threading.Lock()
chats = {}

_activated_lock = threading.Lock()


class AskRequest(BaseModel):
    license_key: str
    prompt: str
    image_base64: Optional[str] = None
    hwid: str = ""


class VerifyRequest(BaseModel):
    license_key: str
    hwid: str = ""


class SupportSendRequest(BaseModel):
    client_id: str
    text: str = ""


class AdminReplyRequest(BaseModel):
    client_id: str
    text: str = ""
    key: str = ""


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


def _key_expiry_str(key):
    parts = (key or "").strip().upper().split("-")
    if len(parts) != 4 or len(parts[2]) != 8:
        return ""
    date_str = parts[2]
    return "%s-%s-%s" % (date_str[:4], date_str[4:6], date_str[6:8])


def _load_activated_unlocked():
    try:
        with open(ACTIVATED_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return {}


def _save_activated_unlocked(data):
    folder = os.path.dirname(ACTIVATED_FILE)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = ACTIVATED_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, ACTIVATED_FILE)


def _entry_hwid(entry):
    if isinstance(entry, dict):
        return str(entry.get("hwid") or "")
    return str(entry or "")


def bind_key_to_hwid(raw_key, raw_hwid):
    """Проверяет ключ и привязывает его к первому HWID.

    Если ключ уже привязан к другому компьютеру - 403.
    """
    key = (raw_key or "").strip().upper()
    hwid = (raw_hwid or "").strip()[:128]
    if not check_license(key):
        raise HTTPException(
            status_code=403,
            detail="Неверный или истёкший ключ.",
        )
    if not hwid:
        raise HTTPException(
            status_code=400,
            detail="Не передан HWID компьютера.",
        )
    with _activated_lock:
        data = _load_activated_unlocked()
        entry = data.get(key)
        stored = _entry_hwid(entry)
        if stored and stored != hwid:
            raise HTTPException(
                status_code=403,
                detail="Ключ уже активирован на другом ПК.",
            )
        if not entry:
            data[key] = {
                "hwid": hwid,
                "activated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "expiry": _key_expiry_str(key),
            }
            _save_activated_unlocked(data)
        return data.get(key)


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


_SUPPORT_MAX_HISTORY = 500


def _support_add(client_id, sender, text):
    cid = (client_id or "").strip()[:64]
    body = (text or "").strip()
    if not cid or not body:
        return
    entry = {
        "sender": sender,
        "text": body[:4000],
        "time": time.strftime("%H:%M"),
    }
    with _support_lock:
        history = chats.pop(cid, [])
        history.append(entry)
        chats[cid] = history[-_SUPPORT_MAX_HISTORY:]


def _support_history(client_id):
    with _support_lock:
        return list(chats.get((client_id or "").strip()[:64], []))


def _support_all():
    with _support_lock:
        return {
            cid: list(history)
            for cid, history in chats.items()
        }


def _check_admin_key(key):
    if not key or key != ADMIN_PANEL_KEY:
        raise HTTPException(
            status_code=403,
            detail="Неверный ключ администратора.",
        )


ADMIN_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Katya Admin - Поддержка</title>
<style>
:root{
  --bg:#0a0c12; --card:#11151f; --card2:#181e2b; --border:#252d3f;
  --text:#e9edf7; --muted:#8b94a9; --cyan:#22d3ee; --cyan2:#06b6d4;
  --violet:#8b5cf6; --violet2:#7c3aed; --green:#34d399; --red:#fb7185;
}
*{box-sizing:border-box}
html,body{height:100%}
body{
  margin:0; color:var(--text); background:
    radial-gradient(900px 500px at 12% -10%, rgba(139,92,246,.18), transparent 60%),
    radial-gradient(900px 500px at 95% 0%, rgba(34,211,238,.12), transparent 55%),
    var(--bg);
  font-family:"Segoe UI",Tahoma,Arial,sans-serif;
}
.topbar{
  height:74px; display:flex; align-items:center; justify-content:space-between;
  padding:0 18px; border-bottom:1px solid var(--border);
  background:rgba(10,12,18,.82); backdrop-filter:blur(10px);
}
.brand{display:flex; align-items:center; gap:12px}
.logo{
  width:42px; height:42px; border-radius:13px; display:flex; align-items:center;
  justify-content:center; font-weight:800; font-size:20px; color:#081018;
  background:linear-gradient(135deg,var(--violet),var(--cyan));
  box-shadow:0 10px 30px rgba(34,211,238,.22);
}
.title{font-weight:800; letter-spacing:.4px; font-size:16px}
.title span{color:var(--cyan)}
.sub{color:var(--muted); font-size:11px; margin-top:2px}
.status{display:flex; align-items:center; gap:8px; color:var(--muted); font-size:12px}
.dot{width:9px; height:9px; border-radius:50%; background:var(--green); box-shadow:0 0 14px rgba(52,211,153,.8)}
.dot.off{background:var(--red); box-shadow:0 0 14px rgba(251,113,133,.75)}
.layout{
  display:grid; grid-template-columns:310px minmax(0,1fr);
  gap:16px; padding:16px; height:calc(100vh - 74px);
}
.panel{
  background:linear-gradient(180deg,rgba(24,30,43,.72),rgba(17,21,31,.92));
  border:1px solid var(--border); border-radius:18px; overflow:hidden;
  box-shadow:0 20px 60px rgba(0,0,0,.28);
}
.sidebar{display:flex; flex-direction:column; min-height:0}
.sidebar-head{padding:15px 16px; border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between}
.sidebar-head b{font-size:13px; letter-spacing:.2px}
.count{font-size:11px; color:var(--cyan); background:rgba(34,211,238,.1); border:1px solid rgba(34,211,238,.25); padding:2px 8px; border-radius:999px}
.users{flex:1; overflow-y:auto; min-height:0}
.user{
  width:100%; display:flex; gap:10px; align-items:center; text-align:left;
  background:transparent; border:0; border-bottom:1px solid rgba(37,45,63,.65);
  padding:12px 14px; color:inherit; cursor:pointer; font:inherit;
}
.user:hover{background:rgba(24,30,43,.85)}
.user.active{background:linear-gradient(90deg,rgba(34,211,238,.14),transparent); box-shadow:inset 3px 0 0 var(--cyan)}
.avatar{
  width:38px; height:38px; flex:0 0 auto; border-radius:12px; display:flex;
  align-items:center; justify-content:center; font-weight:800; font-size:12px;
  color:#081018; background:linear-gradient(135deg,var(--violet),var(--cyan));
}
.user-main{min-width:0; flex:1}
.user-name{font-size:12px; font-weight:700; white-space:nowrap; overflow:hidden; text-overflow:ellipsis}
.user-preview{font-size:11px; color:var(--muted); margin-top:3px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis}
.user-time{font-size:10px; color:var(--muted); flex:0 0 auto}
.chat{display:flex; flex-direction:column; min-height:0}
.chat-head{padding:14px 18px; border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; gap:12px}
.chat-title{font-size:13px; font-weight:700}
.chat-id{font-size:11px; color:var(--muted); margin-top:3px}
.pill{font-size:10px; color:var(--cyan); border:1px solid rgba(34,211,238,.28); background:rgba(34,211,238,.08); padding:3px 9px; border-radius:999px}
.messages{
  flex:1; min-height:0; overflow-y:auto; padding:20px; display:flex;
  flex-direction:column; gap:10px;
  background:radial-gradient(700px 300px at 50% 0%, rgba(139,92,246,.08), transparent 65%);
}
.row{display:flex; justify-content:flex-start}
.row.mine{justify-content:flex-end}
.bubble{max-width:72%; padding:10px 14px; border-radius:15px; animation:pop .18s ease-out}
@keyframes pop{from{opacity:0; transform:translateY(4px)}to{opacity:1; transform:none}}
.bubble-user{background:var(--card2); border:1px solid var(--border); border-bottom-left-radius:5px}
.bubble-admin{background:linear-gradient(135deg,var(--violet),var(--violet2)); border-bottom-right-radius:5px; box-shadow:0 10px 24px rgba(124,58,237,.22)}
.meta{font-size:10px; opacity:.72; margin-bottom:4px}
.text{font-size:13px; line-height:1.5; white-space:pre-wrap; word-break:break-word}
.reply{display:flex; gap:10px; padding:12px; border-top:1px solid var(--border); background:rgba(10,12,18,.45)}
textarea{
  flex:1; height:50px; resize:none; border-radius:12px; padding:11px 13px;
  border:1px solid var(--border); background:var(--card2); color:var(--text);
  font:inherit; font-size:13px; outline:none; transition:border-color .15s, box-shadow .15s;
}
textarea:focus{border-color:var(--cyan); box-shadow:0 0 0 3px rgba(34,211,238,.12)}
.send{
  border:0; border-radius:12px; padding:0 22px; font:inherit; font-weight:800;
  background:linear-gradient(135deg,var(--cyan),var(--cyan2)); color:#081018;
  cursor:pointer; transition:transform .08s, filter .15s;
}
.send:hover{filter:brightness(1.08)}
.send:active{transform:translateY(1px)}
.send:disabled{opacity:.45; cursor:default}
.empty{padding:28px 18px; color:var(--muted); font-size:12px; text-align:center; line-height:1.6}
.empty-chat{margin:auto; text-align:center; color:var(--muted); font-size:13px; line-height:1.7}
.empty-chat b{display:block; color:var(--text); font-size:15px; margin-bottom:6px}
.hint{font-size:10px; color:var(--muted); padding:0 14px 10px; text-align:right}
@media (max-width:780px){
  .layout{grid-template-columns:1fr; height:auto; min-height:calc(100vh - 74px)}
  .sidebar{max-height:42vh}
  .chat{height:62vh}
  .bubble{max-width:86%}
}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <div class="logo">K</div>
    <div>
      <div class="title">KATYA <span>ADMIN</span></div>
      <div class="sub">Прямая поддержка покупателей</div>
    </div>
  </div>
  <div class="status"><span id="dot" class="dot"></span><span id="statusText">подключение...</span></div>
</header>

<main class="layout">
  <section class="panel sidebar">
    <div class="sidebar-head"><b>Диалоги</b><span id="count" class="count">0</span></div>
    <div id="users" class="users"><div class="empty">Загрузка...</div></div>
  </section>

  <section class="panel chat">
    <div class="chat-head">
      <div>
        <div id="chatTitle" class="chat-title">Выберите диалог</div>
        <div id="chatId" class="chat-id">здесь появится переписка покупателя</div>
      </div>
      <div class="pill">обновление 3 сек</div>
    </div>
    <div id="messages" class="messages">
      <div class="empty-chat"><b>Пока тихо</b>Как только покупатель напишет в приложении,<br>диалог появится слева.</div>
    </div>
    <div class="reply">
      <textarea id="reply" placeholder="Напишите ответ покупателю..." disabled></textarea>
      <button id="send" class="send" disabled>Отправить</button>
    </div>
    <div class="hint">Enter - отправить, Shift+Enter - новая строка</div>
  </section>
</main>

<script>
const KEY = "__ADMIN_KEY__";
let chats = {};
let currentId = null;
let firstLoad = true;

const usersEl = document.getElementById("users");
const countEl = document.getElementById("count");
const messagesEl = document.getElementById("messages");
const chatTitleEl = document.getElementById("chatTitle");
const chatIdEl = document.getElementById("chatId");
const replyEl = document.getElementById("reply");
const sendEl = document.getElementById("send");
const dotEl = document.getElementById("dot");
const statusTextEl = document.getElementById("statusText");

function esc(value){
  return String(value == null ? "" : value).replace(/[&<>"']/g, function(ch){
    return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch];
  });
}

function shortId(id){
  return String(id || "").slice(0, 12);
}

function lastMessage(id){
  const list = chats[id] || [];
  return list.length ? list[list.length - 1] : null;
}

function renderUsers(){
  const ids = Object.keys(chats).reverse();
  countEl.textContent = String(ids.length);
  if (!ids.length){
    usersEl.innerHTML = '<div class="empty">Пока никто не написал.<br>Здесь появятся диалоги покупателей.</div>';
    return;
  }
  usersEl.innerHTML = ids.map(function(id){
    const last = lastMessage(id) || {};
    const active = id === currentId ? " active" : "";
    return '<button class="user' + active + '" data-id="' + esc(id) + '">' +
      '<div class="avatar">' + esc(shortId(id).slice(0, 2).toUpperCase()) + '</div>' +
      '<div class="user-main">' +
        '<div class="user-name">Клиент #' + esc(shortId(id)) + '</div>' +
        '<div class="user-preview">' + esc(last.text || "Нет сообщений") + '</div>' +
      '</div>' +
      '<div class="user-time">' + esc(last.time || "") + '</div>' +
    '</button>';
  }).join("");
  Array.prototype.forEach.call(usersEl.querySelectorAll(".user"), function(button){
    button.addEventListener("click", function(){
      currentId = button.getAttribute("data-id");
      firstLoad = true;
      renderUsers();
      renderChat();
    });
  });
}

function renderChat(){
  if (!currentId || !chats[currentId]){
    chatTitleEl.textContent = "Выберите диалог";
    chatIdEl.textContent = "здесь появится переписка покупателя";
    messagesEl.innerHTML = '<div class="empty-chat"><b>Пока тихо</b>Как только покупатель напишет в приложении,<br>диалог появится слева.</div>';
    replyEl.disabled = true;
    sendEl.disabled = true;
    return;
  }
  const list = chats[currentId] || [];
  chatTitleEl.textContent = "Клиент #" + shortId(currentId);
  chatIdEl.textContent = "ID: " + currentId + " · сообщений: " + list.length;
  replyEl.disabled = false;
  sendEl.disabled = false;
  const nearBottom = messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 90;
  if (!list.length){
    messagesEl.innerHTML = '<div class="empty-chat"><b>Сообщений пока нет</b>Напишите первым.</div>';
    return;
  }
  messagesEl.innerHTML = list.map(function(message){
    const mine = message.sender === "admin";
    return '<div class="row' + (mine ? " mine" : "") + '">' +
      '<div class="bubble ' + (mine ? "bubble-admin" : "bubble-user") + '">' +
        '<div class="meta">' + (mine ? "Вы" : "Покупатель") + " · " + esc(message.time || "") + '</div>' +
        '<div class="text">' + esc(message.text || "") + '</div>' +
      '</div>' +
    '</div>';
  }).join("");
  if (firstLoad || nearBottom){
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }
  firstLoad = false;
}

async function refresh(){
  try{
    const response = await fetch("/admin/data?key=" + encodeURIComponent(KEY), {cache:"no-store"});
    if (!response.ok) throw new Error("bad status");
    const data = await response.json();
    chats = data.chats || {};
    const ids = Object.keys(chats);
    if (!currentId || !chats[currentId]){
      currentId = ids.length ? ids[ids.length - 1] : null;
      firstLoad = true;
    }
    renderUsers();
    renderChat();
    dotEl.className = "dot";
    statusTextEl.textContent = "онлайн";
  }catch(error){
    dotEl.className = "dot off";
    statusTextEl.textContent = "нет связи";
  }
}

async function sendReply(){
  const text = replyEl.value.trim();
  if (!text || !currentId) return;
  replyEl.value = "";
  sendEl.disabled = true;
  try{
    const response = await fetch("/support/admin_reply", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({client_id: currentId, text: text, key: KEY})
    });
    if (!response.ok) throw new Error("send failed");
    await refresh();
  }catch(error){
    replyEl.value = text;
    statusTextEl.textContent = "не отправлено";
  }finally{
    sendEl.disabled = false;
    replyEl.focus();
  }
}

sendEl.addEventListener("click", sendReply);
replyEl.addEventListener("keydown", function(event){
  if (event.key === "Enter" && !event.shiftKey){
    event.preventDefault();
    sendReply();
  }
});

refresh();
setInterval(refresh, 3000);
</script>
</body>
</html>"""


@app.get("/admin", response_class=HTMLResponse)
def admin_panel(key: str = ""):
    _check_admin_key(key)
    return HTMLResponse(
        content=ADMIN_HTML.replace("__ADMIN_KEY__", ADMIN_PANEL_KEY),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/admin/data")
def admin_data(key: str = ""):
    _check_admin_key(key)
    return {"chats": _support_all()}


@app.post("/support/send")
def support_send(request: SupportSendRequest):
    cid = (request.client_id or "").strip()[:64]
    text = (request.text or "").strip()
    if not cid or not text:
        raise HTTPException(status_code=400, detail="Пустой client_id или текст.")
    _support_add(cid, "user", text)
    return {"ok": True}


@app.get("/support/messages")
def support_messages(client_id: str = ""):
    cid = (client_id or "").strip()[:64]
    if not cid:
        raise HTTPException(status_code=400, detail="Не указан client_id.")
    return _support_history(cid)


@app.post("/support/admin_reply")
def support_admin_reply(request: AdminReplyRequest):
    _check_admin_key(request.key)
    cid = (request.client_id or "").strip()[:64]
    text = (request.text or "").strip()
    if not cid or not text:
        raise HTTPException(status_code=400, detail="Пустой client_id или текст.")
    _support_add(cid, "admin", text)
    return {"ok": True}


@app.get("/health")
def health():
    return {"status": "ok", "service": "katya-proxy"}


@app.get("/")
def root():
    return {"status": "ok", "service": "katya-proxy"}


@app.post("/verify")
def verify(request: VerifyRequest):
    bind_key_to_hwid(request.license_key, request.hwid)
    key = (request.license_key or "").strip().upper()
    term = key.split("-")[1]
    months = int(term[:-1]) if term[:-1].isdigit() else 0
    return {
        "ok": True,
        "expiry": _key_expiry_str(key),
        "months": months,
        "hwid": (request.hwid or "").strip()[:128],
    }


@app.post("/ask")
def ask(request: AskRequest):
    bind_key_to_hwid(request.license_key, request.hwid)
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
