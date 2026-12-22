# -*- coding: utf-8 -*-
"""Быстрый класс-инференс квантованного штурмана «Катя» (katya-navigator:q4).

Кадр экрана сжимается в памяти через io.BytesIO (без записи на диск),
модель удерживается в VRAM параметром keep_alive="20m", повторные и
неактуальные команды отсекаются детектором движения и контекстным фильтром.
"""
import base64
import io
import threading
import time
from collections import deque

import mss
import requests
from PIL import Image, ImageChops, ImageStat

try:
    from .config import OLLAMA_HOST, OLLAMA_MODEL, SYSTEM_PROMPT, USER_QUESTION
except ImportError:
    from config import OLLAMA_HOST, OLLAMA_MODEL, SYSTEM_PROMPT, USER_QUESTION


class QuantizedNavigator:
    """Инференс собственной квантованной VLM через локальный Ollama API."""

    def __init__(
        self,
        model=OLLAMA_MODEL,
        host=OLLAMA_HOST,
        width=512,
        quality=50,
        keep_alive="20m",
        min_interval=1.5,
        motion_threshold=4.0,
        max_tokens=25,
        temperature=0.2,
        timeout=45,
        system_prompt=SYSTEM_PROMPT,
    ):
        self.model = model
        self.host = host.rstrip("/")
        self.width = int(width)
        self.quality = int(quality)
        self.keep_alive = keep_alive
        self.min_interval = float(min_interval)
        self.motion_threshold = float(motion_threshold)
        self.max_tokens = int(max_tokens)
        self.temperature = float(temperature)
        self.timeout = float(timeout)
        self.system_prompt = system_prompt

        self._prev_thumb = None
        self._last_call = 0.0
        self._last_advice = ""
        self._history = deque(maxlen=8)
        self._running = False
        self._thread = None
        self._lock = threading.Lock()

    # --- доступность модели -------------------------------------------------
    def is_available(self):
        try:
            resp = requests.get(self.host + "/api/tags", timeout=3)
            if not resp.ok:
                return False
            names = [m.get("name", "") for m in resp.json().get("models", [])]
            short = self.model.split(":")[0]
            return any(n == self.model or n.split(":")[0] == short for n in names)
        except Exception:
            return False

    def ensure_model(self):
        """ return True, если модель готова; иначе понятная инструкция."""
        if self.is_available():
            return True
        raise RuntimeError(
            "Модель %s не найдена в Ollama на %s.\n"
            "Сначала обучите (train_vlm.py), квантуйте и зарегистрируйте "
            "(python quantize_model.py --convert --register)." % (self.model, self.host)
        )

    # --- кадр в памяти ------------------------------------------------------
    def grab_frame(self):
        """mss -> PIL RGB -> 512px JPEG 50% в io.BytesIO. Возвращает (bytes, thumb)."""
        with mss.mss() as sct:
            shot = sct.grab(sct.monitors[1])
            image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        try:
            w, h = image.size
            if w > self.width:
                image = image.resize((self.width, max(1, int(h * self.width / w))), Image.LANCZOS)
            buf = io.BytesIO()
            image.save(buf, format="JPEG", quality=self.quality, optimize=True)
            thumb = image.convert("L").resize((64, 36), Image.BILINEAR)
            return buf.getvalue(), thumb
        finally:
            image.close()

    def has_major_change(self, thumb, threshold=None):
        """Сравнивает мини-кадры: пропускает статичные экраны без траты VRAM."""
        limit = self.motion_threshold if threshold is None else float(threshold)
        if self._prev_thumb is None:
            self._prev_thumb = thumb.copy()
            return True
        diff = ImageChops.difference(self._prev_thumb, thumb)
        score = sum(ImageStat.Stat(diff).mean) / 3.0
        self._prev_thumb = thumb.copy()
        return score >= limit

    # --- запрос к модели ---------------------------------------------------
    def ask(self, jpeg_bytes, question=USER_QUESTION, keep_alive=None):
        """Отправляет один кадр в katya-navigator:q4 и возвращает команду."""
        payload = {
            "model": self.model,
            "stream": False,
            "keep_alive": self.keep_alive if keep_alive is None else keep_alive,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {
                    "role": "user",
                    "content": question,
                    "images": [base64.b64encode(jpeg_bytes).decode("ascii")],
                },
            ],
            "options": {
                "temperature": self.temperature,
                "num_predict": self.max_tokens,
                "top_p": 0.9,
            },
        }
        resp = requests.post(self.host + "/api/chat", json=payload, timeout=self.timeout)
        resp.raise_for_status()
        answer = (resp.json().get("message") or {}).get("content", "")
        return self._clean(answer)

    def _clean(self, text):
        text = (text or "").strip().strip('"«»').strip()
        text = " ".join(text.split())
        if text.upper().startswith("ПАУЗА") or len(text) < 3:
            return "ПАУЗА"
        return text[:180]

    def _accept(self, advice):
        """Отсекает повтор последней команды и бессмысленные дубли."""
        if advice == "ПАУЗА":
            return ""
        if advice.lower() == self._last_advice.lower():
            return ""
        if len(self._history) >= 3 and list(self._history)[-3:].count(advice) >= 2:
            return ""
        self._last_advice = advice
        self._history.append(advice)
        return advice

    # --- основной метод реального времени ----------------------------------
    def advise(self, force=False, question=USER_QUESTION):
        """Возвращает contextual-совет штурмана или "" если кадр не изменился.

        force=True игнорирует motion-gate и таймер (например, по нажатию F8).
        """
        with self._lock:
            now = time.monotonic()
            if not force and (now - self._last_call) < self.min_interval:
                return ""
            jpeg_bytes, thumb = self.grab_frame()
            if not force and not self.has_major_change(thumb):
                return ""
            self._last_call = now
            advice = self.ask(jpeg_bytes, question=question)
            return self._accept(advice)

    # --- фоновый цикл для интеграции в «Катю» ------------------------------
    def start(self, callback, interval=0.6):
        """Запускает фоновый опрос кадра; callback receiving(str advice)."""
        if self._running:
            return
        self._running = True

        def _loop():
            while self._running:
                try:
                    advice = self.advise()
                    if advice:
                        callback(advice)
                except Exception as error:
                    print("[QuantizedNavigator] %s" % error, flush=True)
                time.sleep(max(0.1, interval))

        self._thread = threading.Thread(target=_loop, name="KatyaNavigator", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def status(self):
        return {
            "model": self.model,
            "host": self.host,
            "available": self.is_available(),
            "keep_alive": self.keep_alive,
            "frame": "%dpx Q%d" % (self.width, self.quality),
            "last_advice": self._last_advice,
            "history": list(self._history),
        }


if __name__ == "__main__":
    nav = QuantizedNavigator()
    print("Статус:", nav.status())
    if nav.is_available():
        print("Совет:", nav.advise(force=True) or "(ПАУЗА / без изменений)")
