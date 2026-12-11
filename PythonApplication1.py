# -*- coding: cp1251 -*-
import ctypes
import datetime
import email.utils
import gc
import hashlib
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
import tkinter
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

# --- Защита от повторного запуска: второй экземпляр не создаёт новое окно ---
_INSTANCE_MUTEX = None


def _bring_existing_to_front():
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = 0
        for _title in ("Катя 2.15", "Катя 2.14", "Катя 2.13", "Катя 2.12"):
            hwnd = user32.FindWindowW(None, _title)
            if hwnd:
                break
        if hwnd:
            user32.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    except Exception:
        pass


def _acquire_single_instance():
    global _INSTANCE_MUTEX
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _INSTANCE_MUTEX = kernel32.CreateMutexW(None, False, "Local\\KatyaAI_SingleInstance_v2")
        if not _INSTANCE_MUTEX:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            _bring_existing_to_front()
            return False
        return True
    except Exception:
        return True


if not _acquire_single_instance():
    sys.exit(0)
# --- конец защиты от повторного запуска ---

from PIL import Image, ImageTk, ImageEnhance

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = BASE_DIR

os.chdir(BASE_DIR)

from optimizer import Optimizer
from eye import ScreenEye
from brain import AiBrain
from voice import VoiceEar, VoiceMouth
from apps import AppLauncher
from music import MusicPlayer, MUSIC_EMPTY

WIDTH = 520
HEIGHT = 700
FONT = "Segoe UI"

BG = "#0a0c12"
CARD = "#11151f"
CARD_2 = "#181e2b"
BORDER = "#252d3f"
TEXT = "#e9edf7"
MUTED = "#8b94a9"
ACCENT = "#8b5cf6"
ACCENT_HOVER = "#7c3aed"
CYAN = "#22d3ee"
CYAN_HOVER = "#06b6d4"
PINK = "#f472b6"
PINK_HOVER = "#ec4899"
GREEN = "#34d399"
YELLOW = "#fbbf24"
DARK_TEXT = "#081018"

LICENSE_FILE = os.path.join(BASE_DIR, "license.key")
KEY_SALT = "KATYA_SECRET_2026"
LICENSE_TERMS = (1, 3, 6, 12)
PRO_UNTIL = None


def key_hash(months, date_str):
    raw = "%dM-%s-%s" % (months, date_str, KEY_SALT)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4].upper()


def parse_key(raw):
    key = (raw or "").strip().upper()
    parts = key.split("-")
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
    if key_hash(months, date_str) != parts[3]:
        return None
    return months, expiry


def internet_date():
    for url in ("https://ya.ru", "https://sber.ru"):
        try:
            request = urllib.request.Request(
                url,
                method="HEAD",
                headers={"User-Agent": "Katya/2.12"},
            )
            with urllib.request.urlopen(request, timeout=3) as response:
                header = response.headers.get("Date")
            if not header:
                continue
            parsed = email.utils.parsedate_to_datetime(header)
            if parsed is not None:
                return parsed.date()
        except Exception:
            continue
    return datetime.date.today()


def key_expiry(raw):
    parsed = parse_key(raw)
    if parsed is None:
        return None
    _months, expiry = parsed
    if expiry < internet_date():
        return None
    return expiry


def license_expiry():
    if not os.path.exists(LICENSE_FILE):
        return None
    try:
        with open(LICENSE_FILE, "r", encoding="utf-8") as handle:
            key = handle.read().strip()
    except Exception:
        return None
    return key_expiry(key)


def save_license(key):
    try:
        with open(LICENSE_FILE, "w", encoding="utf-8") as handle:
            handle.write(key.strip().upper() + "\n")
        return True
    except Exception:
        return False


def read_license_key():
    if not os.path.exists(LICENSE_FILE):
        return ""
    try:
        with open(LICENSE_FILE, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except Exception:
        return ""


opt = Optimizer()
opt.check_ram()

size = opt.get_texture_size()
eye = ScreenEye(size)
brain = AiBrain(opt.model_name)


def refresh_pro_status():
    global PRO_UNTIL
    key = read_license_key()
    expiry = key_expiry(key) if key else None
    if expiry is not None:
        PRO_UNTIL = expiry
        brain.set_pro(True, key)
    else:
        PRO_UNTIL = None
        brain.set_pro(False, "")
    return PRO_UNTIL


refresh_pro_status()
ear = VoiceEar()
mouth = VoiceMouth()
launcher = AppLauncher(scan_now=False)
music = MusicPlayer(BASE_DIR, scan_now=False)

ui_queue = queue.Queue()
speech_queue = queue.Queue()

topmost_enabled = True
auto_listen_enabled = True
navigator_enabled = False
window_hidden_for_shot = False
user_minimized = False
_listen_lock = threading.Lock()
_last_navigator_tip = ""
_last_navigator_at = 0.0


_speaking = threading.Event()


def _speech_worker():
    while True:
        item = speech_queue.get()
        if item is None:
            return
        text = item
        done = None
        if isinstance(item, tuple):
            text, done = item
        try:
            _speaking.set()
            mouth.say(text)
        except Exception:
            pass
        finally:
            # Если в очереди ещё есть речь, флаг останется логически активным
            # на следующей итерации; здесь сбрасываем после текущей фразы.
            if speech_queue.empty():
                _speaking.clear()
            if done is not None:
                try:
                    done.set()
                except Exception:
                    pass
            if speech_queue.empty():
                _speaking.clear()


threading.Thread(target=_speech_worker, daemon=True).start()


def _background_init():
    try:
        launcher.scan()
    except Exception:
        pass
    try:
        music.scan()
    except Exception:
        pass
    ui_queue.put(("music_ui",))


threading.Thread(target=_background_init, daemon=True).start()


def _warm_up():
    try:
        # На слабых ПК не греем локальную Ollama, чтобы не грузить CPU/RAM.
        if opt.ram_gb < 8:
            return
        if ollama is None:
            return
        # Если Ollama не запущена, не тратим ресурсы на прогрев.
        try:
            import urllib.request as _url
            req = _url.Request("http://127.0.0.1:11434/api/tags", method="GET")
            with _url.urlopen(req, timeout=1.5):
                pass
        except Exception:
            return
        brain.warm_up()
    except Exception:
        pass


threading.Thread(target=_warm_up, daemon=True).start()

window = tkinter.Tk()
window.title("Катя 2.15")
window.geometry("%dx%d" % (WIDTH, HEIGHT))
window.configure(bg=BG)
window.attributes("-topmost", True)
window.resizable(False, False)


def make_button(parent, text, command, bg, fg, hover, **kwargs):
    button = tkinter.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        font=kwargs.get("font", (FONT, 10, "bold")),
        relief="flat",
        bd=0,
        cursor="hand2",
        padx=kwargs.get("padx", 12),
        pady=kwargs.get("pady", 9),
    )

    def on_enter(_event):
        button.config(bg=hover)

    def on_leave(_event):
        button.config(bg=bg)

    button.bind("<Enter>", on_enter)
    button.bind("<Leave>", on_leave)
    return button


