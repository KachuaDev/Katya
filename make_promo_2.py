#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Второй рекламный Shorts для Кати 3.0 — «фишки голосом».

Что делает скрипт:
1. Синтезирует три реплики через edge-tts (Dmitry +15% / Svetlana +12%).
2. Покадрово рисует неоновую 2D-анимацию 1080x1920 @ 30 FPS на Pillow.
3. Собирает видео и звук через moviepy в promo_katya_features.mp4.

Запуск:
    python make_promo_2.py
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import random
import re
import tempfile
import time
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    from moviepy import AudioFileClip, CompositeAudioClip, VideoClip
except Exception:  # moviepy 1.x
    from moviepy.editor import AudioFileClip, CompositeAudioClip, VideoClip


# ---------------------------------------------------------------------------
# Параметры ролика
# ---------------------------------------------------------------------------
W, H = 1080, 1920
FPS = 30
DURATION = 17.0
OUT_NAME = "promo_katya_features.mp4"

BG = (10, 12, 18)
PURPLE = (139, 92, 246)
CYAN = (34, 211, 238)
PINK = (244, 114, 182)
GREEN = (52, 211, 153)
TEXT = (233, 237, 247)
MUTED = (139, 148, 169)
DARK = (8, 16, 24)
CARD = (14, 17, 28)
CARD_LINE = (52, 62, 88)

VOICE_AUTHOR = "ru-RU-DmitryNeural"
RATE_AUTHOR = "+15%"
VOICE_KATYA = "ru-RU-SvetlanaNeural"
RATE_KATYA = "+12%"

AUTHOR1_TEXT = (
    "Зачем нажимать кнопки самому, если я научил свой ПК "
    "понимать меня с полуслова?"
)
KATYA_TEXT = (
    "Перевела текст из буфера, поставила таймер на 5 минут "
    "и уже запускаю игру!"
)
AUTHOR2_TEXT = "Катя 3.0 уже ждёт тебя в Телеграме — забирай!"
# Для синтеза: без «!» и «ё» edge-tts стабильнее отдаёт аудио.
AUTHOR2_SPEECH = "Катя 3.0 уже ждет тебя в Телеграме, забирай"

SUB_AUTHOR1 = "ЗАЧЕМ НАЖИМАТЬ КНОПКИ САМОМУ, ЕСЛИ Я НАУЧИЛ СВОЙ ПК ПОНИМАТЬ МЕНЯ С ПОЛУСЛОВА?"
SUB_KATYA = "ПЕРЕВЕЛА ТЕКСТ ИЗ БУФЕРА, ПОСТАВИЛА ТАЙМЕР НА 5 МИНУТ И УЖЕ ЗАПУСКАЮ ИГРУ!"
SUB_AUTHOR2 = "КАТЯ 3.0 УЖЕ ЖДЁТ ТЕБЯ В ТЕЛЕГРАМЕ — ЗАБИРАЙ!"
SUB_PAYOFF = "ГОТОВО! ВСЁ СДЕЛАНО ГОЛОСОМ"
SUB_LINK = "ССЫЛКА В ТЕЛЕГРАМЕ: T.ME/KATYAAIBRAIN"

HANDLE = "t.me/KatyaAibrain"

CHAT_REPLY = "Готово! Текст переведён, таймер на 5:00 запущен, Roblox открыт."

CARD_ITEMS = (
    ("Переведи буфер", "перевод RU / EN", CYAN, "translate", 1030),
    ("Таймер 5 мин", "обратный отсчёт", PINK, "timer", 1186),
    ("Открой Roblox", "запуск приложения", GREEN, "game", 1342),
)


# ---------------------------------------------------------------------------
# Шрифты и математика
# ---------------------------------------------------------------------------
FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


def _font_file(*names):
    for name in names:
        path = FONT_DIR / name
        if path.is_file():
            return str(path)
    return None


FONT_BLACK = _font_file("seguibl.ttf", "segoeuib.ttf", "arialbd.ttf")
FONT_BOLD = _font_file("segoeuib.ttf", "arialbd.ttf", "segoeui.ttf")
FONT_REG = _font_file("segoeui.ttf", "arial.ttf")


@lru_cache(maxsize=256)
def get_font(size, kind="bold"):
    size = max(8, int(size))
    path = {"black": FONT_BLACK, "bold": FONT_BOLD, "reg": FONT_REG}.get(
        kind, FONT_BOLD
    )
    if not path:
        return ImageFont.load_default()
    return ImageFont.truetype(path, size)


_MEASURE = ImageDraw.Draw(Image.new("RGBA", (8, 8)))


def measure(font, text):
    box = _MEASURE.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def clamp01(value):
    return max(0.0, min(1.0, value))


def smooth(value):
    value = clamp01(value)
    return value * value * (3.0 - 2.0 * value)


def ease_out_cubic(value):
    value = clamp01(value)
    return 1.0 - (1.0 - value) ** 3


def ease_in_out(value):
    return 0.5 - 0.5 * math.cos(math.pi * clamp01(value))


def ease_out_back(value, back=1.7):
    value = clamp01(value) - 1.0
    return 1.0 + value * value * ((back + 1.0) * value + back)


def lerp(a, b, value):
    return a + (b - a) * value


def mix(color_a, color_b, value):
    value = clamp01(value)
    return tuple(
        int(round(color_a[i] + (color_b[i] - color_a[i]) * value))
        for i in range(3)
    )


def wrap_text(text, font, max_width):
    words = (text or "").split()
    if not words:
        return []
    lines = []
    current = ""
    for word in words:
        candidate = (current + " " + word).strip()
        if not current or measure(font, candidate)[0] <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def fit_font(text, max_width, start_size, min_size=28, kind="bold",
             max_lines=2):
    for size in range(int(start_size), int(min_size) - 1, -2):
        font = get_font(size, kind)
        if len(wrap_text(text, font, max_width)) <= max_lines:
            return font
    return get_font(min_size, kind)


def draw_spaced(draw, xy, text, font, color, alpha=255, spacing=9):
    widths = [measure(font, char)[0] for char in text]
    total = sum(widths) + spacing * max(0, len(text) - 1)
    x = xy[0] - total / 2.0
    y = xy[1]
    for char, width in zip(text, widths):
        draw.text(
            (x, y), char, font=font, fill=color + (int(alpha),), anchor="lm"
        )
        x += width + spacing


