#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Рекламный Shorts для Кати 3.0.

Скрипт делает всё сам:
1. Генерирует озвучку (edge-tts Светлана -> Google TTS -> pyttsx3).
2. Покадрово рисует неоновую 2D-анимацию 1080x1920 при 30 FPS на Pillow.
3. Собирает видео и аудио через moviepy в promo_katya_animated.mp4.

Запуск:
    python make_promo_short.py
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import random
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
DURATION = 16.0
OUT_NAME = "promo_katya_animated.mp4"

BG = (10, 12, 18)
PURPLE = (139, 92, 246)
CYAN = (34, 211, 238)
PINK = (244, 114, 182)
GREEN = (52, 211, 153)
TEXT = (233, 237, 247)
MUTED = (139, 148, 169)
DARK = (8, 16, 24)
CARD = (15, 18, 28)
CARD_LINE = (52, 62, 88)

VOICE_NAME = "ru-RU-SvetlanaNeural"
VOICE_RATE = "+5%"

CHAT_TEXT = "Вижу врагов слева — прыгай на платформу!"
CTA_TITLE = "КАТЯ 3.0"
CTA_SUB = "СКАЧАТЬ БЕСПЛАТНО"
HANDLE_PRE = "Ссылка в профиле и Telegram: "
HANDLE_AT = "@KatyaAibrain"

# Реплики озвучки: (время старта, текст).
VOICE_LINES = (
    (0.35, "Я написал своего ИИ-штурмана."),
    (3.80, "Вижу врагов слева — прыгай на платформу!"),
    (10.30, "Катя 3.0 — скачать бесплатно. Ссылка в профиле."),
)

# Крупные субтитры: (начало, конец, текст).
SUBTITLES = (
    (0.30, 3.25, "Я НАПИСАЛ СВОЕГО ИИ-ШТУРМАНА"),
    (3.80, 5.55, "ВИЖУ ВРАГОВ СЛЕВА —"),
    (5.55, 10.30, "ПРЫГАЙ НА ПЛАТФОРМУ!"),
    (10.35, 13.55, "КАТЯ 3.0 — СКАЧАТЬ БЕСПЛАТНО"),
    (13.55, 15.85, "ССЫЛКА В ПРОФИЛЕ И TELEGRAM: @KatyaAibrain"),
)


# ---------------------------------------------------------------------------
# Шрифты и вспомогательная математика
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


# ---------------------------------------------------------------------------
# Свечение, частицы и фон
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


