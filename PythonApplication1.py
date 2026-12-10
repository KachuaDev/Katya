# -*- coding: cp1251 -*-
import datetime
import email.utils
import hashlib
import os
import queue
import sys
import tempfile
import threading
import time
import tkinter
import urllib.request
import webbrowser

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
PRO_UNTIL = license_expiry()
brain.set_pro(PRO_UNTIL is not None, read_license_key())
ear = VoiceEar()
mouth = VoiceMouth()
launcher = AppLauncher(scan_now=False)
music = MusicPlayer(BASE_DIR, scan_now=False)

ui_queue = queue.Queue()
speech_queue = queue.Queue()


def _speech_worker():
    while True:
        text = speech_queue.get()
        if text is None:
            return
        try:
            mouth.say(text)
        except Exception:
            pass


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
        brain.warm_up()
    except Exception:
        pass


threading.Thread(target=_warm_up, daemon=True).start()

window = tkinter.Tk()
window.title("Катя 2.12")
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


def say_text(text):
    ui_queue.put(("say", text))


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


def process_command(user_text):
    add_message("Ты", user_text)

    music_answer = handle_music_command(user_text)
    if music_answer is not None:
        add_message("Катя", music_answer)
        if not music.opened:
            say_text(music_answer)
        return

    apps_names = list(launcher.found_apps.keys())
    decision = brain.decide_action(user_text, apps_names)

    if decision != "CHAT" and launcher.run_by_name(decision):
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
        eye.take_screenshot(shot_path)
    except Exception:
        shot_path = os.path.join(tempfile.gettempdir(), "eye_test.jpg")
    answer = brain.check_fight(shot_path)
    add_message("Катя", answer)
    say_text(answer)


def talk_katya():
    add_message("Система", "Слушаю микрофон...")
    question = ear.listen()
    if question:
        process_command(question)
    else:
        add_message("Катя", "Не расслышала, попробуй ещё раз.")


def watch_music():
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
    text="Enter - отправить  |  музыка из папки music",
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
entry_box.focus_set()
window.mainloop()