def load_background():
    bg_path = os.path.join(RESOURCE_DIR, "textures", "dg.jpg")
    if not os.path.exists(bg_path):
        bg_path = os.path.join(BASE_DIR, "textures", "dg.jpg")
    if os.path.exists(bg_path):
        try:
            img = Image.open(bg_path).resize((WIDTH, HEIGHT), Image.LANCZOS)
            img = ImageEnhance.Brightness(img).enhance(0.25)
            photo = ImageTk.PhotoImage(img)
            bg_label = tkinter.Label(window, image=photo)
            bg_label.image = photo
            bg_label.place(x=0, y=0, relwidth=1, relheight=1)
            return True
        except Exception:
            pass
    window.configure(bg=BG)
    return False


load_background()


header = tkinter.Frame(window, bg=BG)
header.pack(fill="x", padx=18, pady=(14, 8))

avatar = tkinter.Canvas(header, width=58, height=58, bg=BG, highlightthickness=0)
avatar.pack(side="left", padx=(0, 12))
avatar.create_oval(3, 3, 55, 55, fill="#2a1f44", outline=ACCENT, width=2)
avatar.create_text(29, 30, text="K", fill=TEXT, font=(FONT, 20, "bold"))

title_wrap = tkinter.Frame(header, bg=BG)
title_wrap.pack(side="left", fill="x", expand=True)
tkinter.Label(
    title_wrap,
    text="Катя 2.12",
    bg=BG,
    fg=TEXT,
    font=(FONT, 20, "bold"),
).pack(anchor="w")
tkinter.Label(
    title_wrap,
    text="голосовой помощник на твоем ПК",
    bg=BG,
    fg=MUTED,
    font=(FONT, 9),
).pack(anchor="w")

status_wrap = tkinter.Frame(header, bg=BG)
status_wrap.pack(side="right")
status_dot = tkinter.Canvas(status_wrap, width=10, height=10, bg=BG, highlightthickness=0)
status_dot.pack(side="left", padx=(0, 6), pady=(4, 0))
status_dot_id = status_dot.create_oval(1, 1, 9, 9, fill=GREEN, outline="")
status_label = tkinter.Label(
    status_wrap,
    text="на связи",
    bg=BG,
    fg=GREEN,
    font=(FONT, 9, "bold"),
)
status_label.pack(side="left")

pro_button = make_button(
    header,
    "Подписка Pro",
    lambda: open_pro_window(),
    "#2b1055",
    "#e9d5ff",
    "#3b1a70",
    font=(FONT, 9, "bold"),
    padx=12,
    pady=8,
)
pro_button.pack(side="right", padx=(0, 12))

support_button = make_button(
    header,
    "Поддержка",
    lambda: open_support_window(),
    CARD_2,
    CYAN,
    "#223049",
    font=(FONT, 9, "bold"),
    padx=9,
    pady=8,
)
support_button.pack(side="right", padx=(0, 8))


def update_topmost_button():
    if topmost_enabled:
        topmost_button.config(
            text="Поверх окон: ВКЛ",
            fg=DARK_TEXT,
            bg=CYAN,
            activebackground=CYAN_HOVER,
        )
    else:
        topmost_button.config(
            text="Поверх окон: ВЫКЛ",
            fg="#ffd6a6",
            bg="#3a2412",
            activebackground="#4a2f18",
        )


def toggle_topmost():
    global topmost_enabled
    topmost_enabled = not topmost_enabled
    try:
        window.attributes("-topmost", bool(topmost_enabled))
    except Exception:
        pass
    update_topmost_button()
    state = "включено" if topmost_enabled else "выключено"
    add_message("Система", "Окно поверх других: %s." % state)


def update_pro_button():
    if brain.is_pro and PRO_UNTIL is not None:
        label = "PRO до %s" % PRO_UNTIL.strftime("%d.%m.%Y")
        pro_button.config(
            text=label,
            bg=GREEN,
            fg=DARK_TEXT,
            activebackground="#10b981",
        )
        pro_button.bind("<Enter>", lambda _e: pro_button.config(bg="#10b981"))
        pro_button.bind("<Leave>", lambda _e: pro_button.config(bg=GREEN))
    else:
        pro_button.config(
            text="Подписка Pro",
            bg="#2b1055",
            fg="#e9d5ff",
            activebackground="#3b1a70",
        )
        pro_button.bind("<Enter>", lambda _e: pro_button.config(bg="#3b1a70"))
        pro_button.bind("<Leave>", lambda _e: pro_button.config(bg="#2b1055"))


def open_pro_window():
    win = tkinter.Toplevel(window)
    win.title("Подписка Pro")
    win.configure(bg=BG)
    win.geometry("420x540")
    win.resizable(False, False)
    win.transient(window)
    win.grab_set()

    card = tkinter.Frame(
        win,
        bg=CARD,
        highlightbackground=BORDER,
        highlightthickness=1,
        bd=0,
    )
    card.pack(fill="both", expand=True, padx=16, pady=16)

    tkinter.Label(
        card,
        text="КАТЯ PRO",
        bg=CARD,
        fg="#c4b5fd",
        font=(FONT, 18, "bold"),
    ).pack(anchor="w", padx=18, pady=(18, 4))
    tkinter.Label(
        card,
        text="Облачный GigaChat и максимум скорости",
        bg=CARD,
        fg=MUTED,
        font=(FONT, 9),
    ).pack(anchor="w", padx=18, pady=(0, 12))

    benefits = (
        "• Облачный GigaChat: ответы за секунды\n"
        "• Анализ скриншотов игр через GigaChat-2-Pro\n"
        "• Без задержек локальной модели\n"
        "• Поддержка развития проекта"
    )
    tkinter.Label(
        card,
        text=benefits,
        bg=CARD,
        fg=TEXT,
        font=(FONT, 10),
        justify="left",
    ).pack(anchor="w", padx=18, pady=(0, 16))

    def buy_key():
        # Ссылка на товар Lava.top
        webbrowser.open("https://app.lava.top/products/77eec7bf-fdad-4f93-ad69-c1db091fb214/c6dcc5d0-1762-40e0-bc31-5af88f7ea41f")

    buy_button = make_button(
        card,
        "Купить ключ на Lava.top",
        buy_key,
        PINK,
        DARK_TEXT,
        PINK_HOVER,
        padx=14,
        pady=10,
    )
    buy_button.pack(fill="x", padx=18, pady=(0, 16))

    tkinter.Label(
        card,
        text="Ключ активации",
        bg=CARD,
        fg=MUTED,
        font=(FONT, 9),
    ).pack(anchor="w", padx=18)

    key_entry = tkinter.Entry(
        card,
        bg=CARD_2,
        fg=TEXT,
        insertbackground=TEXT,
        font=(FONT, 11),
        relief="flat",
        bd=0,
    )
    key_entry.pack(fill="x", padx=18, ipady=8, pady=(4, 6))

    hint = tkinter.Label(card, text="", bg=CARD, fg=YELLOW, font=(FONT, 9))
    hint.pack(anchor="w", padx=18)

    def activate():
        key = key_entry.get().strip().upper()
        hint.config(text="Проверяю ключ...", fg=YELLOW)
        win.update_idletasks()
        expiry = key_expiry(key)
        if expiry is None:
            hint.config(
                text="Ключ не подошёл или срок подписки истёк.",
                fg="#fda4af",
            )
            return
        if not save_license(key):
            hint.config(text="Не удалось сохранить license.key.", fg="#fda4af")
            return
        global PRO_UNTIL
        PRO_UNTIL = expiry
        brain.set_pro(True, key)
        threading.Thread(target=brain.warm_up, daemon=True).start()
        update_pro_button()
        hint.config(
            text="Готово! Pro до %s." % expiry.strftime("%d.%m.%Y"),
            fg=GREEN,
        )
        win.after(1200, win.destroy)

    activate_button = make_button(
        card,
        "Активировать",
        activate,
        ACCENT,
        "white",
        ACCENT_HOVER,
        padx=14,
        pady=10,
    )
    activate_button.pack(fill="x", padx=18, pady=(8, 10))
    key_entry.bind("<Return>", lambda _e: activate())
    key_entry.focus_set()