class Particles:
    """Медленно парящие светящиеся пылинки."""

    def __init__(self, count=58, seed=7):
        rng = random.Random(seed)
        palette = (PURPLE, CYAN, PINK, (220, 230, 255))
        self.items = []
        for _ in range(count):
            self.items.append(
                {
                    "x": rng.uniform(0, W),
                    "y": rng.uniform(0, H),
                    "speed": rng.uniform(7.0, 38.0),
                    "amp": rng.uniform(6.0, 34.0),
                    "freq": rng.uniform(0.04, 0.26),
                    "phase": rng.uniform(0.0, math.tau),
                    "size": rng.uniform(12.0, 58.0),
                    "alpha": rng.uniform(35.0, 120.0),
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

    # Мягкое неоновое свечение по углам (рисуем в четверть размера).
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

    # Мягкая сетка.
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

# Заполняется перед рендером: RMS-огибающая голоса по кадрам.
FRAME_ENV = [0.0] * int(DURATION * FPS)


def env_at(t):
    if not FRAME_ENV:
        return 0.0
    index = int(round(t * FPS))
    index = max(0, min(len(FRAME_ENV) - 1, index))
    return FRAME_ENV[index]


# ---------------------------------------------------------------------------
# Аватар Кати и сцена 1
# ---------------------------------------------------------------------------
def avatar_state(t):
    """Возвращает (cx, cy, radius) аватара для текущего времени."""
    cx = W / 2.0
    if t < 1.5:
        radius = lerp(0.0, 255.0, ease_out_back(clamp01(t / 1.5)))
        return cx, 1010.0, radius
    radius = 255.0 * (1.0 + 0.012 * math.sin((t - 1.5) * 2.4))
    cy = 1010.0
    if t > 3.2:
        progress = ease_in_out((t - 3.2) / 0.8)
        cy = lerp(1010.0, 790.0, progress)
        radius = lerp(radius, 215.0, progress)
    if t > 10.5:
        progress = ease_in_out((t - 10.5) / 0.8)
        cy = lerp(790.0, 600.0, progress)
        radius = lerp(215.0, 175.0, progress)
    return cx, cy, radius


def draw_avatar(overlay, t):
    cx, cy, radius = avatar_state(t)
    if radius < 2:
        return
    level = env_at(t)

    # Внешнее дыхание.
    paste_glow(
        overlay,
        mix(PURPLE, CYAN, 0.35),
        cx,
        cy,
        int(radius * 5.2),
        int(34 + 40 * level),
    )
    paste_glow(overlay, PURPLE, cx, cy, int(radius * 3.3), 105)

    draw = ImageDraw.Draw(overlay)
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        fill=(18, 14, 36, 255),
    )

    # Внутренний градиентный шар.
    orb = scaled_glow(
        mix(PURPLE, CYAN, 0.22), int(radius * 2.0), 0.72
    ).copy()
    lut = [int(v * 238 / 255.0) for v in range(256)]
    orb.putalpha(orb.getchannel("A").point(lut))
    overlay.alpha_composite(orb, (int(cx - radius), int(cy - radius)))

    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        outline=CYAN + (255,),
        width=max(3, int(radius * 0.035)),
    )
    draw.ellipse(
        [cx - radius * 0.87, cy - radius * 0.87,
         cx + radius * 0.87, cy + radius * 0.87],
        outline=(190, 225, 255, 58),
        width=2,
    )

    letter_alpha = int(255 * smooth((t - 0.70) / 0.70))
    if letter_alpha > 0:
        font = get_font(radius * 1.18, "black")
        draw_text_glow(
            draw,
            (cx, cy - radius * 0.03),
            "K",
            font,
            TEXT,
            letter_alpha,
            glow=CYAN,
            glow_alpha=int(110 * letter_alpha / 255.0),
        )


def draw_scene1_title(overlay, t):
    if t > 3.85:
        return
    slide = ease_out_cubic(clamp01((t - 0.10) / 1.15))
    appear = clamp01((t - 0.10) / 0.70)
    fade = clamp01((3.55 - t) / 0.55) if t > 3.0 else 1.0
    alpha = appear * fade
    if alpha <= 0:
        return

    lines = ("Я НАПИСАЛ СВОЕГО", "ИИ-ШТУРМАНА")
    font = fit_font(lines[0], 960, 92, 62, "black", max_lines=1)
    line_height = int(font.size * 1.12)
    top = lerp(-330.0, 226.0, slide)
    draw = ImageDraw.Draw(overlay)
    for index, line in enumerate(lines):
        draw_text_glow(
            draw,
            (W / 2.0, top + index * line_height),
            line,
            font,
            TEXT,
            int(255 * alpha),
            glow=PURPLE,
            glow_alpha=int(80 * alpha),
        )


# ---------------------------------------------------------------------------
# Сцена 2: кольца, эквалайзер и карточка чата
# ---------------------------------------------------------------------------
def draw_sound_rings(overlay, cx, cy, radius, alpha, t):
    if alpha <= 0:
        return
    level = env_at(t)
    draw = ImageDraw.Draw(overlay)
    for index in range(3):
        phase = ((t * 0.82 + index / 3.0) % 1.0)
        ring_radius = radius + 20 + phase * (185 + 95 * level)
        ring_alpha = int((70 + 85 * level) * (1.0 - phase) * alpha)
        if ring_alpha <= 0:
            continue
        color = CYAN if index % 2 == 0 else PURPLE
        draw.ellipse(
            [cx - ring_radius, cy - ring_radius,
             cx + ring_radius, cy + ring_radius],
            outline=color + (max(0, int(ring_alpha * 0.28)),),
            width=7,
        )
        draw.ellipse(
            [cx - ring_radius, cy - ring_radius,
             cx + ring_radius, cy + ring_radius],
            outline=color + (ring_alpha,),
            width=2,
        )