# ---------------------------------------------------------------------------
# Свечение, частицы, фон
# ---------------------------------------------------------------------------
def _make_glow(color, size=256, power=2.2):
    size = int(size)
    center = (size - 1) / 2.0
    yy, xx = np.mgrid[0:size, 0:size]
    distance = np.sqrt((xx - center) ** 2 + (yy - center) ** 2) / center
    alpha = (np.clip(1.0 - distance, 0.0, 1.0) ** power * 255.0).astype(
        np.uint8
    )
    array = np.empty((size, size, 4), dtype=np.uint8)
    array[..., 0] = color[0]
    array[..., 1] = color[1]
    array[..., 2] = color[2]
    array[..., 3] = alpha
    return Image.fromarray(array, "RGBA")


@lru_cache(maxsize=32)
def glow_sprite(color, power=2.2):
    return _make_glow(color, 256, power)


@lru_cache(maxsize=512)
def scaled_glow(color, size, power=2.2):
    size = max(2, int(size))
    return glow_sprite(tuple(color), power).resize(
        (size, size), Image.Resampling.BILINEAR
    )


def paste_glow(overlay, color, cx, cy, size, alpha, power=2.2):
    if size < 2 or alpha <= 0:
        return
    sprite = scaled_glow(tuple(color), int(size), power).copy()
    lut = [int(v * alpha / 255.0) for v in range(256)]
    sprite.putalpha(sprite.getchannel("A").point(lut))
    overlay.alpha_composite(
        sprite, (int(cx - size / 2.0), int(cy - size / 2.0))
    )


def apply_alpha(image, alpha):
    alpha = clamp01(alpha)
    if alpha >= 0.999:
        return image
    result = image.copy()
    lut = [int(v * alpha) for v in range(256)]
    result.putalpha(result.getchannel("A").point(lut))
    return result


class Particles:
    """Медленно парящие светящиеся пылинки."""

    def __init__(self, count=60, seed=21):
        rng = random.Random(seed)
        palette = (PURPLE, CYAN, PINK, (220, 230, 255))
        self.items = []
        for _ in range(count):
            self.items.append(
                {
                    "x": rng.uniform(0, W),
                    "y": rng.uniform(0, H),
                    "speed": rng.uniform(7.0, 40.0),
                    "amp": rng.uniform(6.0, 34.0),
                    "freq": rng.uniform(0.04, 0.26),
                    "phase": rng.uniform(0.0, math.tau),
                    "size": rng.uniform(10.0, 56.0),
                    "alpha": rng.uniform(32.0, 112.0),
                    "twinkle": rng.uniform(0.4, 1.6),
                    "twinkle_phase": rng.uniform(0.0, math.tau),
                    "color": rng.choice(palette),
                }
            )

    def draw(self, overlay, t):
        for particle in self.items:
            y = (particle["y"] - particle["speed"] * t) % (H + 160.0) - 80.0
            x = particle["x"] + particle["amp"] * math.sin(
                math.tau * particle["freq"] * t + particle["phase"]
            )
            alpha = particle["alpha"] * (
                0.55
                + 0.45
                * math.sin(
                    math.tau * particle["twinkle"] * t
                    + particle["twinkle_phase"]
                )
            )
            size = int(particle["size"])
            sprite = scaled_glow(tuple(particle["color"]), size).copy()
            lut = [int(v * max(0.0, alpha) / 255.0) for v in range(256)]
            sprite.putalpha(sprite.getchannel("A").point(lut))
            overlay.alpha_composite(
                sprite, (int(x - size / 2), int(y - size / 2))
            )


PARTICLES = Particles()