SUPPORT_ID_FILE = os.path.join(BASE_DIR, "support_id.txt")
SUPPORT_TELEGRAM_HINT = (
    "Нет связи с сервером. Напишите напрямую в Telegram: https://t.me"
)
_support_window = None


def get_support_client_id():
    try:
        if os.path.exists(SUPPORT_ID_FILE):
            with open(SUPPORT_ID_FILE, "r", encoding="utf-8") as handle:
                cid = (handle.read() or "").strip()
            if cid and len(cid) <= 64:
                return cid
    except Exception:
        pass
    cid = uuid.uuid4().hex[:8]
    try:
        with open(SUPPORT_ID_FILE, "w", encoding="utf-8") as handle:
            handle.write(cid)
    except Exception:
        pass
    return cid


def _support_http(method, path, payload=None, timeout=8):
    base = ""
    try:
        base = brain._ensure_server_url() or ""
    except Exception:
        base = ""
    base = (base or "").strip().rstrip("/")
    if not base:
        raise RuntimeError("support server url is not available")
    headers = {"User-Agent": "Katya/2.12"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        base + path, data=data, headers=headers, method=method
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip() else []


def _support_messages_from(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("messages") or []
    return []


def open_support_window():
    global _support_window

    try:
        if _support_window is not None and _support_window.winfo_exists():
            _support_window.deiconify()
            _support_window.lift()
            return
    except Exception:
        pass

    cid = get_support_client_id()

    win = tkinter.Toplevel(window)
    _support_window = win
    win.title("Поддержка")
    win.configure(bg=BG)
    win.geometry("400x480")
    win.resizable(False, False)
    win.transient(window)
    try:
        win.grab_set()
    except Exception:
        pass

    header_card = tkinter.Frame(
        win,
        bg=CARD,
        highlightbackground=BORDER,
        highlightthickness=1,
        bd=0,
    )
    header_card.pack(fill="x", padx=12, pady=(12, 8))
    tkinter.Label(
        header_card,
        text="Поддержка",
        bg=CARD,
        fg=CYAN,
        font=(FONT, 13, "bold"),
    ).pack(anchor="w", padx=12, pady=(10, 0))
    tkinter.Label(
        header_card,
        text="Разработчик Кати отвечает здесь",
        bg=CARD,
        fg=MUTED,
        font=(FONT, 9),
    ).pack(anchor="w", padx=12, pady=(0, 10))

    chat_wrap = tkinter.Frame(
        win,
        bg=CARD,
        highlightbackground=BORDER,
        highlightthickness=1,
        bd=0,
    )
    chat_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 8))

    scroll = tkinter.Scrollbar(chat_wrap, bg=CARD, troughcolor=CARD, bd=0)
    scroll.pack(side="right", fill="y")

    chat = tkinter.Text(
        chat_wrap,
        bg=CARD,
        fg=TEXT,
        insertbackground=TEXT,
        font=(FONT, 10),
        relief="flat",
        bd=0,
        wrap="word",
        padx=10,
        pady=8,
        yscrollcommand=scroll.set,
        state="disabled",
        cursor="arrow",
    )
    chat.pack(side="left", fill="both", expand=True)
    scroll.config(command=chat.yview)

    chat.tag_config("me_name", foreground=CYAN, font=(FONT, 9, "bold"))
    chat.tag_config("me_text", foreground=TEXT, font=(FONT, 10), spacing3=8)
    chat.tag_config("dev_name", foreground=PINK, font=(FONT, 9, "bold"))
    chat.tag_config("dev_text", foreground=TEXT, font=(FONT, 10), spacing3=8)
    chat.tag_config("hint", foreground=YELLOW, font=(FONT, 9, "italic"))

    input_wrap = tkinter.Frame(win, bg=BG)
    input_wrap.pack(fill="x", padx=12, pady=(0, 12))

    entry = tkinter.Entry(
        input_wrap,
        bg=CARD_2,
        fg=TEXT,
        insertbackground=TEXT,
        font=(FONT, 10),
        relief="flat",
        bd=0,
    )
    entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 8))

    rendered = [0]
    offline = [False]
    stopped = threading.Event()
    events = queue.Queue()

    def append_hint(text):
        try:
            chat.config(state="normal")
            chat.insert(tkinter.END, text + "\n\n", "hint")
            chat.config(state="disabled")
            chat.see(tkinter.END)
        except Exception:
            pass

    def append_message(message):
        sender = message.get("sender")
        text = (message.get("text") or "").strip()
        if not text:
            return
        stamp = (message.get("time") or "").strip()
        if not stamp:
            try:
                stamp = time.strftime(
                    "%H:%M", time.localtime(int(message.get("ts") or time.time()))
                )
            except Exception:
                stamp = time.strftime("%H:%M")
        chat.config(state="normal")
        if sender == "admin":
            chat.insert(
                tkinter.END, "Разработчик Кати  %s\n" % stamp, "dev_name"
            )
            chat.insert(tkinter.END, text + "\n\n", "dev_text")
        elif sender in ("user", "client"):
            chat.insert(tkinter.END, "Вы  %s\n" % stamp, "me_name")
            chat.insert(tkinter.END, text + "\n\n", "me_text")
        else:
            chat.insert(tkinter.END, text + "\n\n", "hint")
        chat.config(state="disabled")
        chat.see(tkinter.END)

    def set_offline():
        if offline[0]:
            return
        offline[0] = True
        append_hint(SUPPORT_TELEGRAM_HINT)

    def set_online():
        if not offline[0]:
            return
        offline[0] = False
        append_hint("Связь с сервером восстановлена.")

    def apply_messages(messages):
        if len(messages) < rendered[0]:
            rendered[0] = 0
            try:
                chat.config(state="normal")
                chat.delete("1.0", tkinter.END)
                chat.config(state="disabled")
            except Exception:
                pass
        if len(messages) > rendered[0]:
            for message in messages[rendered[0]:]:
                append_message(message)
            rendered[0] = len(messages)

    def handle_ok(messages):
        set_online()
        apply_messages(messages)

    def fetch_path():
        return "/support/messages?" + urllib.parse.urlencode({"client_id": cid})

    def poll_loop():
        while not stopped.is_set():
            try:
                data = _support_http("GET", fetch_path(), timeout=6)
                messages = _support_messages_from(data)
                events.put(("messages", messages))
            except Exception:
                events.put(("offline", None))
            stopped.wait(3)

    def send_message():
        text = entry.get().strip()
        if not text:
            return
        entry.delete(0, tkinter.END)

        def worker():
            try:
                _support_http(
                    "POST",
                    "/support/send",
                    {"client_id": cid, "text": text},
                    timeout=10,
                )
                data = _support_http("GET", fetch_path(), timeout=6)
                messages = _support_messages_from(data)
                events.put(("messages", messages))
            except Exception:
                events.put(("offline", None))

        threading.Thread(target=worker, daemon=True).start()

    def pump_events():
        if stopped.is_set():
            return
        try:
            while True:
                kind, payload = events.get_nowait()
                if kind == "messages":
                    handle_ok(payload)
                elif kind == "offline":
                    set_offline()
        except queue.Empty:
            pass
        try:
            win.after(250, pump_events)
        except Exception:
            pass

    send_button = make_button(
        input_wrap,
        "Отправить",
        send_message,
        CYAN,
        DARK_TEXT,
        CYAN_HOVER,
        font=(FONT, 9, "bold"),
        padx=12,
        pady=8,
    )
    send_button.pack(side="right")

    def close_window():
        stopped.set()
        try:
            win.grab_release()
        except Exception:
            pass
        try:
            win.destroy()
        except Exception:
            pass
        global _support_window
        _support_window = None

    win.protocol("WM_DELETE_WINDOW", close_window)
    entry.bind("<Return>", lambda _e: send_message())
    entry.focus_set()

    append_hint(
        "Здравствуйте! Напишите вопрос - разработчик Кати ответит здесь."
    )
    pump_events()
    threading.Thread(target=poll_loop, daemon=True).start()