def draw_equalizer(overlay, cx, cy, radius, alpha, t):
    if alpha <= 0:
        return
    level = env_at(t)
    draw = ImageDraw.Draw(overlay)
    bars = 64
    inner = radius + 28
    for index in range(bars):
        angle = math.tau * index / bars + 0.10 * math.sin(t * 0.6)
        wobble = 0.5 + 0.5 * math.sin(t * 9.4 + index * 0.55)
        texture = 0.70 + 0.30 * math.sin(index * 12.9898)
        length = (7.0 + 66.0 * level) * (0.32 + 0.68 * wobble) * texture
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        x1 = cx + cos_a * inner
        y1 = cy + sin_a * inner
        x2 = cx + cos_a * (inner + length)
        y2 = cy + sin_a * (inner + length)
        color = mix(PURPLE, CYAN, (sin_a + 1.0) / 2.0)
        draw.line(
            [(x1, y1), (x2, y2)],
            fill=color + (int(70 * alpha),),
            width=8,
        )
        draw.line(
            [(x1, y1), (x2, y2)],
            fill=color + (int(215 * alpha),),
            width=4,
        )


def draw_chat_card(overlay, t):
    appear = smooth(clamp01((t - 3.75) / 0.55))
    leave = smooth(clamp01((t - 10.45) / 0.65))
    alpha = appear * (1.0 - leave)
    if alpha <= 0.01:
        return

    card_w, card_h = 900, 300
    slide = lerp(320.0, 0.0, ease_out_cubic(clamp01((t - 3.75) / 0.70)))
    x = (W - card_w) / 2.0
    y = 1245.0 + slide - 150.0 * leave

    # Тень.
    shadow = Image.new("RGBA", (card_w + 80, card_h + 80), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [40, 40, 40 + card_w, 40 + card_h],
        radius=42,
        fill=(0, 0, 0, int(150 * alpha)),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(18))
    overlay.alpha_composite(shadow, (int(x - 40), int(y - 40)))

    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle(
        [x, y, x + card_w, y + card_h],
        radius=36,
        fill=CARD + (int(250 * alpha),),
        outline=CARD_LINE + (int(190 * alpha),),
        width=2,
    )
    # Аватар в карточке.
    draw.ellipse(
        [x + 30, y + 30, x + 88, y + 88],
        fill=(46, 31, 88, int(255 * alpha)),
        outline=CYAN + (int(220 * alpha),),
        width=2,
    )
    draw.text(
        (x + 59, y + 59),
        "K",
        font=get_font(30, "black"),
        fill=TEXT + (int(255 * alpha),),
        anchor="mm",
    )
    draw.text(
        (x + 106, y + 34),
        "Катя",
        font=get_font(36, "bold"),
        fill=TEXT + (int(255 * alpha),),
        anchor="la",
    )
    draw.text(
        (x + 106, y + 78),
        "ИИ-штурман онлайн",
        font=get_font(22, "reg"),
        fill=MUTED + (int(255 * alpha),),
        anchor="la",
    )

    # Зелёный бейдж GigaChat Pro.
    badge = smooth(clamp01((t - 6.15) / 0.35))
    if badge > 0:
        badge_w, badge_h = 208, 50
        bx = x + card_w - 40 - badge_w
        by = y + 34
        draw.rounded_rectangle(
            [bx, by, bx + badge_w, by + badge_h],
            radius=25,
            fill=GREEN + (int(235 * alpha * badge),),
        )
        draw.text(
            (bx + badge_w / 2.0, by + badge_h / 2.0 - 1),
            "GigaChat Pro",
            font=get_font(25, "bold"),
            fill=DARK + (int(255 * alpha * badge),),
            anchor="mm",
        )

    draw.line(
        [(x + 36, y + 112), (x + card_w - 36, y + 112)],
        fill=(46, 56, 80, int(190 * alpha)),
        width=2,
    )

    # Печатающийся текст.
    type_progress = clamp01((t - 4.25) / 2.10)
    visible = int(len(CHAT_TEXT) * type_progress)
    typed = CHAT_TEXT[:visible]
    font = get_font(43, "bold")
    lines = wrap_text(typed, font, card_w - 84)[:2]
    tx = x + 42
    ty = y + 140
    for index, line in enumerate(lines):
        draw.text(
            (tx, ty + index * 54),
            line,
            font=font,
            fill=TEXT + (int(255 * alpha),),
            anchor="la",
        )

    if t < 6.65 and lines:
        blink = 0.5 + 0.5 * math.sin(t * 11.0)
        if blink > 0.35:
            last_width = measure(font, lines[-1])[0]
            cursor_y = ty + (len(lines) - 1) * 54
            draw.rectangle(
                [tx + last_width + 5, cursor_y + 4,
                 tx + last_width + 18, cursor_y + 46],
                fill=CYAN + (int(210 * alpha),),
            )