def build_background():
    base = Image.new("RGBA", (W, H), BG + (255,))

    small = Image.new("RGBA", (W // 4, H // 4), (0, 0, 0, 0))
    sd = ImageDraw.Draw(small)
    sw, sh = small.size
    sd.ellipse(
        [-sw * 0.45, -sh * 0.12, sw * 0.62, sh * 0.52],
        fill=PURPLE + (90,),
    )
    sd.ellipse(
        [sw * 0.55, sh * 0.35, sw * 1.45, sh * 0.95],
        fill=CYAN + (65,),
    )
    sd.ellipse(
        [sw * 0.20, sh * 0.62, sw * 0.95, sh * 1.20],
        fill=PINK + (38,),
    )
    small = small.filter(ImageFilter.GaussianBlur(42))
    base.alpha_composite(small.resize((W, H), Image.Resampling.BILINEAR))

    grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    step = 60
    for x in range(0, W + step, step):
        strong = (x // step) % 4 == 0
        gd.line(
            [(x, 0), (x, H)],
            fill=CYAN + (20 if strong else 9,),
            width=1,
        )
    for y in range(0, H + step, step):
        strong = (y // step) % 4 == 0
        gd.line(
            [(0, y), (W, y)],
            fill=CYAN + (20 if strong else 9,),
            width=1,
        )
    grid = grid.filter(ImageFilter.GaussianBlur(1.3))
    base.alpha_composite(grid)
    return base


BACKGROUND = build_background()

# Заполняется перед рендером.
FRAME_ENV = [0.0] * int(DURATION * FPS)
VOICE_TIMELINE = []  # [(start, duration), ...]
SUBTITLES = []  # [(start, end, text), ...]


def env_at(t):
    if not FRAME_ENV:
        return 0.0
    index = int(round(t * FPS))
    index = max(0, min(len(FRAME_ENV) - 1, index))
    return FRAME_ENV[index]


def voice_span(index, fallback):
    if index < len(VOICE_TIMELINE):
        return VOICE_TIMELINE[index]
    return fallback


# ---------------------------------------------------------------------------
# Текст с мягким свечением
# ---------------------------------------------------------------------------
def draw_text_glow(draw, xy, text, font, color, alpha=255,
                   glow=CYAN, glow_alpha=60):
    if alpha <= 0:
        return
    x, y = xy
    if glow_alpha > 0:
        for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3)):
            draw.text(
                (x + dx, y + dy),
                text,
                font=font,
                fill=glow + (int(glow_alpha),),
                anchor="mm",
            )
    draw.text(
        (x, y),
        text,
        font=font,
        fill=color + (int(alpha),),
        anchor="mm",
    )


# ---------------------------------------------------------------------------
# Сцена 1: сфера и разлетающиеся карточки команд
# ---------------------------------------------------------------------------
SPHERE_CY = 690.0


def sphere_state(t):
    appear = ease_out_back(clamp01(t / 1.15))
    radius = 176.0 * appear
    pulse = 1.0 + 0.016 * math.sin(t * 2.7)
    radius *= pulse
    return W / 2.0, SPHERE_CY + 6.0 * math.sin(t * 1.3), radius


def draw_sphere(overlay, t):
    fade = 1.0 - smooth(clamp01((t - 4.15) / 0.65))
    if fade <= 0:
        return
    cx, cy, radius = sphere_state(t)
    if radius < 2:
        return
    level = env_at(t)
    alpha = int(255 * fade)

    paste_glow(
        overlay,
        mix(PURPLE, CYAN, 0.35),
        cx,
        cy,
        int(radius * 5.4),
        int((36 + 46 * level) * fade),
    )
    paste_glow(overlay, PURPLE, cx, cy, int(radius * 3.4), int(100 * fade))

    draw = ImageDraw.Draw(overlay)
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        fill=(18, 14, 36, alpha),
    )
    orb = scaled_glow(mix(PURPLE, CYAN, 0.22), int(radius * 2.0), 0.72).copy()
    orb = apply_alpha(orb, 0.93 * fade)
    overlay.alpha_composite(orb, (int(cx - radius), int(cy - radius)))

    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        outline=CYAN + (alpha,),
        width=max(3, int(radius * 0.035)),
    )
    draw.ellipse(
        [cx - radius * 0.86, cy - radius * 0.86,
         cx + radius * 0.86, cy + radius * 0.86],
        outline=(190, 225, 255, int(58 * fade)),
        width=2,
    )

    # Тонкая орбита.
    orbit = Image.new("RGBA", (int(radius * 4), int(radius * 4)), (0, 0, 0, 0))
    od = ImageDraw.Draw(orbit)
    box = [int(radius * 0.35), int(radius * 1.55),
           int(radius * 3.65), int(radius * 2.45)]
    od.arc(box, 200 + t * 20, 340 + t * 20, fill=CYAN + (int(70 * fade),), width=2)
    overlay.alpha_composite(
        orbit, (int(cx - radius * 2), int(cy - radius * 2))
    )

    letter_alpha = int(alpha * smooth((t - 0.55) / 0.65))
    if letter_alpha > 0:
        font = get_font(radius * 1.15, "black")
        draw_text_glow(
            draw,
            (cx, cy - radius * 0.03),
            "К",
            font,
            TEXT,
            letter_alpha,
            glow=CYAN,
            glow_alpha=int(110 * fade),
        )


@lru_cache(maxsize=8)
def card_base(label, caption, color, kind):
    width, height = 820, 132
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [0, 0, width - 1, height - 1],
        radius=30,
        fill=CARD + (250,),
        outline=color + (225,),
        width=3,
    )
    draw.rounded_rectangle(
        [0, 0, 9, height - 1], radius=5, fill=color + (255,)
    )

    # Иконка.
    icon_box = [40, 26, 120, 106]
    draw.ellipse(icon_box, fill=color + (38,), outline=color + (225,), width=2)
    icx, icy = 80, 66
    if kind == "translate":
        draw.text(
            (icx, icy - 16), "RU", font=get_font(21, "black"),
            fill=TEXT + (255,), anchor="mm",
        )
        draw.text(
            (icx, icy + 17), "EN", font=get_font(21, "black"),
            fill=color + (255,), anchor="mm",
        )
    elif kind == "timer":
        draw.text(
            (icx, icy), "5:00", font=get_font(24, "black"),
            fill=TEXT + (255,), anchor="mm",
        )
        draw.arc(
            [icx - 27, icy - 27, icx + 27, icy + 27],
            300, 240, fill=color + (200,), width=3,
        )
    else:
        draw.polygon(
            [(icx - 10, icy - 15), (icx + 16, icy), (icx - 10, icy + 15)],
            fill=color + (255,),
        )

    draw.text(
        (150, 48), label, font=get_font(42, "bold"),
        fill=TEXT + (255,), anchor="lm",
    )
    draw.text(
        (151, 90), caption, font=get_font(21, "reg"),
        fill=MUTED + (245,), anchor="lm",
    )
    draw.text(
        (width - 44, height / 2 - 2), "›", font=get_font(48, "bold"),
        fill=color + (210,), anchor="mm",
    )
    return image


def draw_cards(overlay, t):
    fade = 1.0 - smooth(clamp01((t - 4.25) / 0.55))
    if fade <= 0:
        return
    for index, (label, caption, color, kind, target_y) in enumerate(CARD_ITEMS):
        delay = 0.55 + index * 0.21
        progress = clamp01((t - delay) / 0.85)
        if progress <= 0:
            continue
        eased = ease_out_back(progress)
        scale = lerp(0.18, 1.0, eased)
        target_x = W / 2.0
        target_cy = target_y + 66
        start_x = W / 2.0 + (index - 1) * 70
        cx = lerp(start_x, target_x, eased)
        cy = lerp(SPHERE_CY, target_cy, eased)
        alpha = smooth(clamp01(progress * 1.7)) * fade

        width = int(820 * scale)
        height = int(132 * scale)
        if width < 12 or height < 4:
            continue
        image = card_base(label, caption, color, kind).resize(
            (width, height), Image.Resampling.LANCZOS
        )
        image = apply_alpha(image, alpha)

        paste_glow(
            overlay,
            color,
            cx,
            cy,
            int(860 * scale),
            int(26 * alpha),
        )
        overlay.alpha_composite(
            image, (int(cx - width / 2), int(cy - height / 2))
        )


# ---------------------------------------------------------------------------
# Сцена 2: окно «Кати 3.0»
# ---------------------------------------------------------------------------
WIN_W, WIN_H = 920, 780
WIN_CY = 690