def set_status(text, color):
    status_label.config(text=text, fg=color)
    status_dot.itemconfig(status_dot_id, fill=color)


chat_card = tkinter.Frame(
    window,
    bg=CARD,
    highlightbackground=BORDER,
    highlightthickness=1,
    bd=0,
)
chat_card.pack(fill="both", expand=True, padx=18, pady=(0, 10))

chat_title = tkinter.Frame(chat_card, bg=CARD)
chat_title.pack(fill="x", padx=14, pady=(10, 6))
tkinter.Label(
    chat_title,
    text="Диалог",
    bg=CARD,
    fg=TEXT,
    font=(FONT, 10, "bold"),
).pack(side="left")
tkinter.Label(
    chat_title,
    text="видит экран и запускает программы",
    bg=CARD,
    fg=MUTED,
    font=(FONT, 8),
).pack(side="right")

chat_body = tkinter.Frame(chat_card, bg=CARD)
chat_body.pack(fill="both", expand=True, padx=14, pady=(0, 12))

chat_scroll = tkinter.Scrollbar(chat_body, orient="vertical")
chat_scroll.pack(side="right", fill="y")

chat_box = tkinter.Text(
    chat_body,
    height=14,
    bg=CARD,
    fg=TEXT,
    font=(FONT, 10),
    relief="flat",
    bd=0,
    padx=8,
    pady=8,
    wrap="word",
    state="disabled",
    yscrollcommand=chat_scroll.set,
    insertbackground=TEXT,
    selectbackground="#2b3550",
    spacing1=2,
    spacing3=2,
)
chat_box.pack(side="left", fill="both", expand=True)
chat_scroll.config(command=chat_box.yview)

chat_box.tag_configure("you_meta", foreground=CYAN, font=(FONT, 8, "bold"), spacing1=8)
chat_box.tag_configure("katya_meta", foreground=PINK, font=(FONT, 8, "bold"), spacing1=8)
chat_box.tag_configure("system_meta", foreground=MUTED, font=(FONT, 8, "bold"), spacing1=8)
chat_box.tag_configure("you", foreground=TEXT, font=(FONT, 10), lmargin1=2, lmargin2=2)
chat_box.tag_configure("katya", foreground="#f3e8ff", font=(FONT, 10), lmargin1=2, lmargin2=2)
chat_box.tag_configure(
    "system",
    foreground=MUTED,
    font=(FONT, 9, "italic"),
    spacing3=6,
    lmargin1=2,
    lmargin2=2,
)


def _is_window_visible():
    try:
        return window.state() != "iconic" and bool(window.winfo_viewable())
    except Exception:
        return False


def hide_window_for_screenshot():
    # Скрывает окно перед скриншотом, чтобы Катя не попала в кадр.
    global window_hidden_for_shot, user_minimized
    try:
        user_minimized = (window.state() == "iconic")
    except Exception:
        user_minimized = False
    if user_minimized:
        window_hidden_for_shot = False
        return False
    window_hidden_for_shot = True
    try:
        window.withdraw()
        window.update_idletasks()
        window.update()
    except Exception:
        pass
    time.sleep(0.15)
    return True


def restore_window_after_screenshot():
    # Возвращает окно после скриншота, если пользователь его не сворачивал.
    global window_hidden_for_shot
    if not window_hidden_for_shot:
        return
    window_hidden_for_shot = False
    if user_minimized:
        return
    try:
        window.deiconify()
        window.lift()
        window.attributes("-topmost", bool(topmost_enabled))
    except Exception:
        pass


def safe_take_screenshot(shot_path):
    hide_window_for_screenshot()
    try:
        eye.take_screenshot(shot_path)
        return shot_path
    finally:
        restore_window_after_screenshot()
        try:
            gc.collect()
        except Exception:
            pass


def _add_message_ui(sender, text):
    stamp = time.strftime("%H:%M")
    tags = {
        "Ты": ("you_meta", "you"),
        "Катя": ("katya_meta", "katya"),
    }
    meta_tag, body_tag = tags.get(sender, ("system_meta", "system"))
    chat_box.config(state="normal")
    chat_box.insert(tkinter.END, "%s  %s\n" % (sender.upper(), stamp), meta_tag)
    chat_box.insert(tkinter.END, "%s\n\n" % text, body_tag)
    chat_box.config(state="disabled")
    chat_box.see(tkinter.END)


def add_message(sender, text):
    ui_queue.put(("chat", sender, text))


def say_text(text, wait=False):
    if not wait:
        ui_queue.put(("say", text))
        return
    done = threading.Event()
    speech_queue.put((text, done))
    done.wait(timeout=30)


def update_music_ui():
    if music.opened:
        music_label.config(text=music.current_name() or "Трек")
        if music.paused:
            music_status.config(text="пауза", fg=YELLOW)
            music_toggle_button.config(text="Играть")
        else:
            music_status.config(text="играет", fg=GREEN)
            music_toggle_button.config(text="Пауза")
    else:
        music_toggle_button.config(text="Играть")
        if music.tracks:
            music_status.config(text="локально", fg=MUTED)
            if 0 <= music.index < len(music.tracks):
                music_label.config(text=music.current_name())
            else:
                music_label.config(text="Готово к запуску")
        else:
            music_status.config(text="локально", fg=MUTED)
            music_label.config(text="Добавь MP3 или WAV в папку music рядом с программой")


def stop_playback():
    music.stop()
    music.tracks = []
    music.index = -1
    ui_queue.put(("music_ui",))


def start_local_music():
    music.scan()
    if not music.tracks:
        ui_queue.put(("music_ui",))
        return MUSIC_EMPTY
    if music.opened:
        if music.paused:
            music.toggle_pause()
            ui_queue.put(("music_ui",))
            return "Продолжаю: %s." % music.current_name()
        ui_queue.put(("music_ui",))
        return "Уже играет: %s." % music.current_name()
    path = music.play()
    ui_queue.put(("music_ui",))
    if path is None:
        return "Не получилось открыть трек. Лучше всего работают MP3 и WAV."
    return "Включаю: %s." % music.current_name()


def start_music(query=None):
    if music.opened:
        if music.paused:
            music.toggle_pause()
            ui_queue.put(("music_ui",))
            return "Продолжаю: %s." % music.current_name()
        ui_queue.put(("music_ui",))
        return "Уже играет: %s." % music.current_name()
    return start_local_music()


