# -*- coding: utf-8 -*-
import ctypes
import datetime
import difflib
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
        for _title in (
        "Катя 3.0", "Катя 2.15", "Катя 2.14", "Катя 2.13", "Катя 2.12"
    ):
            hwnd = user32.FindWindowW(None, _title)
            if hwnd:
                break
        if hwnd:
            user32.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    except Exception:
        pass


def _acquire_single_instance():
    """Системный замок Windows: второй процесс сразу завершается."""
    global _INSTANCE_MUTEX
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_bool,
            ctypes.c_wchar_p,
        ]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _INSTANCE_MUTEX = kernel32.CreateMutexW(
            None, False, "KatyaAI_SingleInstance_Mutex"
        )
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
from brain import AiBrain, get_hwid
from voice import VoiceEar, VoiceMouth
from apps import AppLauncher
from music import MusicPlayer, MUSIC_EMPTY

WIDTH = 520
HEIGHT = 780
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
EULA_FLAG = os.path.join(BASE_DIR, "eula_accepted.flag")
EULA_FALLBACK_FLAG = os.path.join(
    os.environ.get("PUBLIC") or r"C:\Users\Public",
    "Katya",
    "eula_accepted.flag",
)

PRO_UNTIL = None


# ---------- Шифрование пароля Pro с привязкой к HWID ----------
def _xor_bytes(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _hwid_salt(hwid: str) -> bytes:
    return hashlib.sha256(("KATYA-HWID-SALT-" + hwid).encode("utf-8")).digest()


def encrypt_pro_password(password: str, hwid: str) -> str:
    """Шифрует пароль Pro для хранения в license.key."""
    import base64

    raw = password.encode("utf-8")
    encrypted = _xor_bytes(raw, _hwid_salt(hwid))
    return base64.b64encode(encrypted).decode("ascii")


def decrypt_pro_password(encrypted: str, hwid: str) -> str:
    """Расшифровывает пароль Pro из license.key. Возвращает '' при ошибке."""
    import base64

    try:
        raw = base64.b64decode(encrypted.encode("ascii"))
        decrypted = _xor_bytes(raw, _hwid_salt(hwid))
        return decrypted.decode("utf-8").strip()
    except Exception:
        return ""


def read_license_key() -> str:
    """Читает зашифрованный пароль Pro из license.key."""
    if not os.path.exists(LICENSE_FILE):
        return ""
    try:
        with open(LICENSE_FILE, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except Exception:
        return ""


def save_license(encrypted_password: str) -> bool:
    try:
        with open(LICENSE_FILE, "w", encoding="utf-8") as handle:
            handle.write(encrypted_password + "\n")
        return True
    except Exception:
        return False


def clear_license():
    try:
        if os.path.exists(LICENSE_FILE):
            os.remove(LICENSE_FILE)
    except Exception:
        pass


def refresh_pro_status():
    """
    При запуске: если license.key существует, пытаемся расшифровать пароль
    и включить Pro через brain.set_pro(True, password).
    """
    global PRO_UNTIL
    encrypted = read_license_key()
    if not encrypted:
        PRO_UNTIL = None
        brain.set_pro(False)
        return PRO_UNTIL

    hwid = get_hwid()
    password = decrypt_pro_password(encrypted, hwid)
    if password and brain.set_pro(True, password):
        PRO_UNTIL = "активен"
    else:
        PRO_UNTIL = None
        brain.set_pro(False)
    return PRO_UNTIL


opt = Optimizer()
opt.check_ram()

size = opt.get_texture_size()
eye = ScreenEye(size)
brain = AiBrain(opt.model_name)

# Проверяем сохранённый Pro-пароль при старте
refresh_pro_status()

ear = VoiceEar()
mouth = VoiceMouth()
launcher = AppLauncher(scan_now=False)
music = MusicPlayer(BASE_DIR, scan_now=False)

ui_queue = queue.Queue()
speech_queue = queue.Queue()

topmost_enabled = True
auto_listen_enabled = True
IS_SPEAKING = False
navigator_enabled = False
window_hidden_for_shot = False
user_minimized = False
_listen_lock = threading.Lock()
_last_navigator_tip = ""
_last_navigator_at = 0.0
last_nav_phrase = ""

# --- штурман ---
navigator_thread = None
navigator_stop = threading.Event()

_speaking = threading.Event()


def _speech_worker():
    global IS_SPEAKING
    while True:
        item = speech_queue.get()
        if item is None:
            return
        text = item
        done = None
        quality = False
        if isinstance(item, tuple):
            text = item[0]
            if len(item) > 1:
                done = item[1]
            if len(item) > 2:
                quality = bool(item[2])
        try:
            IS_SPEAKING = True
            _speaking.set()
            try:
                ear.pause()
            except Exception:
                pass
            mouth.say(text, quality=quality)
        except Exception:
            pass
        finally:
            try:
                ear.resume()
            except Exception:
                pass
            # Пауза после речи, чтобы микрофон не поймал хвост/эхо.
            time.sleep(0.35)
            IS_SPEAKING = False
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
        if opt.ram_gb < 8:
            return
        if brain.is_pro:
            brain.warm_up()
            return
        try:
            import urllib.request as _url
            req = _url.Request(
                "http://127.0.0.1:11434/api/tags", method="GET"
            )
            with _url.urlopen(req, timeout=1.5):
                pass
        except Exception:
            return
        brain.warm_up()
    except Exception:
        pass


threading.Thread(target=_warm_up, daemon=True).start()

window = tkinter.Tk()
window.title("Катя 3.0")
window.geometry("%dx%d" % (WIDTH, HEIGHT))
window.configure(bg=BG)
window.attributes("-topmost", True)
window.resizable(True, True)
window.minsize(520, 700)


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


EULA_TEXT = (
    "ПОЛЬЗОВАТЕЛЬСКОЕ СОГЛАШЕНИЕ (EULA)\n"
    "Программа «Катя 3.0» - голосовой помощник для Windows.\n\n"
    "1. Программа предоставляется «как есть». Разработчик не гарантирует "
    "бесперебойную работу, совместимость со всеми программами и отсутствие "
    "ошибок.\n\n"
    "2. Голосовые команды могут открывать программы, менять громкость, "
    "управлять музыкой, делать снимки экрана и отправлять запросы в интернет. "
    "Используйте программу на свой риск и не оставляйте её без присмотра "
    "рядом с важными данными.\n\n"
    "3. Разработчик не несёт ответственности за любые прямые или косвенные "
    "последствия использования программы, включая потерю данных, сбои "
    "системы, блокировки аккаунтов и игровые последствия.\n\n"
    "4. Активированные лицензионные ключи возврату и обмену не подлежат. "
    "Ключ привязывается к компьютеру при первой активации. Передача ключа "
    "третьим лицам и попытки обхода защиты запрещены.\n\n"
    "5. Для работы Pro-режима приложение отправляет в GigaChat API Сбера "
    "текст запроса и скриншот (если он нужен). Данные используются только "
    "для получения ответа.\n\n"
    "6. Бесплатный режим работает через локальную модель Ollama или "
    "бесплатный облачный резерв. Качество ответов зависит от выбранной "
    "модели и интернета.\n\n"
    "7. Продолжая, вы подтверждаете, что прочитали условия и принимаете их."
)


def _eula_accepted():
    try:
        return os.path.exists(EULA_FLAG) or os.path.exists(EULA_FALLBACK_FLAG)
    except Exception:
        return False


def _save_eula_acceptance():
    for path in (EULA_FLAG, EULA_FALLBACK_FLAG):
        try:
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("accepted\n")
            return True
        except Exception:
            continue
    return False


def maybe_show_eula():
    """Показывает модальное соглашение при первом запуске."""
    if _eula_accepted():
        return True
    accepted = {"value": False}
    win = tkinter.Toplevel(window)
    win.title("Лицензионное соглашение - Катя 3.0")
    win.configure(bg=BG)
    win.geometry("580x560")
    win.resizable(False, False)
    win.attributes("-topmost", True)
    try:
        win.grab_set()
    except Exception:
        pass

    def decline():
        accepted["value"] = False
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", decline)

    tkinter.Label(
        win,
        text="КАТЯ 3.0",
        bg=BG,
        fg=TEXT,
        font=(FONT, 20, "bold"),
    ).pack(anchor="w", padx=20, pady=(18, 2))
    tkinter.Label(
        win,
        text="Перед началом работы примите условия использования",
        bg=BG,
        fg=MUTED,
        font=(FONT, 9),
    ).pack(anchor="w", padx=20, pady=(0, 10))

    text_box = tkinter.Text(
        win,
        bg=CARD,
        fg=TEXT,
        font=(FONT, 9),
        relief="flat",
        bd=0,
        padx=12,
        pady=12,
        wrap="word",
        height=17,
    )
    text_box.pack(fill="both", expand=True, padx=20)
    text_box.insert("1.0", EULA_TEXT)
    text_box.config(state="disabled")

    buttons = tkinter.Frame(win, bg=BG)
    buttons.pack(fill="x", padx=20, pady=14)

    def accept():
        _save_eula_acceptance()
        accepted["value"] = True
        win.destroy()

    decline_button = make_button(
        buttons,
        "Отказываюсь",
        decline,
        "#2a1b1f",
        "#fda4af",
        "#3a242a",
        padx=16,
        pady=10,
    )
    decline_button.pack(side="left")
    accept_button = make_button(
        buttons,
        "Принимаю",
        accept,
        GREEN,
        DARK_TEXT,
        "#10b981",
        padx=18,
        pady=10,
    )
    accept_button.pack(side="right")

    try:
        window.withdraw()
    except Exception:
        pass
    try:
        win.wait_window()
    except Exception:
        pass
    try:
        window.deiconify()
        window.lift()
    except Exception:
        pass
    return bool(accepted["value"])


class _KATYA_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _katya_guid(text):
    raw = text.strip().strip("{}").replace("-", "")
    data = bytes.fromhex(raw)
    return _KATYA_GUID(
        int.from_bytes(data[0:4], "big"),
        int.from_bytes(data[4:6], "big"),
        int.from_bytes(data[6:8], "big"),
        (ctypes.c_ubyte * 8)(*data[8:16]),
    )


def _com_method(pointer, index, restype, argtypes):
    vtable = ctypes.cast(
        ctypes.c_void_p(pointer),
        ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
    ).contents
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return prototype(vtable[index])


def _com_release(pointer):
    try:
        if pointer and pointer.value:
            _com_method(pointer.value, 2, ctypes.c_ulong, [])(pointer.value)
            pointer.value = None
    except Exception:
        pass


def _open_system_volume():
    resources = []
    ole32 = None
    try:
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_KATYA_GUID),
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.POINTER(_KATYA_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None
        ole32.CoInitializeEx(None, 0)

        enumerator = ctypes.c_void_p()
        clsid = _katya_guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid_enum = _katya_guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
        result = ole32.CoCreateInstance(
            ctypes.byref(clsid),
            None,
            7,
            ctypes.byref(iid_enum),
            ctypes.byref(enumerator),
        )
        if result != 0 or not enumerator.value:
            raise RuntimeError("CoCreateInstance")
        resources.append(enumerator)

        device = ctypes.c_void_p()
        get_endpoint = _com_method(
            enumerator.value,
            4,
            ctypes.HRESULT,
            [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
        )
        result = get_endpoint(enumerator.value, 0, 0, ctypes.byref(device))
        if result != 0 or not device.value:
            raise RuntimeError("GetDefaultAudioEndpoint")
        resources.append(device)

        volume = ctypes.c_void_p()
        iid_volume = _katya_guid("5CDF2C82-841E-4546-9722-0CF74078229A")
        activate = _com_method(
            device.value,
            3,
            ctypes.HRESULT,
            [
                ctypes.POINTER(_KATYA_GUID),
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ],
        )
        result = activate(
            device.value,
            ctypes.byref(iid_volume),
            7,
            None,
            ctypes.byref(volume),
        )
        if result != 0 or not volume.value:
            raise RuntimeError("Activate")
        resources.append(volume)
        return volume.value, resources, ole32
    except Exception:
        for item in reversed(resources):
            _com_release(item)
        if ole32 is not None:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass
        return None, [], None


def _close_system_volume(resources, ole32):
    for item in reversed(resources):
        _com_release(item)
    if ole32 is not None:
        try:
            ole32.CoUninitialize()
        except Exception:
            pass


def _get_volume_percent():
    pointer, resources, ole32 = _open_system_volume()
    if not pointer:
        return None
    try:
        getter = _com_method(
            pointer,
            9,
            ctypes.HRESULT,
            [ctypes.POINTER(ctypes.c_float), ctypes.c_void_p],
        )
        value = ctypes.c_float()
        if getter(pointer, ctypes.byref(value), None) == 0:
            return max(0, min(100, int(round(value.value * 100))))
    except Exception:
        pass
    finally:
        _close_system_volume(resources, ole32)
    return None


def _set_volume_percent(percent):
    percent = max(0, min(100, int(percent)))
    pointer, resources, ole32 = _open_system_volume()
    if pointer:
        try:
            setter = _com_method(
                pointer,
                7,
                ctypes.HRESULT,
                [ctypes.c_float, ctypes.c_void_p],
            )
            if setter(pointer, ctypes.c_float(percent / 100.0), None) == 0:
                return True
        except Exception:
            pass
        finally:
            _close_system_volume(resources, ole32)
    try:
        value = int(percent * 65535 / 100)
        ctypes.windll.winmm.waveOutSetVolume(0, value | (value << 16))
        return True
    except Exception:
        return False


def _set_mute(muted):
    pointer, resources, ole32 = _open_system_volume()
    if not pointer:
        return False
    try:
        setter = _com_method(
            pointer,
            14,
            ctypes.HRESULT,
            [ctypes.c_int, ctypes.c_void_p],
        )
        return setter(pointer, 1 if muted else 0, None) == 0
    except Exception:
        return False
    finally:
        _close_system_volume(resources, ole32)


def _change_volume(delta):
    current = _get_volume_percent()
    if current is None:
        key = 0xAF if delta > 0 else 0xAE
        for _index in range(8):
            ctypes.windll.user32.keybd_event(key, 0, 0, 0)
            ctypes.windll.user32.keybd_event(key, 0, 2, 0)
            time.sleep(0.02)
        return True
    return _set_volume_percent(current + delta)


def get_clipboard_safe():
    """Потокобезопасное чтение текста из буфера обмена Windows (CF_UNICODETEXT)."""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_bool
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = ctypes.c_bool
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_bool
        kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
        kernel32.GlobalSize.restype = ctypes.c_size_t

        CF_UNICODETEXT = 13
        for _ in range(5):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            return ""
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return ""
            try:
                return ctypes.wstring_at(pointer) or ""
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:
        return ""


def set_clipboard_safe(text):
    """Потокобезопасная запись текста в буфер обмена Windows."""
    try:
        if not isinstance(text, str):
            text = str(text)
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002

        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_bool
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_bool
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = ctypes.c_bool
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = ctypes.c_bool

        data = text.encode("utf-16-le") + b"\x00\x00"
        h_global = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h_global:
            return False
        locked = kernel32.GlobalLock(h_global)
        if not locked:
            kernel32.GlobalFree(h_global)
            return False
        try:
            ctypes.memmove(locked, data, len(data))
        finally:
            kernel32.GlobalUnlock(h_global)

        for _ in range(5):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            kernel32.GlobalFree(h_global)
            return False
        try:
            user32.EmptyClipboard()
            if not user32.SetClipboardData(CF_UNICODETEXT, h_global):
                kernel32.GlobalFree(h_global)
                return False
            # После SetClipboardData система владеет памятью.
            h_global = None
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def _read_clipboard_text():
    return get_clipboard_safe()


_NUMBER_WORDS = {
    "ноль": 0,
    "один": 1,
    "одну": 1,
    "одна": 1,
    "два": 2,
    "две": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
}

_timers = []
_timers_lock = threading.Lock()


def _parse_count(token):
    token = (token or "").strip()
    if token.isdigit():
        return int(token)
    return _NUMBER_WORDS.get(token)


def _timer_fire(label, reminder):
    try:
        ctypes.windll.kernel32.Beep(1000, 350)
    except Exception:
        pass
    if reminder:
        add_message("Катя", "Напоминаю: %s" % reminder)
        say_text("Напоминаю: %s" % reminder)
    else:
        add_message("Катя", "Таймер на %s сработал." % label)
        say_text("Таймер сработал!")


def _start_timer(seconds, label, reminder=""):
    timer = threading.Timer(seconds, _timer_fire, args=(label, reminder))
    timer.daemon = True
    with _timers_lock:
        _timers.append(timer)
    timer.start()


def _cancel_timers():
    with _timers_lock:
        count = len(_timers)
        for timer in _timers:
            try:
                timer.cancel()
            except Exception:
                pass
        _timers.clear()
    return count


def _clipboard_command(low):
    # Команды буфера: перевод/объяснение.
    has_buffer_word = ("буфер" in low) or ("буфере" in low)
    explain = any(
        word in low
        for word in ("объясни", "поясни", "расшифруй", "что в буфере", "что в буфер")
    )
    translate = any(
        word in low for word in ("переведи", "перевод", "перевести")
    )
    # "переведи" / "объясни текст" могут идти без слова "буфер"
    wants = False
    if has_buffer_word and (explain or translate):
        wants = True
    elif translate and ("буфер" in low or "это" in low or "текст" in low or low.strip() in ("переведи", "перевод")):
        wants = True
    elif explain and ("буфер" in low or "текст" in low or low.strip() in ("объясни", "объясни текст")):
        wants = True
    if not wants:
        return None

    text = get_clipboard_safe().strip()
    if not text:
        msg = "Буфер обмена пуст, сначала скопируй текст через Ctrl+C."
        return {"text": msg, "speak": msg, "copy": None}

    if len(text) > 3000:
        text = text[:3000] + "..."

    if translate:
        has_cyrillic = bool(re.search(r"[а-яА-Я]", text))
        has_latin = bool(re.search(r"[a-zA-Z]", text))
        target = "русский" if has_latin and not has_cyrillic else "английский"
        prompt = (
            "Переведи текст на %s. Верни только перевод, без пояснений.\n\n%s"
            % (target, text)
        )
        result = brain.chat_only(prompt)
        # Автоматически копируем перевод обратно в буфер.
        copied = set_clipboard_safe(result)
        suffix = "\n\n(Перевод скопирован в буфер обмена.)" if copied else ""
        return {"text": (result or "").strip() + suffix, "speak": (result or "").strip(), "copy": (result or "").strip()}

    prompt = (
        "Объясни простыми словами, что написано в тексте из буфера обмена. "
        "Ответь по-русски, коротко и по делу.\n\n%s" % text
    )
    result = brain.chat_only(prompt)
    copied = set_clipboard_safe((result or "").strip())
    suffix = "\n\n(Ответ скопирован в буфер обмена.)" if copied else ""
    return {"text": (result or "").strip() + suffix, "speak": (result or "").strip(), "copy": (result or "").strip()}


def _timer_command(low):
    cancel_verbs = (
        "отмени",
        "отменить",
        "стоп",
        "останови",
        "убери",
        "сбрось",
        "cancel",
    )
    if "таймер" in low and any(word in low for word in cancel_verbs):
        count = _cancel_timers()
        if count:
            return "Отменила таймеров: %d." % count
        return "Активных таймеров нет."
    if "таймер" not in low and "напомни" not in low:
        return None
    match = re.search(
        r"(?:таймер\w*|напомни\w*)\s*(?:на|через)?\s*"
        r"(\d+|[а-я]+)\s*(секунд\w*|сек|минут\w*|мин|час\w*|ч)\b(.*)$",
        low,
    )
    if match:
        number = _parse_count(match.group(1))
        unit = match.group(2)
        tail = (match.group(3) or "").strip(" .,!?:;-")
    else:
        fallback = re.search(
            r"таймер\w*\s*(?:на|через)?\s*(\d+)\b", low
        )
        if not fallback:
            return None
        number = int(fallback.group(1))
        unit = "минут"
        tail = ""
    if number is None or number <= 0:
        return "Не поняла длительность таймера."
    if unit.startswith("сек"):
        seconds = number
    elif unit.startswith("час") or unit.startswith("ч"):
        seconds = number * 3600
    else:
        seconds = number * 60
    if seconds > 24 * 3600:
        return "Слишком долгий таймер. Максимум - 24 часа."
    if seconds < 60:
        label = "%d сек" % seconds
    elif seconds < 3600:
        label = "%d мин" % (seconds // 60)
    else:
        label = "%d ч" % (seconds // 3600)
    tail = re.sub(r"^(пожалуйста|плиз|пж)\b\s*", "", tail)
    tail = re.sub(r"\b(пожалуйста|плиз|пж)$", "", tail).strip(" .,!?:;-")
    _start_timer(seconds, label, tail)
    if tail:
        return "Напомню через %s: %s." % (label, tail)
    return "Таймер на %s поставлен." % label


def _pc_load_command(low):
    triggers = (
        "нагрузк",
        "загрузк",
        "проверь пк",
        "проверь компьютер",
        "проверь систему",
        "состояние пк",
        "состояние компьютера",
        "сколько памяти",
        "свободная память",
        "оперативная память",
        "загрузка процессора",
        "что с компьютером",
    )
    if not any(word in low for word in triggers):
        return None
    if any(word in low for word in ("найди", "поищи", "загугли", "погугли")):
        return None
    if any(word in low for word in ("открой", "запусти")):
        return None
    try:
        import psutil

        cpu = psutil.cpu_percent(interval=0.35)
        memory = psutil.virtual_memory()
        free_gb = memory.available / (1024 ** 3)
        return (
            "Процессор загружен на %d%%, память - на %d%% "
            "(свободно %.1f ГБ)." % (cpu, memory.percent, free_gb)
        )
    except Exception:
        return "Не удалось получить данные о нагрузке ПК."


def _volume_command(low):
    if not any(word in low for word in ("громк", "звук", "мьют", "mute")):
        return None
    match = re.search(
        r"(?:громкость|звук)\s*(?:на\s*)?(\d{1,3})\s*%?", low
    )
    if match:
        percent = max(0, min(100, int(match.group(1))))
        if _set_volume_percent(percent):
            return "Громкость: %d%%." % percent
        return "Не удалось изменить громкость."
    if re.search(
        r"(выключи|отключи|убери)\s+(звук|громкость)|без звука|мьют|mute",
        low,
    ):
        _set_mute(True)
        return "Звук выключен."
    if re.search(
        r"(включи|верни)\s+(звук|громкость)|размьють|unmute", low
    ):
        _set_mute(False)
        return "Звук включён."
    if re.search(r"\b(громче|погромче)\b", low) or (
        re.search(r"(прибавь|увеличь|добавь|сделай)", low)
        and "громкость" in low
    ):
        _change_volume(10)
        return "Сделала громче."
    if re.search(r"\b(тише|потише)\b", low) or (
        re.search(r"(убавь|уменьши|сбавь|сделай)", low)
        and "громкость" in low
    ):
        _change_volume(-10)
        return "Сделала тише."
    current = _get_volume_percent()
    if current is not None:
        return "Сейчас громкость %d%%." % current
    return None


def handle_new_features_command(user_text):
    low = _normalize_text(user_text)
    if not low:
        return None
    answer = _clipboard_command(low)
    if answer is not None:
        return answer
    answer = _timer_command(low)
    if answer is not None:
        return answer
    answer = _pc_load_command(low)
    if answer is not None:
        return answer
    answer = _volume_command(low)
    if answer is not None:
        return answer
    return None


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

avatar = tkinter.Canvas(
    header, width=58, height=58, bg=BG, highlightthickness=0
)
avatar.pack(side="left", padx=(0, 12))
avatar.create_oval(3, 3, 55, 55, fill="#2a1f44", outline=ACCENT, width=2)
avatar.create_text(29, 30, text="K", fill=TEXT, font=(FONT, 20, "bold"))

title_wrap = tkinter.Frame(header, bg=BG)
title_wrap.pack(side="left", fill="x", expand=True)
tkinter.Label(
    title_wrap,
    text="Катя 3.0",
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
status_dot = tkinter.Canvas(
    status_wrap, width=10, height=10, bg=BG, highlightthickness=0
)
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
    if brain.is_pro:
        pro_button.config(
            text="PRO АКТИВЕН",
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
    win.geometry("420x560")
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
        text="Прямой GigaChat API Сбера + нейроголос + офлайн-слух",
        bg=CARD,
        fg=MUTED,
        font=(FONT, 9),
    ).pack(anchor="w", padx=18, pady=(0, 12))

    benefits = (
        "• Прямой GigaChat API Сбера (GigaChat-2 / Pro)\n"
        "• Анализ скриншотов через GigaChat-2-Pro\n"
        "• Живой нейроголос Светлана (edge-tts)\n"
        "• Офлайн-слух Vosk без интернета\n"
        "• Поддержка развития проекта"
    )
    tkinter.Label(
        card,
        text=benefits,
        bg=CARD,
        fg=TEXT,
        font=(FONT, 10),
        justify="left",
    ).pack(anchor="w", padx=18, pady=(0, 10))

    lava_url = "https://lava.top"
    link_row = tkinter.Frame(card, bg=CARD)
    link_row.pack(fill="x", padx=18, pady=(0, 10))

    def _copy_lava_link():
        if set_clipboard_safe(lava_url):
            hint.config(text="Ссылка на Pro скопирована.", fg=GREEN)
        else:
            try:
                win.clipboard_clear()
                win.clipboard_append(lava_url)
                hint.config(text="Ссылка на Pro скопирована.", fg=GREEN)
            except Exception:
                hint.config(text="Не удалось скопировать ссылку.", fg="#fda4af")

    make_button(
        link_row,
        "Купить Pro (Lava.top)",
        lambda: webbrowser.open(lava_url),
        CYAN,
        DARK_TEXT,
        CYAN_HOVER,
        font=(FONT, 8, "bold"),
        padx=10,
        pady=8,
    ).pack(side="left", fill="x", expand=True, padx=(0, 6))
    make_button(
        link_row,
        "Скопировать ссылку",
        _copy_lava_link,
        "#2b1055",
        "#e9d5ff",
        "#3b1a70",
        font=(FONT, 8, "bold"),
        padx=10,
        pady=8,
    ).pack(side="left", fill="x", expand=True, padx=(6, 0))

    tkinter.Label(
        card,
        text="Ключ активации / пароль Pro",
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
        show="•",
    )
    key_entry.pack(fill="x", padx=18, ipady=8, pady=(4, 6))

    def _paste_key(_event=None):
        try:
            value = win.clipboard_get()
        except Exception:
            return "break"
        if value:
            try:
                key_entry.delete("sel.first", "sel.last")
            except Exception:
                pass
            key_entry.insert(tkinter.INSERT, value.strip())
        return "break"

    def _key_menu(event):
        menu = tkinter.Menu(win, tearoff=0)
        menu.add_command(label="Вставить", command=_paste_key)
        menu.add_command(label="Копировать", command=lambda: (win.clipboard_clear(), win.clipboard_append(key_entry.selection_get())))
        menu.add_command(label="Выделить всё", command=lambda: key_entry.select_range(0, tkinter.END))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    key_entry.bind("<Control-v>", _paste_key)
    key_entry.bind("<Control-V>", _paste_key)
    key_entry.bind("<Shift-Insert>", _paste_key)
    key_entry.bind("<Button-3>", _key_menu)

    hint = tkinter.Label(card, text="", bg=CARD, fg=YELLOW, font=(FONT, 9))
    hint.pack(anchor="w", padx=18)

    def activate():
        entered = key_entry.get().strip()
        if not entered:
            hint.config(text="Введите пароль доступа.", fg="#fda4af")
            return

        hint.config(text="Проверяю пароль...", fg=YELLOW)
        try:
            activate_button.config(state="disabled")
        except Exception:
            pass

        def worker():
            ok = brain.set_pro(True, entered)

            def finish():
                try:
                    activate_button.config(state="normal")
                except Exception:
                    pass
                if not ok:
                    hint.config(
                        text=brain.last_error or "Неверный пароль доступа.",
                        fg="#fda4af",
                    )
                    return

                # Сохраняем пароль в зашифрованном виде с привязкой к HWID
                hwid = get_hwid()
                encrypted = encrypt_pro_password(entered, hwid)
                if not save_license(encrypted):
                    brain.set_pro(False)
                    hint.config(
                        text="Не удалось сохранить license.key.",
                        fg="#fda4af",
                    )
                    return

                global PRO_UNTIL
                PRO_UNTIL = "активен"
                update_pro_button()
                hint.config(
                    text="Готово! PRO АКТИВЕН.",
                    fg=GREEN,
                )
                threading.Thread(
                    target=brain.warm_up, daemon=True
                ).start()
                win.after(1200, win.destroy)

            try:
                win.after(0, finish)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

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
    """Заглушка обращения к серверу поддержки — в этой версии сервер не используется."""
    raise RuntimeError("support server is not available")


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

    win = tkinter.Toplevel(window)
    _support_window = win
    win.title("Поддержка")
    win.configure(bg=BG)
    win.geometry("400x320")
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
        text="Напишите разработчику Кати в Telegram",
        bg=CARD,
        fg=MUTED,
        font=(FONT, 9),
    ).pack(anchor="w", padx=12, pady=(0, 10))

    body = tkinter.Frame(
        win,
        bg=CARD,
        highlightbackground=BORDER,
        highlightthickness=1,
        bd=0,
    )
    body.pack(fill="both", expand=True, padx=12, pady=(0, 8))

    tkinter.Label(
        body,
        text=(
            "Прямой канал поддержки: Telegram.\n\n"
            "Нажмите кнопку ниже — откроется чат с разработчиком."
        ),
        bg=CARD,
        fg=TEXT,
        font=(FONT, 10),
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=14, pady=(14, 8))

    def open_telegram():
        webbrowser.open("https://t.me")

    contact_button = make_button(
        body,
        "Открыть Telegram",
        open_telegram,
        CYAN,
        DARK_TEXT,
        CYAN_HOVER,
        font=(FONT, 9, "bold"),
        padx=14,
        pady=8,
    )
    contact_button.pack(fill="x", padx=14, pady=(0, 14))

    def close_window():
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
# chat_card.pack() вызывается ниже, после нижних кнопок,
# чтобы кнопки не обрезались при маленькой высоте окна.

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

chat_box.tag_configure(
    "you_meta", foreground=CYAN, font=(FONT, 8, "bold"), spacing1=8
)
chat_box.tag_configure(
    "katya_meta", foreground=PINK, font=(FONT, 8, "bold"), spacing1=8
)
chat_box.tag_configure(
    "system_meta", foreground=MUTED, font=(FONT, 8, "bold"), spacing1=8
)
chat_box.tag_configure(
    "you", foreground=TEXT, font=(FONT, 10), lmargin1=2, lmargin2=2
)
chat_box.tag_configure(
    "katya",
    foreground="#f3e8ff",
    font=(FONT, 10),
    lmargin1=2,
    lmargin2=2,
)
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
    time.sleep(0.08)
    return True


def restore_window_after_screenshot():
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
    chat_box.insert(
        tkinter.END, "%s  %s\n" % (sender.upper(), stamp), meta_tag
    )
    chat_box.insert(tkinter.END, "%s\n\n" % text, body_tag)
    chat_box.config(state="disabled")
    chat_box.see(tkinter.END)


def add_message(sender, text):
    ui_queue.put(("chat", sender, text))


def say_text(text, wait=False, quality=False):
    if not wait:
        ui_queue.put(("say", text, quality))
        return
    done = threading.Event()
    speech_queue.put((text, done, quality))
    done.wait(timeout=60)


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
            music_label.config(
                text="Добавь MP3 или WAV в папку music рядом с программой"
            )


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
    has_music_word = any(
        word in low for word in ("музык", "песн", "трек", "композиц")
    )
    standalone = (
        "играй", "плей", "вруби", "пауза", "стоп", "дальше",
        "следующая", "следующий", "предыдущая", "предыдущий",
        "назад", "продолжи", "продолжай",
    )
    if not has_music_word and low not in standalone:
        return None

    if any(
        word in low
        for word in ("выключ", "стоп", "останов", "хватит", "тише")
    ):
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

    if any(
        word in low
        for word in (
            "включ", "играй", "вруби", "плей", "поставь",
            "запусти", "хочу", "продолж",
        )
    ):
        return start_music()

    return (
        "Могу включить музыку из папки music рядом с программой. "
        "Скажи: \"включи музыку\"."
    )


def _normalize_text(text):
    return re.sub(
        r"\s+", " ", (text or "").strip().lower().replace("ё", "е")
    )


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
    low = re.sub(
        r"^(пожалуйста|плиз|пж|катя|катюша|катенька|катерина)\s+",
        "",
        low,
    )
    low = re.sub(
        r"^(открой|открыть|открывай|запусти|запустить|запускай|"
        r"включи|включить|стартуй|загрузи|вруби)\s+",
        "",
        low,
    )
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
    tokens = [
        t for t in re.split(r"[^0-9a-zа-я]+", q) if len(t) >= 3
    ]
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
    tokens = [
        t for t in re.split(r"[^0-9a-zа-я]+", low) if len(t) >= 3
    ]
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

    if re.search(
        r"\b(котор(ый|ое) час|сколько времени|текущее время|время сейчас)\b",
        low,
    ):
        return "Сейчас %s." % time.strftime("%H:%M")

    if re.search(
        r"\b(какая версия|версия кати|что нового|версия программы)\b",
        low,
    ):
        return (
            "Катя 3.0: прямой GigaChat API, нейроголос, офлайн-слух, "
            "буфер обмена, таймеры и проверка нагрузки ПК."
        )

    if re.search(
        r"\b(какое сегодня число|какая сегодня дата|какой сегодня день|"
        r"сегодняшняя дата)\b",
        low,
    ):
        months = (
            "января", "февраля", "марта", "апреля", "мая", "июня",
            "июля", "августа", "сентября", "октября", "ноября", "декабря",
        )
        now = datetime.datetime.now()
        return "Сегодня %d %s %d года." % (
            now.day, months[now.month - 1], now.year,
        )

    if re.match(
        r"^(найди|поищи|загугли|погугли|search)\s+"
        r"в\s+(?:интернете|сети)\s*$",
        low,
    ):
        return "Что именно найти в интернете?"

    search_match = re.match(
        r"^(найди|поищи|загугли|погугли|search)"
        r"(?:\s+в\s+(?:интернете|сети))?\s+(.+)$",
        low,
    )
    if search_match:
        query = search_match.group(2).strip(" .,!?:;-—")
        if query:
            webbrowser.open(
                "https://www.google.com/search?q="
                + urllib.parse.quote(query)
            )
            return "Ищу в интернете: %s." % query

    open_match = re.match(
        r"^(открой|открыть|открывай|запусти|запустить|запускай|"
        r"включи|включить|стартуй|загрузи|вруби)\s+(.+)$",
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

        return (
            "Не нашла программу «%s». Попробуй сказать по-другому." % target
        )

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


# ---------- Штурман ----------
def _navigator_loop():
    """Отдельный фоновый поток: PRO -> локальная katya-navigator:q4, Free -> Ollama."""
    global _last_navigator_tip, _last_navigator_at, last_nav_phrase
    shot_path = os.path.join(tempfile.gettempdir(), "katya_navigator.jpg")
    while not navigator_stop.is_set():
        if not navigator_enabled:
            try:
                eye.reset_motion()
            except Exception:
                pass
            brain.reset_navigator_motion()
            navigator_stop.wait(0.5)
            continue
        try:
            if brain.navigator_local:
                # PRO: кадр 768x432 в памяти, /api/generate, keep_alive=30m,
                # num_predict=40, temperature=0.2, замер скорости в мс.
                hide_window_for_screenshot()
                try:
                    tip = (brain.ask_navigator() or "").strip()
                finally:
                    restore_window_after_screenshot()
                if not tip:
                    navigator_stop.wait(0.6)
                    continue
                ui_queue.put(
                    ("status", "штурман %d мс" % brain.navigator_last_ms, GREEN, True)
                )
            else:
                if brain.is_pro:
                    # Лёгкий резервный режим (слабый ноутбук): без облака и тяжёлого vision.
                    ui_queue.put(("status", "штурман: резервный режим", YELLOW))
                    navigator_stop.wait(3.0)
                    continue
                # 1) Один сжатый скриншот (512px, JPEG 50%).
                hide_window_for_screenshot()
                try:
                    eye.take_screenshot_fast(shot_path)
                finally:
                    restore_window_after_screenshot()

                # 2) Если кадр почти не изменился — не шлём лишний запрос.
                try:
                    changed = eye.has_major_change(shot_path, threshold=6.0)
                except Exception:
                    changed = True
                if not changed:
                    navigator_stop.wait(0.8)
                    continue

                # 3) Ждём ответ (без новых снимков в это время).
                tip = (brain.check_fight(shot_path) or "").strip()

            normalized = tip.strip().lower().replace("ё", "е")
            last_norm = (last_nav_phrase or "").strip().lower().replace("ё", "е")
            if (
                tip
                and tip not in ("СПРОСИ_ИГРУ", "ВСЁ_ОК", "ВСЕ_ОК", "ПАУЗА")
                and normalized != last_norm
            ):
                add_message("Катя", tip)
                say_text(tip)
                # 4) Ждём окончания озвучки, потом пауза перед следующим кадром.
                while IS_SPEAKING or _speaking.is_set():
                    if navigator_stop.is_set() or not navigator_enabled:
                        break
                    time.sleep(0.1)
                last_nav_phrase = tip
                _last_navigator_tip = tip
                _last_navigator_at = time.time()
                navigator_stop.wait(1.5)
                continue
            # Пауза/нет ответа/повтор — короткая пауза и следующий цикл.
            navigator_stop.wait(0.8)
        except Exception as error:
            add_message("Система", "Штурман: %s" % error)
            navigator_stop.wait(1.0)
        finally:
            try:
                if os.path.exists(shot_path):
                    os.remove(shot_path)
            except Exception:
                pass


def toggle_navigator(force=None):
    """Включает/выключает штурман. Возвращает новое состояние (bool)."""
    global navigator_enabled, navigator_thread

    if force is not None:
        new_state = bool(force)
    else:
        new_state = not navigator_enabled

    if new_state == navigator_enabled:
        return navigator_enabled

    navigator_enabled = new_state

    if navigator_enabled:
        if navigator_thread is None or not navigator_thread.is_alive():
            navigator_stop.clear()
            navigator_thread = threading.Thread(
                target=_navigator_loop, daemon=True
            )
            navigator_thread.start()
    else:
        navigator_stop.set()

    return navigator_enabled


def handle_navigator_command(user_text):
    low = _normalize_text(user_text)
    if "штурман" not in low:
        return None

    stop_words = ("выключ", "останов", "отключ", "выруби", "хватит", "стоп")
    start_words = ("включ", "запуст", "вруби", "активир", "старт")

    if any(w in low for w in stop_words):
        if toggle_navigator(force=False):
            return "Штурман выключен."
        return "Штурман и так выключен."

    if any(w in low for w in start_words):
        if toggle_navigator(force=True):
            return "Штурман включён. Смотрю на экран и подсказываю."
        return "Штурман уже работает."

    # Просто «штурман» без глагола — подсказка.
    return (
        "Скажи «включи штурман» или «выключи штурман». "
        "Сейчас штурман %s."
        % ("включён" if navigator_enabled else "выключен")
    )


def extract_wake_command(text):
    """Старая мягкая функция — оставлена для совместимости."""
    raw = (text or "").strip()
    low = raw.lower().replace("ё", "е")
    match = re.search(
        r"\bкат(я|ю|е|ь|ей|юша|юши|юше|юшу|юш|"
        r"енька|еньки|еньке|еньку|еньк|ерина|ерины|ерине|ерину|ерин)\b",
        low,
    )
    if not match:
        return None
    command = (raw[:match.start()] + " " + raw[match.end():]).strip(
        " ,.!?:;-—"
    )
    command = re.sub(
        r"^(слушай|эй|алло|привет)\b[\s,!.:-]*",
        "",
        command,
        flags=re.IGNORECASE,
    ).strip(" ,.!?:;-—")
    return command


# --- Нечёткое распознавание имени «Катя», как у Алисы ---
_NAME_VARIANTS = (
    "катя", "катю", "кате", "катюша", "катюши", "катюше",
    "катенька", "катеньки", "катерина", "катерины", "катерине",
    "катяй", "като", "хатя", "кать",
)


def _find_name_in_phrase(phrase):
    """
    Возвращает (word, start, end) первого слова, похожего на имя «Катя»,
    или None. difflib с порогом 0.75 — как в задании.
    """
    low = (phrase or "").lower().replace("ё", "е")
    for m in re.finditer(r"[a-zа-я]+", low):
        word = m.group()
        if word in _NAME_VARIANTS:
            return word, m.start(), m.end()
        close = difflib.get_close_matches(
            word, _NAME_VARIANTS, n=1, cutoff=0.75
        )
        if close:
            return word, m.start(), m.end()
    return None


def extract_command_excluding_name(phrase, start, end):
    """Убирает найденное имя из фразы и возвращает оставшуюся команду."""
    before = (phrase or "")[:start].strip()
    after = (phrase or "")[end:].strip()
    command = (before + " " + after).strip(" ,.!?:;-—")
    command = re.sub(
        r"^(слушай|эй|алло|привет)\b[\s,!.:-]*",
        "",
        command,
        flags=re.IGNORECASE,
    ).strip(" ,.!?:;-—")
    return command


# --- Быстрый фильтр приветствий ---
_GREETING_PREFIXES = (
    "привет", "приветик", "ку", "хай", "ты тут", "как дела",
    "здравствуй", "добрый день", "добрый вечер", "доброе утро",
    "здарова", "здорово", "hello", "hi",
)


def _is_greeting(low):
    if not low:
        return False
    for prefix in _GREETING_PREFIXES:
        if low == prefix:
            return True
        if low.startswith(prefix + " ") or low.startswith(prefix + ","):
            return True
    return False


def process_command(user_text, from_voice=False):
    try:
        _process_command_inner(user_text, from_voice=from_voice)
    except Exception as error:
        err = str(error).strip() or "неизвестная ошибка"
        add_message("Катя", "Упс, что-то пошло не так (%s). Попробуй ещё раз." % err[:120])
        try:
            say_text("Упс, что-то пошло не так. Попробуй ещё раз.")
        except Exception:
            pass


def _process_command_inner(user_text, from_voice=False):
    add_message("Ты", user_text)
    low = _normalize_text(user_text)

    # Быстрый фильтр приветствий — сразу в чат, минуя поиск программ.
    if _is_greeting(low):
        answer = brain.chat_only(user_text)
        add_message("Катя", answer)
        say_text(answer)
        return

    nav_answer = handle_navigator_command(user_text)
    if nav_answer is not None:
        add_message("Катя", nav_answer)
        say_text(nav_answer)
        return

    music_answer = handle_music_command(user_text)
    if music_answer is not None:
        add_message("Катя", music_answer)
        if not music.opened:
            say_text(music_answer)
        return

    feature_answer = handle_new_features_command(user_text)
    if feature_answer is not None:
        if isinstance(feature_answer, dict):
            msg = feature_answer.get("text") or ""
            speak = feature_answer.get("speak") or msg
            copy_text = feature_answer.get("copy")
            add_message("Катя", msg)
            # Показываем быстрые действия в виде подсказки (кнопка копирования ответа).
            if copy_text:
                ui_queue.put(("show_copy", copy_text))
            if speak:
                say_text(speak)
        else:
            add_message("Катя", feature_answer)
            say_text(feature_answer)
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
    threading.Thread(
        target=process_command, args=(value,), daemon=True
    ).start()


def start_katya():
    add_message("Система", "Смотрю на экран и думаю...")
    shot_path = None
    try:
        if not brain.is_pro:
            # PRO работает с кадром в памяти (768x432, JPEG 65), без файлов.
            shot_path = os.path.join(tempfile.gettempdir(), "katya_eye.jpg")
            safe_take_screenshot(shot_path)
        answer = brain.check_fight(shot_path)
        add_message("Катя", answer)
        if answer and answer not in ("СПРОСИ_ИГРУ", "ВСЁ_ОК", "ВСЕ_ОК"):
            say_text(answer)
        elif answer == "СПРОСИ_ИГРУ":
            add_message("Система", "Не поняла игру. Скажи название.")
    except Exception as error:
        add_message("Система", "Ошибка скриншота: %s" % error)
    finally:
        try:
            if shot_path and os.path.exists(shot_path):
                os.remove(shot_path)
        except Exception:
            pass


# --- UI: поле ввода и кнопки ---
input_card = tkinter.Frame(
    window,
    bg=CARD,
    highlightbackground=BORDER,
    highlightthickness=1,
    bd=0,
)
input_card.pack(fill="x", padx=18, pady=(0, 10))

entry_box = tkinter.Entry(
    input_card,
    bg=CARD_2,
    fg=TEXT,
    insertbackground=TEXT,
    font=(FONT, 11),
    relief="flat",
    bd=0,
)
entry_box.pack(
    side="left", fill="x", expand=True, padx=(12, 8), pady=10, ipady=6
)
entry_box.bind("<Return>", send_text)

send_button = make_button(
    input_card,
    "Отправить",
    send_text,
    ACCENT,
    "white",
    ACCENT_HOVER,
    font=(FONT, 9, "bold"),
    padx=14,
    pady=8,
)
send_button.pack(side="right", padx=(0, 10))

# --- Музыкальный блок ---
music_card = tkinter.Frame(
    window,
    bg=CARD,
    highlightbackground=BORDER,
    highlightthickness=1,
    bd=0,
)
music_card.pack(fill="x", padx=18, pady=(0, 10))

music_title = tkinter.Frame(music_card, bg=CARD)
music_title.pack(fill="x", padx=14, pady=(10, 2))
tkinter.Label(
    music_title,
    text="Музыка",
    bg=CARD,
    fg=TEXT,
    font=(FONT, 10, "bold"),
).pack(side="left")
music_status = tkinter.Label(
    music_title,
    text="локально",
    bg=CARD,
    fg=MUTED,
    font=(FONT, 8),
)
music_status.pack(side="right")

music_label = tkinter.Label(
    music_card,
    text="Добавь MP3 или WAV в папку music рядом с программой",
    bg=CARD,
    fg=MUTED,
    font=(FONT, 9),
    anchor="w",
)
music_label.pack(fill="x", padx=14, pady=(0, 8))

music_buttons = tkinter.Frame(music_card, bg=CARD)
music_buttons.pack(fill="x", padx=14, pady=(0, 10))

music_prev_button = make_button(
    music_buttons,
    "⏮",
    music_prev_track,
    CARD_2,
    TEXT,
    "#223049",
    font=(FONT, 11, "bold"),
    padx=10,
    pady=6,
)
music_prev_button.pack(side="left", padx=(0, 6))

music_toggle_button = make_button(
    music_buttons,
    "Играть",
    music_play_pause,
    CYAN,
    DARK_TEXT,
    CYAN_HOVER,
    font=(FONT, 9, "bold"),
    padx=14,
    pady=6,
)
music_toggle_button.pack(side="left", padx=(0, 6))

music_next_button = make_button(
    music_buttons,
    "⏭",
    music_next_track,
    CARD_2,
    TEXT,
    "#223049",
    font=(FONT, 11, "bold"),
    padx=10,
    pady=6,
)
music_next_button.pack(side="left", padx=(0, 6))

music_stop_button = make_button(
    music_buttons,
    "Стоп",
    music_stop,
    "#2a1b1f",
    "#fda4af",
    "#3a242a",
    font=(FONT, 9, "bold"),
    padx=12,
    pady=6,
)
music_stop_button.pack(side="right")

# --- Рекламная демо-фраза для записи Shorts ---
AD_DEMO_TEXT = (
    "Привет! Я Катя — голосовой помощник на компьютере. "
    "Открываю программы, включаю музыку и вижу экран. "
    "Просто скажи — и я всё сделаю. Катя 3.0."
)


def play_ad_demo():
    say_text(AD_DEMO_TEXT, quality=True)
    add_message("Реклама", "Демо-фраза озвучивается. Нажми кнопку ещё раз, чтобы повторить.")


ad_card = tkinter.Frame(window, bg=BG)
ad_card.pack(fill="x", padx=18, pady=(0, 10))

ad_button = make_button(
    ad_card,
    "Озвучить рекламу (Shorts)",
    play_ad_demo,
    PINK,
    DARK_TEXT,
    PINK_HOVER,
    font=(FONT, 10, "bold"),
    padx=14,
    pady=11,
)
ad_button.pack(fill="x")

ad_hint = tkinter.Label(
    ad_card,
    text="живой голос Светланы · нажми ещё раз, чтобы повторить",
    bg=BG,
    fg=MUTED,
    font=(FONT, 8),
)
ad_hint.pack(anchor="center", pady=(5, 0))

# Готовим рекламную фразу заранее, чтобы запись Shorts шла без задержек.
mouth.precache(AD_DEMO_TEXT)

# --- Нижние кнопки ---
bottom_card = tkinter.Frame(window, bg=BG)
bottom_card.pack(fill="x", padx=18, pady=(0, 12))

chat_card.pack(fill="both", expand=True, padx=18, pady=(0, 10))

screenshot_button = make_button(
    bottom_card,
    "Смотреть экран",
    lambda: threading.Thread(target=start_katya, daemon=True).start(),
    PINK,
    DARK_TEXT,
    PINK_HOVER,
    font=(FONT, 9, "bold"),
    padx=14,
    pady=10,
)
screenshot_button.pack(side="left", fill="x", expand=True, padx=(0, 6))

listen_button = make_button(
    bottom_card,
    "Слух «Катя»: ВКЛ",
    lambda: toggle_listen(),
    CYAN,
    DARK_TEXT,
    CYAN_HOVER,
    font=(FONT, 9, "bold"),
    padx=14,
    pady=10,
)
listen_button.pack(side="left", fill="x", expand=True, padx=(6, 6))

topmost_button = make_button(
    bottom_card,
    "Поверх окон: ВКЛ",
    toggle_topmost,
    CYAN,
    DARK_TEXT,
    CYAN_HOVER,
    font=(FONT, 9, "bold"),
    padx=14,
    pady=10,
)
topmost_button.pack(side="left", fill="x", expand=True, padx=(6, 0))


def toggle_listen():
    global auto_listen_enabled
    auto_listen_enabled = not auto_listen_enabled
    if auto_listen_enabled:
        listen_button.config(
            text="Слух «Катя»: ВКЛ",
            bg=CYAN,
            fg=DARK_TEXT,
            activebackground=CYAN_HOVER,
        )
        set_status("на связи", GREEN)
    else:
        listen_button.config(
            text="Слух «Катя»: ВЫКЛ",
            bg="#2a1b1f",
            fg="#fda4af",
            activebackground="#3a242a",
        )
        set_status("пауза", YELLOW)


# --- Локальная модель wake word «Катя» ---
wake_detector = None
_wake_detector_tried = False


def _get_wake_detector():
    """Лениво загружает обученную модель из katya_wakeword/models/."""
    global wake_detector, _wake_detector_tried
    if _wake_detector_tried:
        return wake_detector
    _wake_detector_tried = True
    try:
        from katya_wakeword.katya_detector import KatyaWakeWordDetector
        wake_detector = KatyaWakeWordDetector(threshold=0.95)
        add_message("Система", "Wake word «Катя»: локальная модель активна")
    except Exception:
        wake_detector = None
    return wake_detector


def _wait_for_wake_word(detector):
    """Ждёт имя «Катя» в потоке микрофона VoiceEar (без второго микрофона).

    Требует два подтверждения подряд с интервалом 0.3 с, чтобы не реагировать
    на случайный шум. Возвращает False, если Катя заговорила/выключили слух.
    """
    import numpy as np
    win = int(round(1.2 * 16000))
    buf = np.zeros(win, dtype=np.float32)
    last_check = 0.0
    first_hit = 0.0
    while True:
        if IS_SPEAKING or (not auto_listen_enabled) or _speaking.is_set():
            return False
        if ear._paused.is_set():
            time.sleep(0.1)
            continue
        chunk = ear._read_chunk()
        if chunk is None:
            time.sleep(0.05)
            continue
        samples = np.frombuffer(chunk, dtype="<i2").astype(np.float32) / 32768.0
        if len(samples) >= win:
            buf[:] = samples[-win:]
        else:
            buf[:-len(samples)] = buf[len(samples):]
            buf[-len(samples):] = samples
        now = time.time()
        if now - last_check < 0.2:
            continue
        last_check = now
        try:
            hit = detector.is_wake_word(buf.copy())
        except Exception:
            hit = False
        if hit:
            if first_hit == 0.0:
                first_hit = now
            elif now - first_hit >= 0.3:
                return True
        else:
            first_hit = 0.0


def _voice_loop():
    """Фоновый слух: wake word «Катя» по обученной модели + команда через Vosk."""
    global IS_SPEAKING
    detector = _get_wake_detector()
    while True:
        try:
            if IS_SPEAKING or (not auto_listen_enabled) or _speaking.is_set():
                time.sleep(0.1)
                continue
            if detector is not None:
                if not _wait_for_wake_word(detector):
                    continue
                if IS_SPEAKING or (not auto_listen_enabled) or _speaking.is_set():
                    continue
                text = ear.listen(seconds=5, phrase_time_limit=6)
                if auto_listen_enabled and not IS_SPEAKING:
                    ui_queue.put(("voice", text or "Катя"))
            else:
                # Резервный режим, если модель не обучена.
                text = ear.listen()
                if text and auto_listen_enabled and not IS_SPEAKING:
                    ui_queue.put(("voice", text))
        except Exception:
            time.sleep(0.5)


threading.Thread(target=_voice_loop, daemon=True).start()


def _ui_pump():
    try:
        while True:
            item = ui_queue.get_nowait()
            kind = item[0]
            if kind == "chat":
                _add_message_ui(item[1], item[2])
            elif kind == "say":
                quality = bool(item[2]) if len(item) > 2 else False
                speech_queue.put((item[1], None, quality))
            elif kind == "voice":
                threading.Thread(
                    target=process_command,
                    args=(item[1], True),
                    daemon=True,
                ).start()
            elif kind == "status":
                try:
                    set_status(str(item[1]), item[2] if len(item) > 2 else GREEN)
                    if len(item) > 3 and item[3]:
                        window.after(
                            2000,
                            lambda: set_status(
                                "на связи" if auto_listen_enabled else "пауза",
                                GREEN if auto_listen_enabled else YELLOW,
                            ),
                        )
                except Exception:
                    pass
            elif kind == "music_ui":
                update_music_ui()
            elif kind == "show_copy":
                try:
                    set_clipboard_safe(str(item[1] or ""))
                    set_status("скопировано", GREEN)
                    window.after(1500, lambda: set_status("на связи" if auto_listen_enabled else "пауза", GREEN if auto_listen_enabled else YELLOW))
                except Exception:
                    pass
    except queue.Empty:
        pass
    try:
        window.after(120, _ui_pump)
    except Exception:
        pass


window.after(100, _ui_pump)

if __name__ == "__main__":
    if not maybe_show_eula():
        window.destroy()
    else:
        update_pro_button()
        update_topmost_button()
        window.mainloop()