CHECK_LABELS = (
    "Перевёл текст из буфера",
    "Поставил таймер на 5:00",
    "Запускаю Roblox",
)
CHECK_FRACTIONS = (0.10, 0.48, 0.84)


def check_times():
    start, duration = voice_span(1, (5.2, 4.9))
    return [start + duration * fraction for fraction in CHECK_FRACTIONS]


def typing_window():
    start, duration = voice_span(1, (5.2, 4.9))
    type_start = start + duration * 0.55
    type_start = min(type_start, 11.75 - 2.3)
    return type_start, 2.3


@lru_cache(maxsize=1)
def window_shadow():
    width, height = WIN_W + 100, WIN_H + 100
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(image).rounded_rectangle(
        [50, 50, 50 + WIN_W, 50 + WIN_H],
        radius=42,
        fill=(0, 0, 0, 165),
    )
    return image.filter(ImageFilter.GaussianBlur(24))


@lru_cache(maxsize=1)
def window_gradient_strip():
    width, height = WIN_W - 4, 5
    xs = np.linspace(0.0, 1.0, width)
    array = np.zeros((height, width, 4), dtype=np.uint8)
    for channel in range(3):
        row = np.clip(
            PURPLE[channel] + (CYAN[channel] - PURPLE[channel]) * xs,
            0,
            255,
        ).astype(np.uint8)
        array[..., channel] = row[None, :]
    array[..., 3] = 235
    return Image.fromarray(array, "RGBA")


def draw_check(draw, cx, cy, status, t, alpha):
    if status == "done":
        draw.ellipse(
            [cx - 26, cy - 26, cx + 26, cy + 26],
            fill=GREEN + (int(245 * alpha),),
        )
        draw.line(
            [(cx - 11, cy + 1), (cx - 3, cy + 10), (cx + 13, cy - 9)],
            fill=(8, 20, 16, int(255 * alpha)),
            width=6,
            joint="curve",
        )
    elif status == "active":
        pulse = 0.5 + 0.5 * math.sin(t * 7.0)
        draw.ellipse(
            [cx - 28, cy - 28, cx + 28, cy + 28],
            outline=CYAN + (int((90 + 120 * pulse) * alpha),),
            width=2,
        )
        draw.ellipse(
            [cx - 22, cy - 22, cx + 22, cy + 22],
            outline=CYAN + (int(235 * alpha),),
            width=4,
        )
        draw.ellipse(
            [cx - 7, cy - 7, cx + 7, cy + 7],
            fill=CYAN + (int(235 * alpha),),
        )
    else:
        draw.ellipse(
            [cx - 24, cy - 24, cx + 24, cy + 24],
            outline=(64, 74, 102, int(230 * alpha)),
            width=3,
        )


