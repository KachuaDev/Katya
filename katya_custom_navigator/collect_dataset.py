# -*- coding: utf-8 -*-
"""Сборщик умного датасета «скриншот + тактическая команда» по горячей клавише F9.

Рабочий процесс:
  1. F9 -> снимок экрана (mss), короткий звуковой сигнал (микро-пауза).
  2. Комментарий идеального штурмана: голосом через локальный faster-whisper
     или быстрым вводом в поле (Enter).
  3. Пара сохраняется в dataset/images/*.jpg и dataset/train.jsonl
     в формате диалогов VLM: user (<image> + вопрос) -> assistant (команда).
"""
import argparse
import io
import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import numpy as np

from config import (
    BASE_DIR,
    DARK_THEME,
    IMAGES_DIR,
    TRAIN_JSONL,
    append_jsonl,
    ensure_dirs,
    entry_to_jsonl,
    load_jsonl,
    make_entry,
    save_jsonl,
)


class Beep:
    """Короткий звуковой сигнал, не блокирующий GUI."""

    @staticmethod
    def play(freq=880, duration=0.08):
        def _run():
            try:
                import winsound
                winsound.Beep(freq, int(duration * 1000))
            except Exception:
                print("\a", end="", flush=True)

        threading.Thread(target=_run, daemon=True).start()


class ScreenCapture:
    """Быстрый снимок экрана через mss -> PIL -> JPEG в памяти/на диске."""

    def __init__(self, max_width=512, quality=65):
        self.max_width = int(max_width)
        self.quality = int(quality)

    def grab(self):
        import mss
        from PIL import Image

        with mss.mss() as sct:
            shot = sct.grab(sct.monitors[1])
            picture = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        try:
            w, h = picture.size
            if w > self.max_width:
                picture = picture.resize((self.max_width, max(1, int(h * self.max_width / w))), Image.LANCZOS)
            buf = io.BytesIO()
            picture.save(buf, format="JPEG", quality=self.quality, optimize=True)
            return buf.getvalue(), picture.size
        finally:
            try:
                picture.close()
            except Exception:
                pass

    def save(self, jpeg_bytes):
        ensure_dirs()
        name = "%d_%s.jpg" % (int(time.time() * 1000), os.urandom(3).hex())
        path = os.path.join(IMAGES_DIR, name)
        with open(path, "wb") as handle:
            handle.write(jpeg_bytes)
        return path