def next_track():
    if not music.tracks:
        music.scan()
    if not music.tracks:
        ui_queue.put(("music_ui",))
        return MUSIC_EMPTY
    path = music.next()
    ui_queue.put(("music_ui",))
    if path is None:
        return "Не получилось включить следующий трек."
    return "Включаю: %s." % music.current_name()


def prev_track():
    if not music.tracks:
        music.scan()
    if not music.tracks:
        ui_queue.put(("music_ui",))
        return MUSIC_EMPTY
    path = music.prev()
    ui_queue.put(("music_ui",))
    if path is None:
        return "Не получилось включить предыдущий трек."
    return "Включаю: %s." % music.current_name()


def music_play_pause():
    def worker():
        if not music.opened:
            add_message("Система", "Ищу музыку на компьютере...")
        answer = start_music()
        add_message("Катя", answer)
        if not music.opened:
            say_text(answer)

    threading.Thread(target=worker, daemon=True).start()


def music_next_track():
    def worker():
        answer = next_track()
        add_message("Катя", answer)
        if not music.opened:
            say_text(answer)

    threading.Thread(target=worker, daemon=True).start()


def music_prev_track():
    def worker():
        answer = prev_track()
        add_message("Катя", answer)
        if not music.opened:
            say_text(answer)

    threading.Thread(target=worker, daemon=True).start()


def music_stop():
    stop_playback()
    add_message("Система", "Музыка остановлена.")


def handle_music_command(user_text):
    low = user_text.lower().replace("ё", "е").strip()
    has_music_word = any(word in low for word in ("музык", "песн", "трек", "композиц"))
    standalone = (
        "играй", "плей", "вруби", "пауза", "стоп", "дальше",
        "следующая", "следующий", "предыдущая", "предыдущий",
        "назад", "продолжи", "продолжай",
    )
    if not has_music_word and low not in standalone:
        return None

    if any(word in low for word in ("выключ", "стоп", "останов", "хватит", "тише")):
        if music.opened:
            stop_playback()
            return "Музыку выключила."
        return "Музыка и так не играет."

    if "пауз" in low:
        if music.opened:
            music.toggle_pause()
            ui_queue.put(("music_ui",))
            if music.paused:
                return "Поставила на паузу."
            return "Продолжаю: %s." % music.current_name()
        return "Сейчас ничего не играет."

    if any(word in low for word in ("следующ", "дальше", "переключ")):
        return next_track()

    if any(word in low for word in ("предыдущ", "назад")):
        return prev_track()

    if any(word in low for word in ("включ", "играй", "вруби", "плей", "поставь", "запусти", "хочу", "продолж")):
        return start_music()

    return "Могу включить музыку из папки music рядом с программой. Скажи: \"включи музыку\"."


def _normalize_text(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower().replace("ё", "е"))


_OPEN_VERBS = (
    "открой", "открыть", "открывай", "запусти", "запустить", "запускай",
    "включи", "включить", "стартуй", "загрузи", "вруби",
)

_APP_ALIASES = {
    "хром": "google chrome",
    "хром браузер": "google chrome",
    "гугл хром": "google chrome",
    "chrome": "google chrome",
    "гугл": "google chrome",
    "роблокс": "roblox",
    "роблокс плеер": "roblox player",
    "роблокс студио": "roblox studio",
    "стим": "steam",
    "steam": "steam",
    "опера": "браузер opera gx",
    "опера гх": "браузер opera gx",
    "opera": "браузер opera gx",
    "яндекс браузер": "яндекс браузер с алисой ai",
    "яндекс": "яндекс браузер с алисой ai",
    "эдж": "microsoft edge",
    "edge": "microsoft edge",
    "ворд": "word",
    "word": "word",
    "эксель": "excel",
    "excel": "excel",
    "паверпоинт": "powerpoint",
    "powerpoint": "powerpoint",
    "пауэрпоинт": "powerpoint",
    "пайчарм": "pycharm 2026.2",
    "пипчарм": "pycharm 2026.2",
    "pycharm": "pycharm 2026.2",
    "визуал студио": "visual studio 2022",
    "visual studio": "visual studio 2022",
    "обс": "obs",
    "obs": "obs",
    "телеграм": "telegram",
    "telegram": "telegram",
    "дискорд": "discord",
    "discord": "discord",
}

_SYSTEM_APPS = {
    "блокнот": "notepad.exe",
    "notepad": "notepad.exe",
    "калькулятор": "calc.exe",
    "calculator": "calc.exe",
    "пейнт": "mspaint.exe",
    "paint": "mspaint.exe",
    "ножницы": "snippingtool.exe",
    "snipping tool": "snippingtool.exe",
    "проводник": "explorer.exe",
    "explorer": "explorer.exe",
    "wordpad": "write.exe",
    "вордпад": "write.exe",
    "терминал": "wt.exe",
    "terminal": "wt.exe",
    "диспетчер задач": "taskmgr.exe",
    "task manager": "taskmgr.exe",
    "настройки": "ms-settings:",
    "параметры": "ms-settings:",
    "settings": "ms-settings:",
    "панель управления": "control.exe",
    "control panel": "control.exe",
    "командная строка": "cmd.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
}

_SITE_ALIASES = {
    "ютуб": "https://www.youtube.com",
    "youtube": "https://www.youtube.com",
    "вк": "https://vk.com",
    "vk": "https://vk.com",
    "вконтакте": "https://vk.com",
    "телеграм веб": "https://web.telegram.org",
    "telegram web": "https://web.telegram.org",
    "яндекс поиск": "https://ya.ru",
    "яндекс.поиск": "https://ya.ru",
    "гугл поиск": "https://www.google.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "гитхаб": "https://github.com",
    "госуслуги": "https://www.gosuslugi.ru",
    "почта": "https://mail.google.com",
    "почту": "https://mail.google.com",
    "браузер": "https://www.google.com",
    "интернет": "https://www.google.com",
}


def _strip_open_prefix(text):
    low = _normalize_text(text)
    low = re.sub(r"^(пожалуйста|плиз|пж|катя|катюша|катенька|катерина)\s+", "", low)
    low = re.sub(r"^(открой|открыть|открывай|запусти|запустить|запускай|включи|включить|стартуй|загрузи|вруби)\s+", "", low)
    low = re.sub(r"^(пожалуйста|плиз|пж)\s+", "", low)
    low = re.sub(r"^(игру|программу|приложение|сайт)\s+", "", low)
    low = re.sub(r"\s+(пожалуйста|плиз|пж|катя)$", "", low)
    return low.strip(" .,!?:;-—")


def _find_app(query):
    q = _normalize_text(query)
    q = _APP_ALIASES.get(q, q)
    if not q:
        return None
    try:
        if not launcher.found_apps:
            launcher.scan()
    except Exception:
        pass
    if q in launcher.found_apps:
        return q
    matches = []
    for key in launcher.found_apps:
        k = _normalize_text(key)
        if q == k:
            return key
        if len(q) >= 3 and q in k:
            matches.append((-len(k), key))
    if matches:
        matches.sort()
        return matches[0][1]
    tokens = [t for t in re.split(r"[^0-9a-zа-я]+", q) if len(t) >= 3]
    if not tokens:
        return None
    best_key = None
    best_score = 0
    for key in launcher.found_apps:
        k = _normalize_text(key)
        score = sum(1 for t in tokens if t in k)
        if score > best_score:
            best_score = score
            best_key = key
    if best_key and best_score >= max(1, len(tokens) - 1):
        return best_key
    return None