def window_image(t):
    image = Image.new("RGBA", (WIN_W, WIN_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [0, 0, WIN_W - 1, WIN_H - 1],
        radius=38,
        fill=(14, 17, 28, 252),
        outline=CARD_LINE + (230,),
        width=2,
    )
    image.alpha_composite(window_gradient_strip(), (2, 0))

    # Шапка.
    draw.ellipse(
        [34, 24, 34 + 78, 24 + 78],
        fill=(46, 31, 88, 255),
        outline=CYAN + (240,),
        width=3,
    )
    draw.text(
        (73, 63), "К", font=get_font(40, "black"),
        fill=TEXT + (255,), anchor="mm",
    )
    draw.text(
        (132, 32), "Катя 3.0", font=get_font(42, "black"),
        fill=TEXT + (255,), anchor="la",
    )
    draw.text(
        (134, 84), "онлайн • голосовой режим", font=get_font(22, "reg"),
        fill=MUTED + (255,), anchor="la",
    )
    pulse = 0.5 + 0.5 * math.sin(t * 4.0)
    draw.ellipse(
        [WIN_W - 58, 44, WIN_W - 36, 66],
        fill=GREEN + (int(210 + 45 * pulse),),
    )
    draw.line(
        [(30, 118), (WIN_W - 30, 118)],
        fill=(44, 54, 78, 220),
        width=2,
    )

    # Эквалайзер.
    draw.rounded_rectangle(
        [26, 134, WIN_W - 26, 246],
        radius=24,
        fill=(9, 12, 20, 255),
        outline=(40, 50, 74, 225),
        width=2,
    )
    level = env_at(t)
    bars = 28
    bar_w = 14
    left = 46
    right = WIN_W - 46
    gap = (right - left - bars * bar_w) / (bars - 1)
    baseline = 232
    for index in range(bars):
        wobble = 0.5 + 0.5 * math.sin(t * 8.4 + index * 0.62)
        texture = 0.72 + 0.28 * math.sin(index * 12.9898)
        active = 62.0 * level * (0.34 + 0.66 * wobble)
        # В паузах эквалайзер тихо «дышит», чтобы окно не выглядело мёртвым.
        idle = 10.0 + 9.0 * (0.5 + 0.5 * math.sin(t * 2.3 + index * 0.55))
        height = max(6, int((idle + active) * texture))
        x = left + index * (bar_w + gap)
        color = mix(PURPLE, CYAN, index / (bars - 1))
        draw.rounded_rectangle(
            [x, baseline - height, x + bar_w, baseline],
            radius=bar_w // 2,
            fill=color + (235,),
        )

    # Список выполненных действий.
    times = check_times()
    for index, label in enumerate(CHECK_LABELS):
        row_cy = 292 + index * 92
        moment = times[index]
        if t >= moment:
            status = "done"
        elif t >= moment - 0.45:
            status = "active"
        else:
            status = "pending"

        draw_check(draw, 78, row_cy, status, t, 1.0)
        if status == "pending":
            text_color = MUTED + (165,)
        else:
            text_color = TEXT + (255,)
        draw.text(
            (124, row_cy), label, font=get_font(34, "bold"),
            fill=text_color, anchor="lm",
        )
        if status == "done":
            draw.text(
                (WIN_W - 44, row_cy), "готово",
                font=get_font(20, "bold"), fill=GREEN + (240,), anchor="rm",
            )
        elif status == "active":
            draw.text(
                (WIN_W - 44, row_cy), "выполняю…",
                font=get_font(20, "bold"), fill=CYAN + (240,), anchor="rm",
            )

    # Ответ в чате.
    draw.rounded_rectangle(
        [26, 566, WIN_W - 26, 744],
        radius=24,
        fill=(9, 12, 20, 255),
        outline=(40, 50, 74, 225),
        width=2,
    )
    draw.text(
        (46, 584), "КАТЯ", font=get_font(18, "bold"),
        fill=CYAN + (220,), anchor="la",
    )
    type_start, type_duration = typing_window()
    progress = clamp01((t - type_start) / type_duration)
    visible = int(len(CHAT_REPLY) * progress)
    typed = CHAT_REPLY[:visible]
    font = get_font(31, "bold")
    lines = wrap_text(typed, font, WIN_W - 90)[:3]
    line_height = 40
    for index, line in enumerate(lines):
        draw.text(
            (46, 616 + index * line_height), line,
            font=font, fill=TEXT + (255,), anchor="la",
        )
    if progress < 1.0 and lines:
        blink = 0.5 + 0.5 * math.sin(t * 10.0)
        if blink > 0.35:
            last_w = measure(font, lines[-1])[0]
            cursor_y = 616 + (len(lines) - 1) * line_height
            draw.rectangle(
                [46 + last_w + 4, cursor_y + 4,
                 46 + last_w + 17, cursor_y + 34],
                fill=CYAN + (215,),
            )

    # Зелёная рамка успеха, когда все три действия выполнены.
    success = smooth(clamp01((t - times[-1] - 0.25) / 0.55))
    if success > 0:
        pulse = 0.5 + 0.5 * math.sin(t * 3.4)
        draw.rounded_rectangle(
            [2, 2, WIN_W - 3, WIN_H - 3],
            radius=37,
            outline=GREEN + (int((55 + 75 * pulse) * success),),
            width=4,
        )
    return image


def draw_window(overlay, t):
    appear = smooth(clamp01((t - 4.15) / 0.80))
    leave = smooth(clamp01((t - 11.60) / 0.45))
    alpha = appear * (1.0 - leave)
    if alpha <= 0.01:
        return
    scale = lerp(0.84, 1.0, ease_out_cubic(appear))
    # Медленный push-zoom, пока зритель читает готовый ответ.
    scale *= 1.0 + 0.10 * smooth(clamp01((t - 9.40) / 2.15))
    scale *= lerp(1.0, 1.10, leave)

    shadow_base = window_shadow()
    shadow = shadow_base.resize(
        (int(shadow_base.width * scale), int(shadow_base.height * scale)),
        Image.Resampling.BILINEAR,
    )
    overlay.alpha_composite(
        apply_alpha(shadow, alpha * 0.75),
        (int(W / 2.0 - shadow.width / 2.0),
         int(WIN_CY - shadow.height / 2.0 + 10)),
    )

    image = window_image(t)
    width = int(WIN_W * scale)
    height = int(WIN_H * scale)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    overlay.alpha_composite(
        apply_alpha(image, alpha),
        (int(W / 2.0 - width / 2.0), int(WIN_CY - height / 2.0)),
    )


# ---------------------------------------------------------------------------
# Сцена 3: логотип, кнопка, Telegram
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def logo_base():
    width, height = 1040, 430
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    text = "КАТЯ 3.0"
    font = fit_font(text, 1000, 224, 150, "black", max_lines=1)
    draw_text_glow(
        draw, (width / 2, 178), text, font, TEXT, 255,
        glow=PURPLE, glow_alpha=95,
    )
    draw_text_glow(
        draw, (width / 2, 178), text, font, TEXT, 255,
        glow=CYAN, glow_alpha=45,
    )
    draw_spaced(
        draw, (width / 2, 330), "ТВОЙ ИИ-ШТУРМАН",
        get_font(34, "bold"), CYAN, alpha=235, spacing=10,
    )
    # Градиентная линия под логотипом.
    line_w, line_h = 560, 4
    xs = np.linspace(0.0, 1.0, line_w)
    array = np.zeros((line_h, line_w, 4), dtype=np.uint8)
    for channel in range(3):
        row = np.clip(
            PURPLE[channel] + (CYAN[channel] - PURPLE[channel]) * xs,
            0, 255,
        ).astype(np.uint8)
        array[..., channel] = row[None, :]
    array[..., 3] = 220
    line = Image.fromarray(array, "RGBA")
    image.alpha_composite(line, (int(width / 2 - line_w / 2), 366))
    return image


@lru_cache(maxsize=1)
def cta_base():
    width, height = 880, 192
    xs = np.linspace(0.0, 1.0, width)
    array = np.zeros((height, width, 4), dtype=np.uint8)
    for channel in range(3):
        row = np.clip(
            PURPLE[channel] + (CYAN[channel] - PURPLE[channel]) * xs,
            0, 255,
        ).astype(np.uint8)
        array[..., channel] = row[None, :]
    array[..., 3] = 255
    image = Image.fromarray(array, "RGBA")
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, width - 1, height - 1], radius=52, fill=255
    )
    image.putalpha(mask)

    inner = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(inner).rounded_rectangle(
        [7, 7, width - 8, height - 8],
        radius=45,
        fill=(13, 11, 28, 255),
    )
    image.alpha_composite(inner)

    draw = ImageDraw.Draw(image)
    text = "СКАЧАТЬ БЕСПЛАТНО"
    font = fit_font(text, width - 110, 54, 38, "black", max_lines=1)
    draw_text_glow(
        draw, (width / 2, height / 2 + 2), text, font, TEXT, 255,
        glow=CYAN, glow_alpha=55,
    )
    return image


@lru_cache(maxsize=1)
def telegram_base():
    width, height = 780, 132
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [0, 0, width - 1, height - 1],
        radius=32,
        fill=(11, 15, 26, 245),
        outline=CYAN + (225,),
        width=2,
    )
    # Бумажный самолётик.
    draw.polygon(
        [(48, 66), (110, 34), (86, 104), (72, 80)],
        fill=CYAN + (245,),
    )
    draw.polygon(
        [(72, 80), (86, 104), (96, 84)],
        fill=(16, 94, 112, 240),
    )
    draw.text(
        (132, 38), "TELEGRAM", font=get_font(18, "bold"),
        fill=MUTED + (235,), anchor="la",
    )
    draw.text(
        (132, 88), HANDLE, font=get_font(46, "black"),
        fill=CYAN + (255,), anchor="lm",
    )
    return image