class VoiceCommentator:
    """Запись короткого голосового комментария + локальный faster-whisper."""

    def __init__(self, model_size="small", device="cpu", compute_type="int8", sample_rate=16000):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.sample_rate = sample_rate
        self._model = None
        self.last_error = ""

    @property
    def available(self):
        try:
            import faster_whisper  # noqa: F401
            import sounddevice  # noqa: F401
            return True
        except ImportError:
            return False

    def _load_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    def record_and_transcribe(self, seconds=3.5):
        """Пишет микрофон seconds секунд и возвращает распознанный текст."""
        import sounddevice as sd

        audio = sd.rec(
            int(seconds * self.sample_rate),
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
        )
        Beep.play(660, 0.06)
        sd.wait()
        Beep.play(990, 0.06)
        samples = audio.reshape(-1).astype(np.float32)
        if float(np.max(np.abs(samples))) < 0.01:
            return "", "Тишина — ничего не записалось"
        model = self._load_model()
        segments, _info = model.transcribe(
            samples,
            language="ru",
            beam_size=2,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        if not text:
            return "", "Речь не распознана"
        return text, ""


class DatasetStore:
    """Хранит пары и синхронизирует train.jsonl с файлами изображений."""

    def __init__(self, jsonl_path=TRAIN_JSONL, images_dir=IMAGES_DIR):
        self.jsonl_path = jsonl_path
        self.images_dir = images_dir
        ensure_dirs()

    def rows(self):
        return load_jsonl(self.jsonl_path)

    def count(self):
        return len(self.rows())

    def add(self, entry, jpeg_bytes=None):
        if not entry.command:
            raise ValueError("Пустая команда штурмана")
        if jpeg_bytes is not None and not os.path.exists(os.path.join(BASE_DIR, entry.image)):
            with open(os.path.join(BASE_DIR, entry.image), "wb") as handle:
                handle.write(jpeg_bytes)
        row = entry_to_jsonl(entry)
        append_jsonl(row, self.jsonl_path)
        return row

    def delete_last(self):
        rows = self.rows()
        if not rows:
            return False
        row = rows.pop()
        img = os.path.join(BASE_DIR, row.get("images", [""])[0]) if row.get("images") else ""
        if img and os.path.exists(img):
            os.remove(img)
        save_jsonl(rows, self.jsonl_path)
        return True

    def stats(self):
        rows = self.rows()
        voices = sum(1 for r in rows if r.get("source") == "whisper")
        return {"pairs": len(rows), "voice": voices, "keyboard": len(rows) - voices}


class CollectorApp(tk.Tk):
    """Тёмный GUI для сбора пар скриншот + команда."""

    def __init__(self, hotkey="f9", image_width=512, whisper_model="small", target=100):
        super().__init__()
        self.title("КАТЯ · Штурман Dataset Studio")
        self.geometry("760x680")
        self.minsize(680, 600)
        self.configure(bg=DARK_THEME["bg"])

        self.hotkey = hotkey.lower()
        self.target = int(target)
        self.capture = ScreenCapture(max_width=image_width)
        self.store = DatasetStore()
        self.commentator = VoiceCommentator(model_size=whisper_model)
        self._pending_image = None      # (path, jpeg_bytes)
        self._preview_photo = None
        self._source = "keyboard"
        self._busy = False

        self._build_ui()
        self._refresh()
        self._bind_hotkeys()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _card(self, parent, **kw):
        opts = {"bg": DARK_THEME["card"], "highlightbackground": DARK_THEME["line"],
                "highlightthickness": 1, "bd": 0}
        opts.update(kw)
        return tk.Frame(parent, **opts)

    def _button(self, parent, text, command, bg=None, fg=None, **kw):
        return tk.Button(
            parent, text=text, command=command,
            bg=bg or DARK_THEME["card2"], fg=fg or DARK_THEME["text"],
            activebackground=DARK_THEME["accent"], activeforeground="#ffffff",
            highlightthickness=0, relief="flat", cursor="hand2",
            font=("Segoe UI", 10, "bold"), padx=14, pady=9, **kw,
        )

    def _build_ui(self):
        t = DARK_THEME
        head = tk.Frame(self, bg=t["bg"])
        head.pack(fill="x", padx=18, pady=(16, 8))
        tk.Label(head, text="КАТЯ  ·  ШТУРМАН DATASET STUDIO", bg=t["bg"], fg=t["accent"],
                 font=("Segoe UI", 17, "bold")).pack(side="left")
        tk.Label(head, text="F9 → скриншот → команда → train.jsonl", bg=t["bg"], fg=t["muted"],
                 font=("Segoe UI", 10)).pack(side="right")

        # Статистика
        stat = self._card(self)
        stat.pack(fill="x", padx=18, pady=6)
        stat_inner = tk.Frame(stat, bg=t["card"])
        stat_inner.pack(fill="x", padx=16, pady=12)
        self.lbl_count = tk.Label(stat_inner, text="0 / 100", bg=t["card"], fg=t["green"],
                                  font=("Segoe UI", 22, "bold"))
        self.lbl_count.pack(side="left")
        self.lbl_sub = tk.Label(stat_inner, text="пар · цель 100", bg=t["card"], fg=t["muted"],
                                font=("Segoe UI", 10))
        self.lbl_sub.pack(side="left", padx=(10, 0), pady=(8, 0))
        self.status_var = tk.StringVar(value="Готово. Нажмите F9 во время игры.")
        tk.Label(stat_inner, textvariable=self.status_var, bg=t["card"], fg=t["amber"],
                 font=("Segoe UI", 10)).pack(side="right")

        # Превью кадра
        prev = self._card(self)
        prev.pack(fill="both", padx=18, pady=6)
        tk.Label(prev, text="ПОСЛЕДНИЙ КАДР", bg=t["card"], fg=t["muted"],
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=12, pady=(8, 4))
        self.preview = tk.Label(prev, bg=t["entry_bg"], text="Кадр появится после F9",
                                fg=t["muted"], font=("Segoe UI", 11))
        self.preview.pack(padx=12, pady=(0, 10), fill="both", expand=True)

        # Поле команды
        cmd = self._card(self)
        cmd.pack(fill="x", padx=18, pady=6)
        cmd_row = tk.Frame(cmd, bg=t["card"])
        cmd_row.pack(fill="x", padx=12, pady=10)
        self.entry = tk.Entry(cmd_row, bg=t["entry_bg"], fg=t["text"],
                              insertbackground=t["text"], relief="flat",
                              highlightbackground=t["line"], highlightthickness=1,
                              font=("Segoe UI", 12))
        self.entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self.save_pair())
        self._button(cmd_row, "Сохранить ↵", self.save_pair,
                     bg=t["accent"], fg="#ffffff").pack(side="right")

        btns = tk.Frame(cmd, bg=t["card"])
        btns.pack(fill="x", padx=12, pady=(0, 12))
        self._button(btns, "F9 · Снять кадр", self.capture_frame,
                     bg=t["green"], fg="#06140c").pack(side="left", padx=(0, 8))
        self._button(btns, "🎙 Голосовой комментарий", self.voice_comment).pack(side="left", padx=(0, 8))
        self._button(btns, "Удалить последнюю", self.delete_last,
                     fg=t["red"]).pack(side="left")

        # Список последних пар
        lst = self._card(self)
        lst.pack(fill="both", padx=18, pady=(6, 16), expand=True)
        tk.Label(lst, text="ПОСЛЕДНИЕ ПАРЫ", bg=t["card"], fg=t["muted"],
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=12, pady=(8, 4))
        self.listbox = tk.Listbox(
            lst, bg=t["entry_bg"], fg=t["text"], selectbackground=t["accent"],
            selectforeground="#ffffff", relief="flat", highlightthickness=0,
            font=("Consolas", 10), activestyle="none",
        )
        self.listbox.pack(fill="both", expand=True, padx=12, pady=(0, 10))

    def _bind_hotkeys(self):
        self.bind("<F9>", lambda _e: self.capture_frame())
        try:
            import keyboard
            keyboard.add_hotkey(self.hotkey, lambda: self.after(0, self.capture_frame))
            self.status_var.set("Глобальный F9 активен · нажмите во время игры")
        except Exception as error:
            self.status_var.set("F9 работает в окне (глобальный хук: %s)" % error)

    def _set_status(self, text, color=None):
        self.status_var.set(text)
        self.lbl_count.configure(fg=color or DARK_THEME["green"])

    def _refresh(self):
        stats = self.store.stats()
        self.lbl_count.configure(text="%d / %d" % (stats["pairs"], self.target))
        self.lbl_sub.configure(text="пар · голосом %d · вводом %d" % (stats["voice"], stats["keyboard"]))
        self.listbox.delete(0, tk.END)
        for row in reversed(self.store.rows()[-30:]):
            src = "🎙" if row.get("source") == "whisper" else "⌨"
            cmd = (row.get("messages") or [{}, {}, {}])[-1].get("content", "")
            img = (row.get("images") or [""])[0].split("/")[-1]
            self.listbox.insert(tk.END, "%s %s  |  %s" % (src, img[:20], cmd[:70]))

    def _show_preview(self, jpeg_bytes):
        from PIL import Image, ImageTk
        image = Image.open(io.BytesIO(jpeg_bytes))
        photo = ImageTk.PhotoImage(image)
        self._preview_photo = photo
        self.preview.configure(image=photo, text="")
        image.close()

    def capture_frame(self, auto_voice=True):
        """F9: один кадр + сигнал/микро-пауза + подготовка к вводу команды."""
        if self._busy:
            return
        self._busy = True
        try:
            Beep.play(760, 0.05)
            jpeg_bytes, size = self.capture.grab()
            path = self.capture.save(jpeg_bytes)
            self._pending_image = (path, jpeg_bytes)
            self._source = "keyboard"
            self.after(0, lambda: self._show_preview(jpeg_bytes))
            self._set_status("Кадр %dx%d сохранён · введите команду и нажмите Enter" % size,
                             DARK_THEME["accent"])
            if auto_voice and self.commentator.available:
                threading.Thread(target=self._voice_auto, daemon=True).start()
        except Exception as error:
            self.after(0, lambda: self._set_status("Ошибка снимка: %s" % error, DARK_THEME["red"]))
        finally:
            self._busy = False

    def _voice_auto(self):
        """Если faster-whisper установлен — сразу записывает 3.5 сек комментария."""
        try:
            text, err = self.commentator.record_and_transcribe(seconds=3.5)
            if text:
                self._source = "whisper"
                self.after(0, lambda: self.entry.delete(0, tk.END))
                self.after(0, lambda: self.entry.insert(0, text))
                self.after(0, lambda: self._set_status("Голос распознан · проверьте и нажмите Enter",
                                                       DARK_THEME["green"]))
            elif err:
                self.after(0, lambda: self._set_status(err + " · введите команду вручную",
                                                       DARK_THEME["amber"]))
        except Exception as error:
            self.after(0, lambda: self._set_status("Whisper: %s · введите вручную" % error,
                                                   DARK_THEME["amber"]))

    def voice_comment(self):
        """Кнопка: записать голосовой комментарий для уже снятого кадра."""
        if not self.commentator.available:
            messagebox.showwarning(
                "faster-whisper не установлен",
                "Для голосового комментария выполните:\n"
                "pip install faster-whisper\n\n"
                "Пока работает быстрый ввод с клавиатуры (F9 → команда → Enter).",
            )
            return
        if self._pending_image is None:
            self.capture_frame(auto_voice=False)
        threading.Thread(target=self._voice_auto, daemon=True).start()

    def save_pair(self):
        command = self.entry.get().strip()
        if not command:
            self._set_status("Сначала введите команду штурмана", DARK_THEME["amber"])
            return
        if self._pending_image is None:
            self._set_status("Сначала нажмите F9 и снимите кадр", DARK_THEME["amber"])
            return
        path, jpeg_bytes = self._pending_image
        try:
            entry = make_entry(path, command, source=self._source)
            self.store.add(entry, jpeg_bytes)
            self._pending_image = None
            self.entry.delete(0, tk.END)
            self._refresh()
            self._set_status("Сохранено: «%s»" % command[:60], DARK_THEME["green"])
            Beep.play(1040, 0.06)
        except Exception as error:
            self._set_status("Ошибка сохранения: %s" % error, DARK_THEME["red"])

    def delete_last(self):
        if self.store.delete_last():
            self._refresh()
            self._set_status("Последняя пара удалена", DARK_THEME["amber"])

    def _on_close(self):
        try:
            import keyboard
            keyboard.unhook_all_hotkeys()
        except Exception:
            pass
        self.destroy()


def main():
    parser = argparse.ArgumentParser(description="Сбор датасета штурмана Катя (F9)")
    parser.add_argument("--hotkey", default="f9", help="Горячая клавиша (по умолчанию f9)")
    parser.add_argument("--width", type=int, default=512, help="Ширина скриншота в px")
    parser.add_argument("--whisper", default="small", help="Модель faster-whisper (small/medium)")
    parser.add_argument("--target", type=int, default=100, help="Цель по числу пар")
    args = parser.parse_args()

    ensure_dirs()
    app = CollectorApp(hotkey=args.hotkey, image_width=args.width,
                       whisper_model=args.whisper, target=args.target)
    app.mainloop()


if __name__ == "__main__":
    main()