def _candidate_apps(user_text, limit=20):
    low = _normalize_text(user_text)
    tokens = [t for t in re.split(r"[^0-9a-zа-я]+", low) if len(t) >= 3]
    scored = []
    for key in launcher.found_apps:
        k = _normalize_text(key)
        score = sum(1 for t in tokens if t in k)
        if score:
            scored.append((score, key))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [key for _, key in scored[:limit]]


def handle_direct_command(user_text):
    low = _normalize_text(user_text)
    if not low:
        return None

    if re.search(r"\b(котор(ый|ое) час|сколько времени|текущее время|время сейчас)\b", low):
        return "Сейчас %s." % time.strftime("%H:%M")

    if re.search(r"\b(какое сегодня число|какая сегодня дата|какой сегодня день|сегодняшняя дата)\b", low):
        months = (
            "января", "февраля", "марта", "апреля", "мая", "июня",
            "июля", "августа", "сентября", "октября", "ноября", "декабря",
        )
        now = datetime.datetime.now()
        return "Сегодня %d %s %d года." % (now.day, months[now.month - 1], now.year)

    search_match = re.match(r"^(найди|поищи|загугли|погугли|search)\s+(.+)$", low)
    if search_match:
        query = search_match.group(2).strip(" .,!?:;-—")
        if query:
            webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(query))
            return "Ищу в интернете: %s." % query

    open_match = re.match(
        r"^(открой|открыть|открывай|запусти|запустить|запускай|включи|включить|стартуй|загрузи|вруби)\s+(.+)$",
        low,
    )
    if open_match:
        target = _strip_open_prefix(open_match.group(2))
        if not target:
            return None

        site = _SITE_ALIASES.get(target)
        if site:
            webbrowser.open(site)
            return "Открываю %s." % target

        if target.startswith(("http://", "https://")):
            webbrowser.open(target)
            return "Открываю сайт."
        if re.match(r"^[a-z0-9-]+\.[a-z]{2,}(/.*)?$", target):
            webbrowser.open("https://" + target)
            return "Открываю сайт %s." % target

        system_app = _SYSTEM_APPS.get(target)
        if system_app:
            try:
                os.startfile(system_app)
                return "Открываю %s." % target
            except Exception:
                return "Не получилось открыть %s." % target

        app = _find_app(target)
        if app:
            try:
                launcher.run_by_name(app)
                return "Открываю %s." % app
            except Exception:
                return "Не получилось открыть %s." % app

        return "Не нашла программу «%s». Попробуй сказать по-другому." % target

    # Точное имя программы/сайта без слова «открой».
    if low in _SYSTEM_APPS:
        try:
            os.startfile(_SYSTEM_APPS[low])
            return "Открываю %s." % low
        except Exception:
            return "Не получилось открыть %s." % low
    if low in _SITE_ALIASES:
        webbrowser.open(_SITE_ALIASES[low])
        return "Открываю %s." % low

    return None


def handle_navigator_command(user_text):
    low = _normalize_text(user_text)
    if "штурман" not in low:
        return None
    if any(w in low for w in ("включ", "запуст", "вруби", "активир")):
        toggle_navigator(force=True)
        return "__handled__"
    if any(w in low for w in ("выключ", "останов", "отключ", "выруби", "хватит")):
        toggle_navigator(force=False)
        return "__handled__"
    return None


def extract_wake_command(text):
    raw = (text or "").strip()
    low = raw.lower().replace("ё", "е")
    match = re.search(
        r"\bкат(я|ю|е|ь|ей|юша|юши|юше|юшу|юш|енька|еньки|еньке|еньку|еньк|ерина|ерины|ерине|ерину|ерин)\b",
        low,
    )
    if not match:
        return None
    command = (raw[:match.start()] + " " + raw[match.end():]).strip(" ,.!?:;-—")
    command = re.sub(r"^(слушай|эй|алло|привет)\b[\s,!.:-]*", "", command, flags=re.IGNORECASE).strip(" ,.!?:;-—")
    return command


def process_command(user_text, from_voice=False):
    add_message("Ты", user_text)

    nav_answer = handle_navigator_command(user_text)
    if nav_answer is not None:
        return

    music_answer = handle_music_command(user_text)
    if music_answer is not None:
        add_message("Катя", music_answer)
        if not music.opened:
            say_text(music_answer)
        return

    direct_answer = handle_direct_command(user_text)
    if direct_answer is not None:
        add_message("Катя", direct_answer)
        say_text(direct_answer)
        return

    # Для запуска программ сначала пробуем офлайн-сопоставление по названию.
    app = _find_app(user_text)
    if app and launcher.run_by_name(app):
        answer = "Запускаю %s!" % app
        add_message("Катя", answer)
        say_text(answer)
        return

    # Если офлайн не получилось, даём модели короткий список кандидатов.
    apps_names = _candidate_apps(user_text, limit=15)
    if apps_names:
        decision = brain.decide_action(user_text, apps_names)
        if decision in launcher.found_apps and launcher.run_by_name(decision):
            answer = "Запускаю %s!" % decision
            add_message("Катя", answer)
            say_text(answer)
            return

    answer = brain.chat_only(user_text)
    add_message("Катя", answer)
    say_text(answer)


def send_text(event=None):
    value = entry_box.get().strip()
    if not value:
        return
    entry_box.delete(0, tkinter.END)
    threading.Thread(target=process_command, args=(value,), daemon=True).start()


def start_katya():
    add_message("Система", "Смотрю на экран и думаю...")
    shot_path = os.path.join(tempfile.gettempdir(), "katya_eye.jpg")
    try:
        safe_take_screenshot(shot_path)
    except Exception:
        shot_path = os.path.join(tempfile.gettempdir(), "eye_test.jpg")
    try:
        answer = brain.check_fight(shot_path)
    except Exception:
        answer = "Не получилось проанализировать экран."
    upper = (answer or "").strip().upper()
    if upper.startswith("ПАУЗА"):
        add_message("Катя", "Похоже, игра свёрнута или пауза.")
        say_text("Похоже, игра на паузе.")
        return
    if upper.startswith("СПРОСИ_ИГРУ"):
        add_message("Катя", "Во что ты играешь? Напиши или скажи название игры.")
        say_text("Во что ты играешь? Скажи название игры.")
        ask_game_name_async()
        return
    add_message("Катя", answer)
    say_text(answer)


def talk_katya():
    if not _listen_lock.acquire(blocking=False):
        add_message("Система", "Микрофон уже слушает.")
        return
    try:
        # Не слушаем, пока Катя сама говорит.
        while _is_speaking():
            time.sleep(0.1)
        add_message("Система", "Слушаю микрофон...")
        set_status("слушаю...", CYAN)
        question = ear.listen(seconds=5)
        if question:
            set_status("думаю", CYAN)
            process_command(question, from_voice=True)
            set_status("на связи", GREEN)
        else:
            add_message("Катя", "Не расслышала, попробуй ещё раз.")
            set_status("на связи", GREEN)
    finally:
        _listen_lock.release()