def scene3_alpha(t):
    return smooth(clamp01((t - 12.0) / 0.35))


def draw_logo(overlay, t):
    alpha = scene3_alpha(t)
    if alpha <= 0:
        return
    zoom = ease_out_cubic(clamp01((t - 12.0) / 1.50))
    scale = lerp(0.55, 1.0, zoom) * (1.0 + 0.007 * math.sin((t - 12.0) * 2.4))
    base = logo_base()
    width = int(base.width * scale)
    height = int(base.height * scale)
    cx, cy = W / 2.0, 520.0

    pulse = 0.5 + 0.5 * math.sin((t - 12.0) * 3.0)
    paste_glow(
        overlay, PURPLE, cx, cy, int(1050 * scale),
        int((34 + 26 * pulse) * alpha),
    )
    # Разлетающиеся кольца за логотипом.
    ring_alpha = alpha * (1.0 - smooth(clamp01((t - 14.2) / 0.8)))
    if ring_alpha > 0:
        draw = ImageDraw.Draw(overlay)
        for index in range(3):
            phase = ((t - 12.0) * 0.55 + index / 3.0) % 1.0
            radius = 190 + phase * 560
            ring = int((1.0 - phase) * 55 * ring_alpha)
            if ring <= 0:
                continue
            color = CYAN if index % 2 == 0 else PURPLE
            draw.ellipse(
                [cx - radius, cy - radius, cx + radius, cy + radius],
                outline=color + (ring,), width=3,
            )

    image = base.resize((width, height), Image.Resampling.LANCZOS)
    overlay.alpha_composite(
        apply_alpha(image, alpha), (int(cx - width / 2), int(cy - height / 2))
    )


def draw_cta_button(overlay, t):
    progress = clamp01((t - 12.55) / 0.75)
    if progress <= 0:
        return
    alpha = smooth(clamp01((t - 12.55) / 0.40))
    scale = lerp(0.62, 1.0, ease_out_back(progress))
    width = int(880 * scale)
    height = int(192 * scale)
    cx, cy = W / 2, 1035
    pulse = 0.5 + 0.5 * math.sin((t - 12.55) * 3.4)

    paste_glow(
        overlay, PURPLE, cx, cy, int(width * 1.55),
        int((48 + 46 * pulse) * alpha),
    )
    image = cta_base().resize((width, height), Image.Resampling.LANCZOS)
    image = apply_alpha(image, alpha)

    # Пульсирующий блик.
    shine = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shine)
    band = int(width * 0.16)
    position = ((t - 12.55) * 0.45) % 1.35 - 0.15
    bx = int(position * width)
    skew = int(height * 0.70)
    sd.polygon(
        [(bx, 0), (bx + band, 0),
         (bx + band - skew, height), (bx - skew, height)],
        fill=(255, 255, 255, int(75 * alpha)),
    )
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, width - 1, height - 1], radius=int(52 * scale), fill=255
    )
    shine.putalpha(
        Image.composite(
            shine.getchannel("A"),
            Image.new("L", (width, height), 0),
            mask,
        )
    )
    image.alpha_composite(shine)
    overlay.alpha_composite(
        image, (int(cx - width / 2), int(cy - height / 2))
    )


def draw_telegram(overlay, t):
    appear = smooth(clamp01((t - 13.10) / 0.55))
    if appear <= 0:
        return
    alpha = appear
    slide = lerp(70.0, 0.0, ease_out_cubic(appear))
    image = apply_alpha(telegram_base(), alpha)
    overlay.alpha_composite(
        image,
        (int(W / 2 - image.width / 2), int(1300 + slide - image.height / 2)),
    )
    draw = ImageDraw.Draw(overlay)
    draw.text(
        (W / 2, int(1300 + slide + 104)),
        "бесплатно • Windows 10/11",
        font=get_font(24, "reg"), fill=MUTED + (int(220 * alpha),),
        anchor="mm",
    )


# ---------------------------------------------------------------------------
# Субтитры
# ---------------------------------------------------------------------------
def draw_subtitle(overlay, t):
    for start, end, text in SUBTITLES:
        if not (start <= t <= end):
            continue
        alpha = min(
            smooth((t - start) / 0.14),
            smooth((end - t) / 0.14),
        )
        if alpha <= 0:
            continue
        font = fit_font(text, 920, 58, 30, "black", max_lines=3)
        lines = wrap_text(text, font, 920)
        line_height = int(font.size * 1.12)
        widths = [measure(font, line)[0] for line in lines]
        pad_x, pad_y = 34, 20
        box_w = max(widths) + pad_x * 2
        box_h = line_height * len(lines) + pad_y * 2
        cx, cy = W / 2.0, 1692.0
        x0 = cx - box_w / 2.0
        y0 = cy - box_h / 2.0
        draw = ImageDraw.Draw(overlay)
        draw.rounded_rectangle(
            [x0, y0, x0 + box_w, y0 + box_h],
            radius=26,
            fill=(6, 8, 14, int(222 * alpha)),
            outline=CYAN + (int(70 * alpha),),
            width=2,
        )
        for index, line in enumerate(lines):
            draw.text(
                (cx, y0 + pad_y + line_height * index + line_height / 2.0),
                line,
                font=font,
                fill=TEXT + (int(255 * alpha),),
                anchor="mm",
            )


# ---------------------------------------------------------------------------
# Кадр
# ---------------------------------------------------------------------------
def make_frame(t):
    frame = BACKGROUND.copy()
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    level = env_at(t)
    paste_glow(
        overlay, PURPLE, W / 2.0, 860.0, 1000,
        int(8 + 20 * level),
    )
    PARTICLES.draw(overlay, t)

    draw_sphere(overlay, t)
    draw_cards(overlay, t)
    draw_window(overlay, t)
    draw_logo(overlay, t)
    draw_cta_button(overlay, t)
    draw_telegram(overlay, t)
    draw_subtitle(overlay, t)

    # Финальное затемнение.
    fade = smooth(clamp01((t - 16.55) / 0.45))
    if fade > 0:
        overlay.alpha_composite(
            Image.new("RGBA", (W, H), BG + (int(255 * fade),))
        )

    result = Image.alpha_composite(frame, overlay)
    return np.asarray(result.convert("RGB"), dtype=np.uint8)