# ---------------------------------------------------------------------------
# Сцена 3: кнопка и ссылка
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def gradient_base():
    width, height = 920, 210
    xs = np.linspace(0.0, 1.0, width)
    array = np.zeros((height, width, 4), dtype=np.uint8)
    for channel in range(3):
        row = np.clip(
            PURPLE[channel] + (CYAN[channel] - PURPLE[channel]) * xs,
            0,
            255,
        ).astype(np.uint8)
        array[..., channel] = row[None, :]
    array[..., 3] = 255
    image = Image.fromarray(array, "RGBA")
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, width - 1, height - 1], radius=52, fill=255
    )
    image.putalpha(mask)
    return image


def draw_cta(overlay, t):
    progress = clamp01((t - 10.85) / 0.75)
    if progress <= 0:
        return
    alpha = smooth(clamp01((t - 10.85) / 0.45))
    scale = lerp(0.72, 1.0, ease_out_back(progress))
    button_w = int(920 * scale)
    button_h = int(206 * scale)
    cx, cy = W // 2, 1045
    x0 = cx - button_w // 2
    y0 = cy - button_h // 2
    pulse = 0.5 + 0.5 * math.sin((t - 10.85) * 3.2)

    # Неоновое свечение вокруг кнопки.
    glow_w = int(button_w * 1.30)
    glow_h = int(button_h * 1.80)
    glow = Image.new("RGBA", (glow_w, glow_h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    inset_x = (glow_w - button_w) // 2
    inset_y = (glow_h - button_h) // 2
    gd.rounded_rectangle(
        [inset_x, inset_y, inset_x + button_w, inset_y + button_h],
        radius=max(24, int(58 * scale)),
        fill=PURPLE + (int((55 + 80 * pulse) * alpha),),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(30))
    overlay.alpha_composite(glow, (cx - glow_w // 2, cy - glow_h // 2))

    # Градиентная рамка.
    gradient = gradient_base().resize(
        (button_w, button_h), Image.Resampling.BILINEAR
    )
    overlay.alpha_composite(gradient, (x0, y0))

    draw = ImageDraw.Draw(overlay)
    inset = max(5, int(7 * scale))
    draw.rounded_rectangle(
        [x0 + inset, y0 + inset,
         x0 + button_w - inset, y0 + button_h - inset],
        radius=max(20, int(46 * scale)),
        fill=(13, 11, 28, int(250 * alpha)),
    )

    # Пульсирующий блик.
    shine = Image.new("RGBA", (button_w, button_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shine)
    band = int(button_w * 0.16)
    position = ((t - 10.85) * 0.42) % 1.35 - 0.15
    bx = int(position * button_w)
    skew = int(button_h * 0.70)
    sd.polygon(
        [(bx, 0), (bx + band, 0),
         (bx + band - skew, button_h), (bx - skew, button_h)],
        fill=(255, 255, 255, int(85 * alpha)),
    )
    mask = Image.new("L", (button_w, button_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, button_w - 1, button_h - 1],
        radius=max(20, int(46 * scale)),
        fill=255,
    )
    shine.putalpha(
        Image.composite(
            shine.getchannel("A"),
            Image.new("L", (button_w, button_h), 0),
            mask,
        )
    )
    overlay.alpha_composite(shine, (x0, y0))

    # Текст кнопки.
    title_font = get_font(64 * scale, "black")
    sub_font = get_font(40 * scale, "bold")
    draw_text_glow(
        draw,
        (cx, cy - int(34 * scale)),
        CTA_TITLE,
        title_font,
        TEXT,
        int(255 * alpha),
        glow=PURPLE,
        glow_alpha=int(100 * alpha),
    )
    draw.text(
        (cx, cy + int(38 * scale)),
        CTA_SUB,
        font=sub_font,
        fill=CYAN + (int(255 * alpha),),
        anchor="mm",
    )


def draw_handle(overlay, t):
    alpha = smooth(clamp01((t - 11.55) / 0.60))
    if alpha <= 0:
        return
    font = get_font(36, "bold")
    pre_w = measure(font, HANDLE_PRE)[0]
    at_w = measure(font, HANDLE_AT)[0]
    total = pre_w + at_w
    x = W / 2.0 - total / 2.0
    y = 1792
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle(
        [x - 26, y - 28, x + total + 26, y + 28],
        radius=28,
        fill=(8, 10, 18, int(175 * alpha)),
        outline=(46, 56, 80, int(120 * alpha)),
        width=1,
    )
    draw.text(
        (x, y),
        HANDLE_PRE,
        font=font,
        fill=TEXT + (int(245 * alpha),),
        anchor="lm",
    )
    draw.text(
        (x + pre_w, y),
        HANDLE_AT,
        font=font,
        fill=CYAN + (int(255 * alpha),),
        anchor="lm",
    )


# ---------------------------------------------------------------------------
# Субтитры
# ---------------------------------------------------------------------------
def draw_subtitle(overlay, t):
    for start, end, text in SUBTITLES:
        if not (start <= t <= end):
            continue
        alpha = min(
            smooth((t - start) / 0.16),
            smooth((end - t) / 0.16),
        )
        if alpha <= 0:
            continue
        font = fit_font(text, 900, 58, 34, "black", max_lines=2)
        lines = wrap_text(text, font, 900)
        line_height = int(font.size * 1.12)
        widths = [measure(font, line)[0] for line in lines]
        pad_x, pad_y = 36, 22
        box_w = max(widths) + pad_x * 2
        box_h = line_height * len(lines) + pad_y * 2
        cx, cy = W / 2.0, 1660.0
        x0 = cx - box_w / 2.0
        y0 = cy - box_h / 2.0
        draw = ImageDraw.Draw(overlay)
        draw.rounded_rectangle(
            [x0, y0, x0 + box_w, y0 + box_h],
            radius=26,
            fill=(6, 8, 14, int(218 * alpha)),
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
# Генерация кадра
# ---------------------------------------------------------------------------
def make_frame(t):
    """Возвращает кадр (numpy RGB) для времени t в секундах."""
    frame = BACKGROUND.copy()
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    level = env_at(t)
    # Дыхание фона в такт голосу.
    paste_glow(
        overlay,
        PURPLE,
        W / 2.0,
        900.0,
        980,
        int(8 + 18 * level),
    )
    PARTICLES.draw(overlay, t)
    draw_avatar(overlay, t)
    draw_scene1_title(overlay, t)

    # Сцена 2.
    ring_alpha = smooth(clamp01((t - 3.50) / 0.70)) * (
        1.0 - smooth(clamp01((t - 10.40) / 0.65))
    )
    if ring_alpha > 0:
        cx, cy, radius = avatar_state(t)
        draw_sound_rings(overlay, cx, cy, radius, ring_alpha, t)
        draw_equalizer(overlay, cx, cy, radius, ring_alpha, t)
    draw_chat_card(overlay, t)

    # Сцена 3.
    draw_cta(overlay, t)
    draw_handle(overlay, t)
    draw_subtitle(overlay, t)

    result = Image.alpha_composite(frame, overlay)
    return np.asarray(result.convert("RGB"), dtype=np.uint8)


# ---------------------------------------------------------------------------
# Озвучка
# ---------------------------------------------------------------------------
AUDIO_DIR = Path(tempfile.gettempdir()) / "Katya" / "promo_audio"
GOOGLE_TTS_URL = "https://translate.google.com/translate_tts"
GOOGLE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0 Safari/537.36"
    )
}


def split_for_google(text, limit=155):
    words = text.split()
    chunks = []
    current = ""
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


def tts_edge(text, path):
    try:
        import edge_tts
    except Exception as error:
        print("   edge-tts недоступен:", error)
        return False

    async def synth():
        communicate = edge_tts.Communicate(
            text, VOICE_NAME, rate=VOICE_RATE
        )
        await communicate.save(str(path))

    for attempt in range(2):
        try:
            asyncio.run(asyncio.wait_for(synth(), timeout=16.0))
            if path.is_file() and path.stat().st_size > 800:
                return True
        except Exception as error:
            print("   edge-tts не ответил:", str(error)[:110])
        time.sleep(0.4)
    return False


def tts_google(text, path):
    try:
        import requests
    except Exception as error:
        print("   requests недоступен:", error)
        return False
    parts = []
    for chunk in split_for_google(text):
        try:
            response = requests.get(
                GOOGLE_TTS_URL,
                params={
                    "ie": "UTF-8",
                    "client": "tw-ob",
                    "tl": "ru",
                    "q": chunk,
                },
                headers=GOOGLE_HEADERS,
                timeout=(5, 25),
            )
        except Exception as error:
            print("   Google TTS не ответил:", str(error)[:110])
            return False
        if (
            not response.ok
            or len(response.content or b"") < 500
            or not (
                (response.content or b"")[:3] == b"ID3"
                or (response.content or b"")[:2]
                in (b"\xff\xfb", b"\xff\xf3")
                or "audio"
                in (response.headers.get("Content-Type") or "")
            )
        ):
            print("   Google TTS вернул не аудио")
            return False
        parts.append(response.content)
    if not parts:
        return False
    path.write_bytes(b"".join(parts))
    return path.stat().st_size > 800


def tts_system(text, path):
    try:
        import pyttsx3
    except Exception as error:
        print("   pyttsx3 недоступен:", error)
        return False
    try:
        engine = pyttsx3.init()
        engine.setProperty("rate", 180)
        for voice in engine.getProperty("voices"):
            name = (voice.name or "").lower()
            voice_id = (voice.id or "").lower()
            if (
                "russian" in name
                or "irina" in name
                or "ru-ru" in voice_id
            ):
                engine.setProperty("voice", voice.id)
                break
        engine.save_to_file(text, str(path))
        engine.runAndWait()
        try:
            engine.stop()
        except Exception:
            pass
        return path.is_file() and path.stat().st_size > 1000
    except Exception as error:
        print("   pyttsx3 не смог сохранить файл:", str(error)[:110])
        return False


def synth_line(text):
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(text.encode("utf-8")).hexdigest()[:18]
    for extension in ("mp3", "wav"):
        cached = AUDIO_DIR / ("%s.%s" % (key, extension))
        if cached.is_file() and cached.stat().st_size > 800:
            print("   из кэша:", cached.name)
            return cached

    mp3_path = AUDIO_DIR / ("%s.mp3" % key)
    if tts_edge(text, mp3_path):
        print("   голос: edge-tts Светлана")
        return mp3_path
    if tts_google(text, mp3_path):
        print("   голос: Google TTS")
        return mp3_path

    wav_path = AUDIO_DIR / ("%s.wav" % key)
    if tts_system(text, wav_path):
        print("   голос: системный pyttsx3")
        return wav_path

    raise RuntimeError("Не удалось синтезировать озвучку: %s" % text[:40])


def silent_wav(path, duration=DURATION):
    sample_rate = 22050
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * int(sample_rate * duration))
    return path


def compute_envelope(sources):
    """RMS-огибающая голоса, по одному значению на кадр видео."""
    sample_rate = 22050
    total = int(DURATION * sample_rate)
    mixed = np.zeros(total, dtype=np.float32)
    for start, path in sources:
        try:
            clip = AudioFileClip(str(path))
            try:
                array = clip.to_soundarray(fps=sample_rate)
            finally:
                clip.close()
        except Exception as error:
            print("   не удалось прочитать аудио для огибающей:", error)
            continue
        if array.ndim > 1:
            array = array.mean(axis=1)
        array = np.asarray(array, dtype=np.float32)
        offset = int(start * sample_rate)
        end = min(total, offset + len(array))
        if end > offset:
            mixed[offset:end] += array[: end - offset]

    hop = sample_rate // FPS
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
        return [0.0] * frames
    envelope = np.clip(envelope / peak * 1.15, 0.0, 1.0)

    # Быстрая атака и мягкое затухание — так эквалайзер живее.
    smoothed = np.zeros_like(envelope)
    previous = 0.0
    for index, value in enumerate(envelope):
        if value > previous:
            previous = float(value)
        else:
            previous = previous * 0.80 + float(value) * 0.20
        smoothed[index] = previous
    return smoothed.tolist()


def build_audio():
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    sources = []
    print("[1/3] Генерирую озвучку...")
    for index, (start, text) in enumerate(VOICE_LINES, 1):
        print("  %d/%d: %s" % (index, len(VOICE_LINES), text))
        try:
            path = synth_line(text)
        except Exception as error:
            print("   ОШИБКА озвучки:", error)
            continue
        sources.append((start, str(path)))

    if not sources:
        fallback = AUDIO_DIR / "silence.wav"
        silent_wav(fallback)
        sources = [(0.0, str(fallback))]
        print("   озвучка недоступна — ролик будет без голоса")

    clips = []
    for start, path in sources:
        try:
            clips.append(AudioFileClip(path).with_start(start))
        except Exception as error:
            print("   не удалось открыть аудио:", path, error)
    audio = CompositeAudioClip(clips) if clips else None
    if audio is not None:
        # Жёстко ограничиваем дорожку длиной ролика, чтобы хвост реплики
        # не растягивал итоговый mp4.
        audio = audio.with_duration(DURATION)
    envelope = compute_envelope(sources)
    return audio, envelope


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------
def render():
    out_path = Path(__file__).resolve().parent / OUT_NAME

    audio, envelope = build_audio()
    global FRAME_ENV
    FRAME_ENV = envelope

    print("[2/3] Рисую %d кадров %dx%d @ %d FPS..." % (
        int(DURATION * FPS), W, H, FPS
    ))
    video = VideoClip(make_frame, duration=DURATION)
    if audio is not None:
        video = video.with_audio(audio)
    # Фиксируем ровно 16 секунд независимо от длины аудио.
    video = video.with_duration(DURATION)

    print("[3/3] Кодирую H.264 + AAC...")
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