def ask_game_name_async():
    def worker():
        if not _listen_lock.acquire(blocking=False):
            return
        try:
            while _is_speaking():
                time.sleep(0.1)
            set_status("жду название игры", YELLOW)
            name = ear.listen(seconds=5)
            if name:
                clean = extract_wake_command(name)
                if clean:
                    name = clean
                brain.set_game(name)
                add_message("Катя", "Запомнила игру: %s." % brain.current_game)
                say_text("Запомнила. Игра: %s." % brain.current_game)
            else:
                add_message("Катя", "Не расслышала название игры. Напиши его в чат.")
            set_status("на связи", GREEN)
        finally:
            _listen_lock.release()

    threading.Thread(target=worker, daemon=True).start()


def _show_window_for_voice():
    def _ui():
        global user_minimized
        try:
            user_minimized = False
            window.deiconify()
            window.lift()
            window.attributes("-topmost", bool(topmost_enabled))
            window.focus_force()
        except Exception:
            pass
    try:
        window.after(0, _ui)
    except Exception:
        pass


def _is_speaking():
    try:
        return _speaking.is_set() or (not speech_queue.empty())
    except Exception:
        return False


def wake_word_loop():
    while True:
        try:
            if not auto_listen_enabled:
                time.sleep(0.25)
                continue
            if _is_speaking():
                time.sleep(0.15)
                continue
            if not _listen_lock.acquire(blocking=False):
                time.sleep(0.1)
                continue
            try:
                if not auto_listen_enabled or _is_speaking():
                    time.sleep(0.1)
                    continue
                # Короткое окно прослушивания для быстрой реакции на имя.
                phrase = ear.listen(seconds=2)
            finally:
                _listen_lock.release()
            if not phrase:
                continue
            low = phrase.lower().replace("ё", "е")
            if "кат" not in low:
                continue
            command = extract_wake_command(phrase)
            if command is None:
                continue

            # Мгновенная реакция: показываем окно и статус.
            _show_window_for_voice()
            set_status("слушаю...", CYAN)

            if not command:
                add_message("Катя", "Да!")
                # Говорим коротко и ждём окончания, чтобы не услышать саму себя.
                say_text("Да!", wait=True)
                if not _listen_lock.acquire(blocking=False):
                    continue
                try:
                    set_status("слушаю...", CYAN)
                    follow = ear.listen(seconds=5)
                finally:
                    _listen_lock.release()
                if follow:
                    set_status("думаю", CYAN)
                    process_command(follow, from_voice=True)
                    set_status("на связи", GREEN)
                else:
                    add_message("Катя", "Не расслышала команду.")
                    set_status("на связи", GREEN)
                continue

            # Команда сказана слитно с именем — выполняем сразу.
            set_status("думаю", CYAN)
            process_command(command, from_voice=True)
            set_status("на связи", GREEN)
        except Exception:
            time.sleep(0.2)


def navigator_loop():
    global _last_navigator_tip, _last_navigator_at
    while True:
        try:
            if not navigator_enabled:
                time.sleep(1.0)
                continue
            now = time.time()
            wait_for = 4.0 - (now - _last_navigator_at)
            if wait_for > 0:
                time.sleep(min(wait_for, 0.4))
                continue
            _last_navigator_at = time.time()
            if not navigator_enabled:
                continue
            shot_path = os.path.join(tempfile.gettempdir(), "katya_nav.jpg")
            try:
                safe_take_screenshot(shot_path)
            except Exception:
                continue
            try:
                answer = brain.check_fight(shot_path)
            except Exception:
                continue
            text = (answer or "").strip()
            if not text:
                continue
            upper = text.upper()
            if upper.startswith("ПАУЗА"):
                continue
            if upper.startswith("СПРОСИ_ИГРУ"):
                if _last_navigator_tip != "СПРОСИ_ИГРУ":
                    _last_navigator_tip = "СПРОСИ_ИГРУ"
                    add_message("Катя", "Во что ты играешь? Назови игру, и я подскажу лучше.")
                    say_text("Во что ты играешь?")
                    ask_game_name_async()
                continue
            if text == _last_navigator_tip:
                continue
            _last_navigator_tip = text
            add_message("Катя", "[Штурман] " + text)
            say_text(text)
            try:
                gc.collect()
            except Exception:
                pass
        except Exception:
            time.sleep(1.0)


def hotkey_loop():
    # Глобальная горячая клавиша F8 (работает даже поверх игры)
    vk_f8 = 0x77
    was_down = False
    while True:
        try:
            down = bool(ctypes.windll.user32.GetAsyncKeyState(vk_f8) & 0x8000)
            if down and not was_down:
                window.after(0, hide_or_show_window)
            was_down = down
        except Exception:
            pass
        time.sleep(0.05)


_last_gc_at = 0.0


def watch_music():
    global _last_gc_at
    try:
        if (
            music.opened
            and not music.paused
            and time.time() - music.started_at > 2
            and music.mode() == "stopped"
        ):
            path = music.next()
            ui_queue.put(("music_ui",))
            if path is None:
                stop_playback()
            else:
                add_message("Катя", "Дальше: %s." % music.current_name())
        now = time.time()
        if now - _last_gc_at > 60:
            _last_gc_at = now
            gc.collect()
    except Exception:
        pass
    window.after(1200, watch_music)


composer = tkinter.Frame(window, bg=BG)
composer.pack(fill="x", padx=18, pady=(10, 6))

entry_wrap = tkinter.Frame(
    composer,
    bg=CARD_2,
    highlightbackground=BORDER,
    highlightthickness=1,
    bd=0,
)
entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 10))

entry_box = tkinter.Entry(
    entry_wrap,
    bg=CARD_2,
    fg=TEXT,
    insertbackground=TEXT,
    font=(FONT, 11),
    relief="flat",
    bd=0,
)
entry_box.pack(fill="x", padx=14, pady=13)
entry_box.insert(0, "Спроси что-нибудь...")
entry_box.bind("<Return>", send_text)

placeholder_active = {"value": True}


def clear_placeholder(_event):
    if placeholder_active["value"]:
        entry_box.delete(0, tkinter.END)
        entry_box.config(fg=TEXT)
        placeholder_active["value"] = False


def restore_placeholder(_event):
    if not entry_box.get().strip():
        entry_box.delete(0, tkinter.END)
        entry_box.insert(0, "Спроси что-нибудь...")
        entry_box.config(fg=MUTED)
        placeholder_active["value"] = True


entry_box.config(fg=MUTED)
entry_box.bind("<FocusIn>", clear_placeholder)
entry_box.bind("<FocusOut>", restore_placeholder)

send_button = make_button(
    composer,
    "Отправить",
    send_text,
    ACCENT,
    "white",
    ACCENT_HOVER,
    padx=18,
    pady=12,
)
send_button.pack(side="right")

controls_bar = tkinter.Frame(window, bg=BG)
controls_bar.pack(fill="x", padx=18, pady=(0, 8))

topmost_button = make_button(
    controls_bar,
    "Поверх окон: ВКЛ",
    lambda: toggle_topmost(),
    CYAN,
    DARK_TEXT,
    CYAN_HOVER,
    font=(FONT, 9, "bold"),
    padx=10,
    pady=9,
)
topmost_button.pack(side="left", fill="x", expand=True, padx=(0, 6))

auto_listen_button = make_button(
    controls_bar,
    "Авто-слух: ВКЛ",
    lambda: toggle_auto_listen(),
    "#1a2233",
    GREEN,
    "#223049",
    font=(FONT, 9, "bold"),
    padx=10,
    pady=9,
)
auto_listen_button.pack(side="left", fill="x", expand=True, padx=6)