# ---------------------------------------------------------------------------
# Озвучка
# ---------------------------------------------------------------------------
AUDIO_DIR = Path(tempfile.gettempdir()) / "Katya" / "promo2_audio"
SAMPLE_RATE = 24000
GOOGLE_TTS_URL = "https://translate.google.com/translate_tts"
GOOGLE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0 Safari/537.36"
    )
}


def _read_mono(path, sample_rate=SAMPLE_RATE):
    clip = AudioFileClip(str(path))
    try:
        array = clip.to_soundarray(fps=sample_rate)
    finally:
        clip.close()
    if array.ndim > 1:
        array = array.mean(axis=1)
    return np.asarray(array, dtype=np.float32)


def _trim_silence(mono, sample_rate=SAMPLE_RATE):
    if not len(mono):
        return mono
    indices = np.where(np.abs(mono) > 0.008)[0]
    if not len(indices):
        return mono
    start = max(0, int(indices[0]) - int(0.03 * sample_rate))
    end = min(len(mono), int(indices[-1]) + int(0.07 * sample_rate))
    return mono[start:end]


def _write_wav(path, mono, sample_rate=SAMPLE_RATE):
    pcm = (np.clip(mono, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def _split_for_chunks(text, limit=34):
    words = text.split()
    chunks, current = [], ""
    for word in words:
        candidate = (current + " " + word).strip()
        if not current or len(candidate) <= limit:
            current = candidate
        else:
            chunks.append(current)
            current = word
    if current:
        chunks.append(current)
    return chunks


def _tts_edge_once(text, voice, rate, path, timeout=30.0):
    try:
        import edge_tts
    except Exception as error:
        print("   edge-tts недоступен:", error)
        return False

    async def run():
        communicate = edge_tts.Communicate(text, voice, rate=rate)
        await communicate.save(str(path))

    try:
        asyncio.run(asyncio.wait_for(run(), timeout=timeout))
        return path.is_file() and path.stat().st_size > 800
    except Exception as error:
        print("   edge-tts:", type(error).__name__)
        return False


def _tts_edge_text(text, voice, rate, path, attempts=5):
    for attempt in range(attempts):
        if _tts_edge_once(text, voice, rate, path):
            return True
        time.sleep(0.7 + 0.4 * attempt)
    return False


def _tts_edge_chunked(text, voice, rate):
    chunks = _split_for_chunks(text)
    if len(chunks) < 2:
        return None
    pieces = []
    tag = hashlib.sha1(("%s|%s|%s" % (voice, rate, text)).encode("utf-8"))
    for index, chunk in enumerate(chunks):
        path = AUDIO_DIR / ("chunk_%s_%d.mp3" % (tag.hexdigest()[:10], index))
        if not _tts_edge_text(chunk, voice, rate, path, attempts=4):
            return None
        pieces.append(_trim_silence(_read_mono(path)))
    gap = np.zeros(int(0.11 * SAMPLE_RATE), dtype=np.float32)
    combined = pieces[0]
    for piece in pieces[1:]:
        combined = np.concatenate([combined, gap, piece])
    return combined


def _tts_google(text):
    try:
        import requests
    except Exception:
        return None
    chunks = []
    words = text.split()
    current = ""
    for word in words:
        candidate = (current + " " + word).strip()
        if not current or len(candidate) <= 150:
            current = candidate
        else:
            chunks.append(current)
            current = word
    if current:
        chunks.append(current)
    parts = []
    for chunk in chunks:
        try:
            response = requests.get(
                GOOGLE_TTS_URL,
                params={
                    "ie": "UTF-8", "client": "tw-ob", "tl": "ru", "q": chunk,
                },
                headers=GOOGLE_HEADERS,
                timeout=(5, 25),
            )
        except Exception:
            return None
        content = response.content or b""
        if not response.ok or len(content) < 500:
            return None
        if not (
            content[:3] == b"ID3"
            or content[:2] in (b"\xff\xfb", b"\xff\xf3")
            or "audio" in (response.headers.get("Content-Type") or "")
        ):
            return None
        parts.append(content)
    if not parts:
        return None
    path = AUDIO_DIR / ("google_%s.mp3" % hashlib.sha1(text.encode("utf-8")).hexdigest()[:12])
    path.write_bytes(b"".join(parts))
    return path


def _tts_system(text):
    try:
        import pyttsx3
    except Exception:
        return None
    path = AUDIO_DIR / ("system_%s.wav" % hashlib.sha1(text.encode("utf-8")).hexdigest()[:12])
    try:
        engine = pyttsx3.init()
        engine.setProperty("rate", 185)
        for voice in engine.getProperty("voices"):
            name = (voice.name or "").lower()
            voice_id = (voice.id or "").lower()
            if "russian" in name or "irina" in name or "ru-ru" in voice_id:
                engine.setProperty("voice", voice.id)
                break
        engine.save_to_file(text, str(path))
        engine.runAndWait()
        try:
            engine.stop()
        except Exception:
            pass
        return path if path.is_file() and path.stat().st_size > 1000 else None
    except Exception:
        return None


def synth_line(text, voice, rate):
    """Синтезирует реплику и возвращает путь к обрезанному wav."""
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    tag = hashlib.sha1(
        ("%s|%s|%s" % (voice, rate, text)).encode("utf-8")
    ).hexdigest()[:18]
    final_wav = AUDIO_DIR / ("%s.wav" % tag)
    if final_wav.is_file() and final_wav.stat().st_size > 2000:
        print("   из кэша:", final_wav.name)
        return final_wav

    raw = AUDIO_DIR / ("%s_raw.mp3" % tag)
    used_rate = rate
    mono = None

    if _tts_edge_text(text, voice, rate, raw, attempts=6):
        print("   голос: edge-tts %s %s" % (voice, rate))
        mono = _read_mono(raw)
    else:
        # Иногда сервис режет длинную фразу на +15% — пробуем чуть медленнее.
        for fallback_rate in ("+12%", "+10%", "+5%", "+0%"):
            if fallback_rate == rate:
                continue
            if _tts_edge_text(text, voice, fallback_rate, raw, attempts=2):
                print("   голос: edge-tts %s %s (fallback)" % (voice, fallback_rate))
                used_rate = fallback_rate
                mono = _read_mono(raw)
                break
        if mono is None:
            print("   пробую разбить фразу на куски…")
            combined = _tts_edge_chunked(text, voice, rate)
            if combined is not None:
                print("   голос: edge-tts %s %s (по кускам)" % (voice, rate))
                mono = combined
        if mono is None:
            google_path = _tts_google(text)
            if google_path is not None:
                print("   голос: Google TTS (fallback)")
                mono = _read_mono(google_path)
        if mono is None:
            system_path = _tts_system(text)
            if system_path is not None:
                print("   голос: системный pyttsx3 (fallback)")
                mono = _read_mono(system_path)
        if mono is None:
            raise RuntimeError("Не удалось синтезировать: %s" % text[:40])

    mono = _trim_silence(np.asarray(mono, dtype=np.float32))
    _write_wav(final_wav, mono)
    print("   длительность: %.2f с" % (len(mono) / SAMPLE_RATE))
    return final_wav


def build_audio():
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    specs = (
        ("author1", AUTHOR1_TEXT, VOICE_AUTHOR, RATE_AUTHOR),
        ("katya", KATYA_TEXT, VOICE_KATYA, RATE_KATYA),
        ("author2", AUTHOR2_SPEECH, VOICE_AUTHOR, RATE_AUTHOR),
    )
    print("[1/3] Генерирую озвучку…")
    paths = []
    for name, text, voice, rate in specs:
        print("  %s: %s" % (name, text[:52]))
        paths.append(synth_line(text, voice, rate))

    arrays = [_read_mono(path) for path in paths]
    durations = [len(array) / SAMPLE_RATE for array in arrays]

    start1 = 0.20
    start2 = max(4.95, start1 + durations[0] + 0.35)
    start3 = max(12.05, start2 + durations[1] + 0.50)
    latest_start3 = 16.55 - durations[2]
    if start3 > latest_start3:
        start3 = max(11.50, latest_start3)
    starts = [start1, start2, start3]

    total = int(DURATION * SAMPLE_RATE)
    mixed = np.zeros(total, dtype=np.float32)
    for start, array in zip(starts, arrays):
        offset = int(start * SAMPLE_RATE)
        end = min(total, offset + len(array))
        if end > offset:
            mixed[offset:end] += array[: end - offset]

    hop = SAMPLE_RATE // FPS
    frames = int(DURATION * FPS)
    envelope = np.zeros(frames, dtype=np.float32)
    for index in range(frames):
        segment = mixed[index * hop: (index + 1) * hop]
        if len(segment):
            envelope[index] = float(np.sqrt(np.mean(segment ** 2)))

    peak = float(np.percentile(envelope, 95)) if frames else 0.0
    if peak <= 1e-6:
        peak = float(envelope.max()) if frames else 0.0
    if peak <= 1e-6:
        envelope = np.zeros(frames, dtype=np.float32)
    else:
        envelope = np.clip(envelope / peak * 1.15, 0.0, 1.0)
        smoothed = np.zeros_like(envelope)
        previous = 0.0
        for index, value in enumerate(envelope):
            if value > previous:
                previous = float(value)
            else:
                previous = previous * 0.80 + float(value) * 0.20
            smoothed[index] = previous
        envelope = smoothed

    clips = [
        AudioFileClip(str(path)).with_start(start)
        for path, start in zip(paths, starts)
    ]
    audio = CompositeAudioClip(clips).with_duration(DURATION)
    timeline = list(zip(starts, durations))
    print("  тайминг: " + ", ".join(
        "%.2f+%.2f" % (start, duration)
        for start, duration in timeline
    ))
    return audio, envelope.tolist(), timeline


def build_subtitles(timeline):
    start1, duration1 = timeline[0]
    start2, duration2 = timeline[1]
    start3, duration3 = timeline[2]
    first_end = min(start1 + duration1 + 0.12, start2 - 0.12)
    second_end = min(start2 + duration2 + 0.12, start3 - 0.12)
    third_end = min(start3 + duration3 + 0.22, 16.80)
    subtitles = [
        (start1 - 0.05, first_end, SUB_AUTHOR1),
        (start2 - 0.10, second_end, SUB_KATYA),
        (start3 - 0.05, third_end, SUB_AUTHOR2),
    ]
    # Подпись-итог на паузе между второй и третьей репликами, чтобы
    # зритель читал результат, а экран не «молчал».
    payoff_start = max(second_end + 0.15, 9.20)
    payoff_end = min(start3 - 0.20, 11.90)
    if payoff_end - payoff_start >= 0.60:
        subtitles.append((payoff_start, payoff_end, SUB_PAYOFF))
    link_start = third_end + 0.12
    if link_start < 16.80:
        subtitles.append((link_start, 16.80, SUB_LINK))
    return subtitles


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------
def render():
    out_path = Path(__file__).resolve().parent / OUT_NAME

    audio, envelope, timeline = build_audio()
    global FRAME_ENV, VOICE_TIMELINE, SUBTITLES
    FRAME_ENV = envelope
    VOICE_TIMELINE = timeline
    SUBTITLES = build_subtitles(timeline)

    print("[2/3] Рисую %d кадров %dx%d @ %d FPS…" % (
        int(DURATION * FPS), W, H, FPS
    ))
    video = VideoClip(make_frame, duration=DURATION)
    if audio is not None:
        video = video.with_audio(audio)
    video = video.with_duration(DURATION)

    print("[3/3] Кодирую H.264 + AAC…")
    video.write_videofile(
        str(out_path),
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        preset="medium",
        bitrate="8000k",
        audio_bitrate="192k",
        threads=max(2, (os.cpu_count() or 4) // 2),
        ffmpeg_params=["-pix_fmt", "yuv420p", "-movflags", "+faststart"],
        logger="bar",
    )
    video.close()
    if audio is not None:
        audio.close()

    size = out_path.stat().st_size if out_path.is_file() else 0
    print("Готово: %s (%s байт)" % (out_path, size))
    return out_path


if __name__ == "__main__":
    render()