navigator_button = make_button(
    controls_bar,
    "Штурман: ВЫКЛ",
    lambda: toggle_navigator(),
    "#1a1d24",
    MUTED,
    "#252a33",
    font=(FONT, 9, "bold"),
    padx=10,
    pady=9,
)
navigator_button.pack(side="left", fill="x", expand=True, padx=(6, 0))


def update_auto_listen_button():
    if auto_listen_enabled:
        auto_listen_button.config(text="Авто-слух: ВКЛ", fg=GREEN, bg="#1a2233", activebackground="#223049")
    else:
        auto_listen_button.config(text="Авто-слух: ВЫКЛ", fg=MUTED, bg="#1a1d24", activebackground="#252a33")


def toggle_auto_listen(silent=False):
    global auto_listen_enabled
    auto_listen_enabled = not auto_listen_enabled
    update_auto_listen_button()
    if not silent:
        state = "включён" if auto_listen_enabled else "выключен"
        add_message("Система", "Авто-слух: %s." % state)


def update_navigator_button():
    if navigator_enabled:
        navigator_button.config(text="Штурман: ВКЛ", fg="#ffd6a6", bg="#3a2412", activebackground="#4a2f18")
    else:
        navigator_button.config(text="Штурман: ВЫКЛ", fg=MUTED, bg="#1a1d24", activebackground="#252a33")


def toggle_navigator(force=None, silent=False):
    global navigator_enabled, _last_navigator_tip
    new_state = (not navigator_enabled) if force is None else bool(force)
    if new_state == navigator_enabled:
        if not silent:
            add_message("Система", "Штурман уже %s." % ("включён" if navigator_enabled else "выключен"))
        return
    navigator_enabled = new_state
    _last_navigator_tip = ""
    update_navigator_button()
    if not silent:
        if navigator_enabled:
            add_message("Система", "Игровой штурман включён: смотрю экран каждые 4 секунды.")
            say_text("Штурман включён.")
        else:
            add_message("Система", "Игровой штурман выключен.")
            say_text("Штурман выключен.")


def hide_or_show_window():
    try:
        state = window.state()
    except Exception:
        state = "normal"
    try:
        if state == "iconic" or not window.winfo_viewable():
            window.deiconify()
            window.after(50, lambda: (window.lift(), window.attributes("-topmost", bool(topmost_enabled)), window.focus_force()))
        else:
            window.iconify()
    except Exception:
        try:
            window.deiconify()
        except Exception:
            pass


actions = tkinter.Frame(window, bg=BG)
actions.pack(fill="x", padx=18, pady=(0, 10))

btn_screen = make_button(
    actions,
    "Экран",
    lambda: threading.Thread(target=start_katya, daemon=True).start(),
    CARD_2,
    TEXT,
    "#222a3b",
    pady=8,
)
btn_screen.pack(side="left", fill="x", expand=True, padx=(0, 6))

btn_voice = make_button(
    actions,
    "Голос",
    lambda: threading.Thread(target=talk_katya, daemon=True).start(),
    CYAN,
    DARK_TEXT,
    CYAN_HOVER,
    pady=8,
)
btn_voice.pack(side="left", fill="x", expand=True, padx=6)

btn_music = make_button(
    actions,
    "Музыка",
    music_play_pause,
    PINK,
    DARK_TEXT,
    PINK_HOVER,
    pady=8,
)
btn_music.pack(side="left", fill="x", expand=True, padx=(6, 0))

music_card = tkinter.Frame(
    window,
    bg=CARD,
    highlightbackground=BORDER,
    highlightthickness=1,
    bd=0,
)
music_card.pack(fill="x", padx=18, pady=(0, 10))

music_head = tkinter.Frame(music_card, bg=CARD)
music_head.pack(fill="x", padx=12, pady=(10, 2))
tkinter.Label(
    music_head,
    text="Музыка",
    bg=CARD,
    fg=TEXT,
    font=(FONT, 9, "bold"),
).pack(side="left")
music_status = tkinter.Label(
    music_head,
    text="локально",
    bg=CARD,
    fg=MUTED,
    font=(FONT, 9),
)
music_status.pack(side="right")

music_label = tkinter.Label(
    music_card,
    text="Нажми «Играть» — включу музыку из папки music",
    bg=CARD,
    fg=MUTED,
    font=(FONT, 9),
    anchor="w",
    justify="left",
    wraplength=460,
)
music_label.pack(fill="x", padx=12, pady=(0, 8))

music_controls = tkinter.Frame(music_card, bg=CARD)
music_controls.pack(fill="x", padx=10, pady=(0, 10))

btn_prev = make_button(music_controls, "Пред", music_prev_track, CARD_2, TEXT, "#222a3b", pady=7)
btn_prev.pack(side="left", fill="x", expand=True, padx=3)

music_toggle_button = make_button(
    music_controls,
    "Играть",
    music_play_pause,
    ACCENT,
    "white",
    ACCENT_HOVER,
    pady=7,
)
music_toggle_button.pack(side="left", fill="x", expand=True, padx=3)

btn_next = make_button(music_controls, "След", music_next_track, CARD_2, TEXT, "#222a3b", pady=7)
btn_next.pack(side="left", fill="x", expand=True, padx=3)

btn_stop = make_button(music_controls, "Стоп", music_stop, "#2a1b1f", "#fda4af", "#3a242a", pady=7)
btn_stop.pack(side="left", fill="x", expand=True, padx=3)

footer = tkinter.Frame(window, bg=BG)
footer.pack(fill="x", padx=18, pady=(0, 12))
tkinter.Label(
        footer,
        text="Enter - отправить  |  F8 - скрыть/показать  |  \"Катя\" - голосовая команда",
        bg=BG,
        fg=MUTED,
        font=(FONT, 8),
    ).pack(side="left")
tkinter.Label(
    footer,
    text="модель: " + opt.model_name,
    bg=BG,
    fg=MUTED,
    font=(FONT, 8),
).pack(side="right")


def on_close():
    try:
        music.stop()
    except Exception:
        pass
    window.destroy()


window.protocol("WM_DELETE_WINDOW", on_close)


def _on_minimize(event):
    global user_minimized
    try:
        if event.widget == window and window.state() == "iconic":
            user_minimized = True
    except Exception:
        pass


def _on_restore(event):
    global user_minimized
    try:
        if event.widget == window and window.state() != "iconic":
            user_minimized = False
    except Exception:
        pass


window.bind("<Unmap>", _on_minimize)
window.bind("<Map>", _on_restore)


def check_queue():
    try:
        while True:
            item = ui_queue.get_nowait()
            if not item:
                continue
            kind = item[0]
            if kind == "chat":
                _add_message_ui(item[1], item[2])
            elif kind == "say":
                speech_queue.put(item[1])
            elif kind == "music_ui":
                update_music_ui()
            elif kind == "status":
                set_status(item[1], item[2])
    except queue.Empty:
        pass
    except Exception:
        pass
    window.after(50, check_queue)


add_message("Катя", "Привет! Я Катя. Могу поговорить, запустить приложение, оценить экран и включить музыку с компьютера.")
update_pro_button()
update_music_ui()
watch_music()
check_queue()
update_topmost_button()
update_auto_listen_button()
update_navigator_button()
threading.Thread(target=wake_word_loop, daemon=True).start()
threading.Thread(target=navigator_loop, daemon=True).start()
threading.Thread(target=hotkey_loop, daemon=True).start()
entry_box.focus_set()
window.mainloop()
