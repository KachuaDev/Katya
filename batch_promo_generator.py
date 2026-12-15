#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Пакетный генератор 15 вертикальных рекламных роликов для Кати 3.0.

Запуск:
    python batch_promo_generator.py
    python batch_promo_generator.py --only 1 --out promo_pack_test
"""

from __future__ import annotations

import argparse
import hashlib
import math
import re
import shutil
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from moviepy import AudioFileClip, CompositeAudioClip, VideoClip

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import make_promo_2 as base  # noqa: E402
from promo_pack_data import PALETTES, SCENARIOS  # noqa: E402

W, H = 1080, 1920
FPS = 30
DURATION = 16.5
SAMPLE_RATE = 24000
HANDLE = "t.me/KatyaAibrain"
TELEGRAM_URL = "https://t.me/KatyaAibrain"
CLOSE_SPEECH = "Катя 3.0 уже ждет тебя в Телеграме, забирай"
CLOSE_SUB = "КАТЯ 3.0 УЖЕ ЖДЁТ ТЕБЯ В ТЕЛЕГРАМЕ — ЗАБИРАЙ!"
LINK_SUB = "ССЫЛКА В ТЕЛЕГРАМЕ: T.ME/KATYAAIBRAIN"

VOICE_AUTHOR = base.VOICE_AUTHOR
RATE_AUTHOR = base.RATE_AUTHOR
VOICE_KATYA = base.VOICE_KATYA
RATE_KATYA = base.RATE_KATYA

CURRENT = {}
ENV = []
TIMELINE = []
SUBS = []
CARD_IMAGES = []

TMP_ROOT = Path(tempfile.gettempdir()) / "Katya" / "batch_promo_tmp"


def env_at(t):
    if not ENV:
        return 0.0
    index = int(round(t * FPS))
    index = max(0, min(len(ENV) - 1, index))
    return ENV[index]


# ---------------------------------------------------------------------------
# Фон
# ---------------------------------------------------------------------------
@lru_cache(maxsize=8)
def bg_image(palette_index):
    pal = PALETTES[palette_index]
    image = Image.new("RGBA", (W, H), pal["bg"] + (255,))
    small = Image.new("RGBA", (W // 4, H // 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(small)
    sw, sh = small.size
    draw.ellipse([-sw * 0.50, -sh * 0.15, sw * 0.75, sh * 0.55],
                 fill=pal["primary"] + (100,))
    draw.ellipse([sw * 0.45, sh * 0.30, sw * 1.50, sh * 1.00],
                 fill=pal["secondary"] + (72,))
    draw.ellipse([sw * 0.10, sh * 0.64, sw * 0.92, sh * 1.20],
                 fill=pal["accent"] + (46,))
    small = small.filter(ImageFilter.GaussianBlur(38))
    image.alpha_composite(small.resize((W, H), Image.Resampling.BILINEAR))

    grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    step = 64
    for x in range(0, W + step, step):
        alpha = 20 if (x // step) % 4 == 0 else 8
        gd.line([(x, 0), (x, H)], fill=pal["secondary"] + (alpha,), width=1)
    for y in range(0, H + step, step):
        alpha = 20 if (y // step) % 4 == 0 else 8
        gd.line([(0, y), (W, y)], fill=pal["secondary"] + (alpha,), width=1)
    image.alpha_composite(grid.filter(ImageFilter.GaussianBlur(1.2)))

    ys = np.linspace(0.0, 1.0, H)[:, None]
    edge = np.clip((np.abs(ys - 0.5) - 0.28) * 2.6, 0.0, 1.0) ** 1.6
    alpha = (edge * 120.0).astype(np.uint8)
    dark = np.zeros((H, W, 4), dtype=np.uint8)
    dark[..., 0:3] = pal["bg"]
    dark[..., 3] = alpha
    image.alpha_composite(Image.fromarray(dark, "RGBA"))
    return image


# ---------------------------------------------------------------------------
# Заголовок сверху
# ---------------------------------------------------------------------------
def draw_heading(overlay, t):
    sc = CURRENT
    pal = PALETTES[sc["palette"]]
    appear = base.smooth(base.clamp01((t - 0.05) / 0.50))
    if appear <= 0:
        return
    slide = (1.0 - base.ease_out_cubic(appear)) * 70.0
    draw = ImageDraw.Draw(overlay)
    base.draw_spaced(
        draw, (W / 2, 92 + slide), "КАТЯ 3.0 • НЕЙРО-ПОМОЩНИК",
        base.get_font(21, "bold"), pal["secondary"],
        alpha=int(210 * appear), spacing=4,
    )
    font = sc["_title_font"]
    y = 148 + slide
    for line in sc["_title_lines"]:
        base.draw_text_glow(
            draw, (W / 2, y), line, font, pal["text"], int(255 * appear),
            glow=pal["primary"], glow_alpha=int(95 * appear),
        )
        y += int(font.size * 1.04)
    if appear > 0.2:
        width = int(230 * appear)
        draw.rounded_rectangle(
            [W / 2 - width / 2, y + 8, W / 2 + width / 2, y + 13],
            radius=3, fill=pal["accent"] + (int(220 * appear),),
        )


# ---------------------------------------------------------------------------
# Сфера
# ---------------------------------------------------------------------------
SPHERE_CY = 620.0


def draw_sphere(overlay, t):
    fade = 1.0 - base.smooth(base.clamp01((t - 4.75) / 0.50))
    if fade <= 0:
        return
    sc = CURRENT
    pal = PALETTES[sc["palette"]]
    appear = base.ease_out_back(base.clamp01(t / 0.90))
    radius = 148.0 * appear * (1.0 + 0.022 * math.sin(t * 2.8))
    if radius < 2:
        return
    cx = W / 2.0
    cy = SPHERE_CY + 7.0 * math.sin(t * 1.3)
    level = env_at(t)
    alpha = int(255 * fade)

    base.paste_glow(overlay, pal["primary"], cx, cy, int(radius * 5.8),
                    int((42 + 52 * level) * fade))
    base.paste_glow(overlay, pal["secondary"], cx, cy, int(radius * 3.2),
                    int(95 * fade))

    draw = ImageDraw.Draw(overlay)
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                 fill=(10, 12, 20, alpha))
    orb = base.scaled_glow(
        base.mix(pal["primary"], pal["secondary"], 0.25),
        int(radius * 2.0), 0.75,
    ).copy()
    orb = base.apply_alpha(orb, 0.92 * fade)
    overlay.alpha_composite(orb, (int(cx - radius), int(cy - radius)))
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                 outline=pal["secondary"] + (alpha,),
                 width=max(3, int(radius * 0.035)))
    draw.ellipse([cx - radius * 0.84, cy - radius * 0.84,
                  cx + radius * 0.84, cy + radius * 0.84],
                 outline=(220, 240, 255, int(55 * fade)), width=2)

    orbit = Image.new("RGBA", (int(radius * 4), int(radius * 4)),
                      (0, 0, 0, 0))
    od = ImageDraw.Draw(orbit)
    rr = radius * 2.0
    od.arc([int(rr - radius * 1.6), int(rr - radius * 0.45),
            int(rr + radius * 1.6), int(rr + radius * 0.45)],
           190 + t * 22, 340 + t * 22,
           fill=pal["accent"] + (int(80 * fade),), width=2)
    overlay.alpha_composite(orbit, (int(cx - rr), int(cy - rr)))

    letter_alpha = int(alpha * base.smooth(base.clamp01((t - 0.50) / 0.60)))
    if letter_alpha > 0:
        base.draw_text_glow(
            draw, (cx, cy - radius * 0.02), "К",
            base.get_font(radius * 1.12, "black"), pal["text"],
            letter_alpha, glow=pal["secondary"],
            glow_alpha=int(110 * fade),
        )


# ---------------------------------------------------------------------------
# Карточки команд
# ---------------------------------------------------------------------------
def build_card_images(sc):
    pal = PALETTES[sc["palette"]]
    colors = (pal["primary"], pal["secondary"], pal["accent"])
    images = []
    for index, (label, caption) in enumerate(sc["cards"]):
        color = colors[index % 3]
        image = Image.new("RGBA", (780, 122), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle(
            [0, 0, 779, 121], radius=28, fill=pal["card"] + (250,),
            outline=color + (230,), width=3,
        )
        draw.rounded_rectangle([0, 0, 8, 121], radius=4,
                               fill=color + (255,))
        draw.ellipse([34, 23, 110, 99], fill=color + (40,),
                     outline=color + (230,), width=2)
        draw.text((72, 61), str(index + 1),
                  font=base.get_font(34, "black"),
                  fill=color + (255,), anchor="mm")
        font = base.fit_font(label, 520, 34, 24, "bold", max_lines=1)
        draw.text((134, 42), label, font=font, fill=pal["text"] + (255,),
                  anchor="lm")
        draw.text((135, 84), caption, font=base.get_font(19, "reg"),
                  fill=pal["muted"] + (245,), anchor="lm")
        draw.text((742, 61), "›", font=base.get_font(44, "bold"),
                  fill=color + (220,), anchor="mm")
        images.append(image)
    return images


def draw_cards(overlay, t):
    fade = 1.0 - base.smooth(base.clamp01((t - 4.70) / 0.50))
    if fade <= 0:
        return
    sc = CURRENT
    pal = PALETTES[sc["palette"]]
    colors = (pal["primary"], pal["secondary"], pal["accent"])
    for index, image in enumerate(CARD_IMAGES):
        delay = 0.42 + index * 0.17
        progress = base.clamp01((t - delay) / 0.78)
        if progress <= 0:
            continue
        eased = base.ease_out_back(progress)
        scale = base.lerp(0.22, 1.0, eased)
        cx = base.lerp(W / 2 + (index - 1) * 55.0, W / 2, eased)
        cy = base.lerp(SPHERE_CY, 1066.0 + index * 130.0, eased)
        alpha = base.smooth(base.clamp01(progress * 1.8)) * fade
        width = int(780 * scale)
        height = int(122 * scale)
        if width < 10 or height < 4:
            continue
        card = base.apply_alpha(
            image.resize((width, height), Image.Resampling.LANCZOS), alpha
        )
        base.paste_glow(overlay, colors[index % 3], cx, cy,
                        int(820 * scale), int(30 * alpha))
        overlay.alpha_composite(
            card, (int(cx - width / 2), int(cy - height / 2))
        )


# ---------------------------------------------------------------------------
# Окно «Кати 3.0»
# ---------------------------------------------------------------------------
WIN_W, WIN_H, WIN_CY = 900, 730, 690


def check_times():
    if len(TIMELINE) > 1:
        start, duration = TIMELINE[1]
    else:
        start, duration = 4.90, 4.00
    return [start + duration * fraction for fraction in (0.10, 0.48, 0.84)]


def typing_window():
    if len(TIMELINE) > 1:
        start, duration = TIMELINE[1]
    else:
        start, duration = 4.90, 4.00
    return start + duration * 0.52, 2.25


@lru_cache(maxsize=1)
def window_shadow():
    image = Image.new("RGBA", (WIN_W + 120, WIN_H + 120), (0, 0, 0, 0))
    ImageDraw.Draw(image).rounded_rectangle(
        [60, 60, 60 + WIN_W, 60 + WIN_H], radius=40, fill=(0, 0, 0, 165)
    )
    return image.filter(ImageFilter.GaussianBlur(26))


@lru_cache(maxsize=8)
def gradient_image(palette_index, width, height):
    pal = PALETTES[palette_index]
    xs = np.linspace(0.0, 1.0, width)
    array = np.zeros((height, width, 4), dtype=np.uint8)
    for channel in range(3):
        row = np.clip(
            pal["primary"][channel]
            + (pal["secondary"][channel] - pal["primary"][channel]) * xs,
            0, 255,
        ).astype(np.uint8)
        array[..., channel] = row[None, :]
    array[..., 3] = 255
    return Image.fromarray(array, "RGBA")


def draw_check(draw, cx, cy, status, t):
    if status == "done":
        draw.ellipse([cx - 24, cy - 24, cx + 24, cy + 24],
                     fill=(52, 211, 153, 245))
        draw.line([(cx - 10, cy + 1), (cx - 3, cy + 9), (cx + 12, cy - 8)],
                  fill=(8, 20, 16, 255), width=5, joint="curve")
    elif status == "active":
        pulse = 0.5 + 0.5 * math.sin(t * 7.0)
        draw.ellipse([cx - 26, cy - 26, cx + 26, cy + 26],
                     outline=(34, 211, 238, int(90 + 120 * pulse)), width=2)
        draw.ellipse([cx - 20, cy - 20, cx + 20, cy + 20],
                     outline=(34, 211, 238, 235), width=3)
        draw.ellipse([cx - 6, cy - 6, cx + 6, cy + 6],
                     fill=(34, 211, 238, 235))
    else:
        draw.ellipse([cx - 22, cy - 22, cx + 22, cy + 22],
                     outline=(64, 74, 102, 230), width=3)


def window_image(t):
    sc = CURRENT
    pal = PALETTES[sc["palette"]]
    image = Image.new("RGBA", (WIN_W, WIN_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [0, 0, WIN_W - 1, WIN_H - 1], radius=34,
        fill=pal["card"] + (252,), outline=pal["line"] + (230,), width=2,
    )
    image.alpha_composite(gradient_image(sc["palette"], WIN_W - 4, 5), (2, 0))

    draw.ellipse([30, 20, 100, 90],
                 fill=base.mix(pal["primary"], (0, 0, 0), 0.55) + (255,),
                 outline=pal["secondary"] + (240,), width=3)
    draw.text((65, 55), "К", font=base.get_font(36, "black"),
              fill=pal["text"] + (255,), anchor="mm")
    draw.text((118, 28), "Катя 3.0", font=base.get_font(38, "black"),
              fill=pal["text"] + (255,), anchor="la")
    draw.text((120, 74), "онлайн • голосовой режим",
              font=base.get_font(20, "reg"),
              fill=pal["muted"] + (255,), anchor="la")
    pulse = 0.5 + 0.5 * math.sin(t * 4.0)
    draw.ellipse([WIN_W - 54, 40, WIN_W - 32, 62],
                 fill=pal["green"] + (int(210 + 45 * pulse),))
    draw.line([(26, 110), (WIN_W - 26, 110)],
              fill=pal["line"] + (220,), width=2)

    # Эквалайзер.
    draw.rounded_rectangle([22, 124, WIN_W - 22, 230], radius=20,
                           fill=(8, 11, 18, 255),
                           outline=pal["line"] + (225,), width=2)
    level = env_at(t)
    bars = 24
    bar_w = 13
    left, right, baseline = 40, WIN_W - 40, 216
    gap = (right - left - bars * bar_w) / (bars - 1)
    for index in range(bars):
        wobble = 0.5 + 0.5 * math.sin(t * 8.4 + index * 0.62)
        texture = 0.72 + 0.28 * math.sin(index * 12.9898)
        idle = 8.0 + 7.0 * (0.5 + 0.5 * math.sin(t * 2.3 + index * 0.55))
        active = 55.0 * level * (0.34 + 0.66 * wobble)
        height = max(5, int((idle + active) * texture))
        x = left + index * (bar_w + gap)
        color = base.mix(pal["primary"], pal["secondary"],
                         index / (bars - 1))
        draw.rounded_rectangle(
            [x, baseline - height, x + bar_w, baseline],
            radius=bar_w // 2, fill=color + (235,),
        )

    # Чек-лист.
    times = check_times()
    for index, (label, _caption) in enumerate(sc["cards"]):
        row_cy = 272 + index * 78
        moment = times[index]
        if t >= moment:
            status = "done"
        elif t >= moment - 0.40:
            status = "active"
        else:
            status = "pending"
        draw_check(draw, 66, row_cy, status, t)
        color = pal["muted"] + (165,) if status == "pending" \
            else pal["text"] + (255,)
        font = base.fit_font(label, WIN_W - 250, 30, 22, "bold",
                             max_lines=1)
        draw.text((104, row_cy), label, font=font, fill=color,
                  anchor="lm")
        if status == "done":
            draw.text((WIN_W - 40, row_cy), "готово",
                      font=base.get_font(18, "bold"),
                      fill=pal["green"] + (240,), anchor="rm")
        elif status == "active":
            draw.text((WIN_W - 40, row_cy), "выполняю…",
                      font=base.get_font(18, "bold"),
                      fill=pal["secondary"] + (240,), anchor="rm")

    # Чат с печатающимся ответом.
    draw.rounded_rectangle([22, 512, WIN_W - 22, 702], radius=20,
                           fill=(8, 11, 18, 255),
                           outline=pal["line"] + (225,), width=2)
    draw.text((40, 526), "КАТЯ", font=base.get_font(17, "bold"),
              fill=pal["secondary"] + (225,), anchor="la")
    type_start, type_duration = typing_window()
    progress = base.clamp01((t - type_start) / type_duration)
    visible = int(len(sc["chat"]) * progress)
    typed = sc["chat"][:visible]
    font = base.get_font(29, "bold")
    lines = base.wrap_text(typed, font, WIN_W - 84)[:3]
    line_height = 38
    for index, line in enumerate(lines):
        draw.text((40, 558 + index * line_height), line, font=font,
                  fill=pal["text"] + (255,), anchor="la")
    if progress < 1.0 and lines:
        blink = 0.5 + 0.5 * math.sin(t * 10.0)
        if blink > 0.35:
            last_w = base.measure(font, lines[-1])[0]
            cursor_y = 558 + (len(lines) - 1) * line_height
            draw.rectangle(
                [40 + last_w + 4, cursor_y + 3,
                 40 + last_w + 16, cursor_y + 33],
                fill=pal["secondary"] + (215,),
            )

    success = base.smooth(base.clamp01((t - times[-1] - 0.18) / 0.50))
    if success > 0:
        glow = 0.5 + 0.5 * math.sin(t * 3.4)
        draw.rounded_rectangle(
            [2, 2, WIN_W - 3, WIN_H - 3], radius=33,
            outline=pal["green"] + (int((55 + 75 * glow) * success),),
            width=4,
        )
    return image


def draw_window(overlay, t):
    appear = base.smooth(base.clamp01((t - 4.05) / 0.65))
    leave = base.smooth(base.clamp01((t - 10.95) / 0.45))
    alpha = appear * (1.0 - leave)
    if alpha <= 0.01:
        return
    zoom = 1.0 + 0.06 * base.smooth(base.clamp01((t - 8.30) / 2.20))
    scale = base.lerp(0.86, 1.0, base.ease_out_cubic(appear))
    scale *= zoom * base.lerp(1.0, 1.08, leave)

    shadow = window_shadow()
    shadow = shadow.resize(
        (int(shadow.width * scale), int(shadow.height * scale)),
        Image.Resampling.BILINEAR,
    )
    overlay.alpha_composite(
        base.apply_alpha(shadow, alpha * 0.70),
        (int(W / 2 - shadow.width / 2),
         int(WIN_CY - shadow.height / 2 + 8)),
    )
    image = window_image(t)
    width = int(WIN_W * scale)
    height = int(WIN_H * scale)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    overlay.alpha_composite(
        base.apply_alpha(image, alpha),
        (int(W / 2 - width / 2), int(WIN_CY - height / 2)),
    )


# ---------------------------------------------------------------------------
# Финал: логотип, кнопка, Telegram
# ---------------------------------------------------------------------------
@lru_cache(maxsize=8)
def logo_image(palette_index):
    pal = PALETTES[palette_index]
    width, height = 1040, 310
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    text = "КАТЯ 3.0"
    font = base.fit_font(text, 1000, 196, 140, "black", max_lines=1)
    base.draw_text_glow(draw, (width / 2, 120), text, font, pal["text"],
                        255, glow=pal["primary"], glow_alpha=100)
    base.draw_text_glow(draw, (width / 2, 120), text, font, pal["text"],
                        255, glow=pal["secondary"], glow_alpha=45)
    base.draw_spaced(draw, (width / 2, 248), "ТВОЙ ИИ-ШТУРМАН",
                     base.get_font(32, "bold"), pal["secondary"],
                     alpha=235, spacing=9)
    line = gradient_image(palette_index, 560, 4)
    image.alpha_composite(line, (int(width / 2 - 280), 286))
    return image


@lru_cache(maxsize=8)
def cta_image(palette_index):
    pal = PALETTES[palette_index]
    width, height = 820, 170
    image = gradient_image(palette_index, width, height).copy()
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, width - 1, height - 1], radius=46, fill=255
    )
    image.putalpha(mask)
    inner = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(inner).rounded_rectangle(
        [6, 6, width - 7, height - 7], radius=40, fill=(12, 10, 26, 255)
    )
    image.alpha_composite(inner)
    draw = ImageDraw.Draw(image)
    text = "СКАЧАТЬ БЕСПЛАТНО"
    font = base.fit_font(text, width - 100, 50, 34, "black", max_lines=1)
    base.draw_text_glow(draw, (width / 2, height / 2 + 2), text, font,
                        pal["text"], 255, glow=pal["secondary"],
                        glow_alpha=60)
    return image


@lru_cache(maxsize=8)
def telegram_image(palette_index):
    pal = PALETTES[palette_index]
    width, height = 760, 118
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [0, 0, width - 1, height - 1], radius=30,
        fill=(9, 13, 22, 246), outline=pal["secondary"] + (225,), width=2,
    )
    draw.polygon([(44, 60), (104, 30), (80, 96), (67, 73)],
                 fill=pal["secondary"] + (245,))
    draw.polygon([(67, 73), (80, 96), (90, 77)],
                 fill=base.mix(pal["secondary"], (0, 0, 0), 0.55) + (240,))
    draw.text((124, 34), "TELEGRAM", font=base.get_font(17, "bold"),
              fill=pal["muted"] + (235,), anchor="la")
    draw.text((124, 82), HANDLE, font=base.get_font(42, "black"),
              fill=pal["secondary"] + (255,), anchor="lm")
    return image


def draw_finale(overlay, t):
    sc = CURRENT
    pal = PALETTES[sc["palette"]]
    alpha = base.smooth(base.clamp01((t - 11.15) / 0.40))
    if alpha <= 0:
        return

    ring_alpha = alpha * (1.0 - base.smooth(
        base.clamp01((t - 13.40) / 0.90)))
    if ring_alpha > 0:
        draw = ImageDraw.Draw(overlay)
        for index in range(3):
            phase = ((t - 11.15) * 0.55 + index / 3.0) % 1.0
            radius = 170 + phase * 540
            ring = int((1.0 - phase) * 52 * ring_alpha)
            if ring > 0:
                color = pal["secondary"] if index % 2 == 0 \
                    else pal["primary"]
                draw.ellipse([W / 2 - radius, 455 - radius,
                              W / 2 + radius, 455 + radius],
                             outline=color + (ring,), width=3)

    zoom = base.ease_out_cubic(base.clamp01((t - 11.15) / 1.10))
    scale = base.lerp(0.62, 1.0, zoom)
    scale *= 1.0 + 0.006 * math.sin((t - 11.15) * 2.4)
    logo = logo_image(sc["palette"])
    width = int(logo.width * scale)
    height = int(logo.height * scale)
    base.paste_glow(overlay, pal["primary"], W / 2, 455,
                    int(1000 * scale), int(34 * alpha))
    overlay.alpha_composite(
        base.apply_alpha(
            logo.resize((width, height), Image.Resampling.LANCZOS), alpha
        ),
        (int(W / 2 - width / 2), int(455 - height / 2)),
    )

    progress = base.clamp01((t - 11.65) / 0.60)
    if progress > 0:
        button_alpha = base.smooth(base.clamp01((t - 11.65) / 0.35))
        button_scale = base.lerp(0.70, 1.0, base.ease_out_back(progress))
        width = int(820 * button_scale)
        height = int(170 * button_scale)
        pulse = 0.5 + 0.5 * math.sin((t - 11.65) * 3.4)
        base.paste_glow(overlay, pal["primary"], W / 2, 880,
                        int(width * 1.55),
                        int((46 + 42 * pulse) * button_alpha))
        button = base.apply_alpha(
            cta_image(sc["palette"]).resize(
                (width, height), Image.Resampling.LANCZOS
            ), button_alpha,
        )
        overlay.alpha_composite(
            button, (int(W / 2 - width / 2), int(880 - height / 2))
        )

    appear = base.smooth(base.clamp01((t - 12.25) / 0.45))
    if appear > 0:
        slide = base.lerp(65.0, 0.0, base.ease_out_cubic(appear))
        plate = base.apply_alpha(telegram_image(sc["palette"]), appear)
        overlay.alpha_composite(
            plate,
            (int(W / 2 - plate.width / 2),
             int(1115 + slide - plate.height / 2)),
        )
        draw = ImageDraw.Draw(overlay)
        draw.text((W / 2, int(1115 + slide + 84)),
                  "бесплатно • Windows 10/11",
                  font=base.get_font(23, "reg"),
                  fill=pal["muted"] + (int(220 * appear),), anchor="mm")


# ---------------------------------------------------------------------------
# Субтитры
# ---------------------------------------------------------------------------
def prepare_subtitle(start, end, text):
    font = base.fit_font(text, 920, 58, 30, "black", max_lines=3)
    lines = base.wrap_text(text, font, 920)
    line_height = int(font.size * 1.12)
    widths = [base.measure(font, line)[0] for line in lines]
    pad_x, pad_y = 34, 20
    return dict(
        start=start, end=end, font=font, lines=lines,
        line_height=line_height,
        box_w=max(widths) + pad_x * 2,
        box_h=line_height * len(lines) + pad_y * 2,
        pad_x=pad_x, pad_y=pad_y,
    )


def draw_subtitle(overlay, t):
    pal = PALETTES[CURRENT["palette"]]
    for sub in SUBS:
        if not (sub["start"] <= t <= sub["end"]):
            continue
        alpha = min(
            base.smooth((t - sub["start"]) / 0.14),
            base.smooth((sub["end"] - t) / 0.14),
        )
        if alpha <= 0:
            continue
        cx, cy = W / 2.0, 1700.0
        x0 = cx - sub["box_w"] / 2.0
        y0 = cy - sub["box_h"] / 2.0
        draw = ImageDraw.Draw(overlay)
        draw.rounded_rectangle(
            [x0, y0, x0 + sub["box_w"], y0 + sub["box_h"]], radius=26,
            fill=(6, 8, 14, int(224 * alpha)),
            outline=pal["secondary"] + (int(85 * alpha),), width=2,
        )
        for index, line in enumerate(sub["lines"]):
            draw.text(
                (cx, y0 + sub["pad_y"] + sub["line_height"] * index
                 + sub["line_height"] / 2.0),
                line, font=sub["font"],
                fill=pal["text"] + (int(255 * alpha),), anchor="mm",
            )


# ---------------------------------------------------------------------------
# Кадр
# ---------------------------------------------------------------------------
def make_frame(t):
    sc = CURRENT
    pal = PALETTES[sc["palette"]]
    frame = bg_image(sc["palette"]).copy()
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    level = env_at(t)
    base.paste_glow(overlay, pal["primary"], W / 2, 780, 1000,
                    int(10 + 22 * level))
    base.PARTICLES.draw(overlay, t)

    draw_heading(overlay, t)
    draw_sphere(overlay, t)
    draw_cards(overlay, t)
    draw_window(overlay, t)
    draw_finale(overlay, t)
    draw_subtitle(overlay, t)

    fade = base.smooth(base.clamp01((t - 16.10) / 0.40))
    if fade > 0:
        overlay.alpha_composite(
            Image.new("RGBA", (W, H), pal["bg"] + (int(255 * fade),))
        )
    result = Image.alpha_composite(frame, overlay)
    return np.asarray(result.convert("RGB"), dtype=np.uint8)


# ---------------------------------------------------------------------------
# Озвучка
# ---------------------------------------------------------------------------
def normalize_speech(text):
    text = text.replace("ё", "е").replace("Ё", "Е")
    text = text.replace("—", ",").replace("–", ",").replace("!", ".")
    text = text.replace("«", "").replace("»", "")
    return re.sub(r"\s+", " ", text).strip()


_EDGE_COOLDOWN_UNTIL = 0.0


def _edge_try(text, voice, rate, path, attempts=2, timeout=40.0):
    global _EDGE_COOLDOWN_UNTIL
    for attempt in range(attempts):
        wait = _EDGE_COOLDOWN_UNTIL - time.time()
        if wait > 0:
            time.sleep(min(wait, 20.0))
        ok = base._tts_edge_once(text, voice, rate, path, timeout=timeout)
        if ok:
            return True
        # Сервис edge-tts иногда режет соединения серией; даём паузу.
        _EDGE_COOLDOWN_UNTIL = time.time() + (8.0 if "Dmitry" in voice else 3.0)
        time.sleep(2.0 + 1.5 * attempt)
    return False


def _edge_chunked(text, voice, rate, workdir):
    chunks = base._split_for_chunks(text, 30)
    if len(chunks) < 2:
        return None
    pieces = []
    for index, chunk in enumerate(chunks):
        path = workdir / ("chunk_%02d.mp3" % index)
        if not _edge_try(chunk, voice, rate, path, attempts=1, timeout=30.0):
            return None
        pieces.append(base._trim_silence(base._read_mono(path)))
    gap = np.zeros(int(0.10 * SAMPLE_RATE), dtype=np.float32)
    combined = pieces[0]
    for piece in pieces[1:]:
        combined = np.concatenate([combined, gap, piece])
    return combined


def synth_line(text, voice, rate, workdir):
    speech = normalize_speech(text)
    tag = hashlib.sha1(
        ("%s|%s|%s" % (voice, rate, speech)).encode("utf-8")
    ).hexdigest()[:16]
    final_wav = workdir / ("%s.wav" % tag)
    if final_wav.is_file() and final_wav.stat().st_size > 2000:
        return final_wav, "кэш"
    mono = None
    used_rate = rate

    candidates = [rate]
    for candidate in ("+10%", "+12%", "+5%", "+0%"):
        if candidate not in candidates:
            candidates.append(candidate)

    # Edge-tts иногда отдаёт аудио через 15–20 секунд, поэтому таймаут
    # щедрый. Несколько проходов + паузы помогают пережить обрывы.
    for attempt_pass in range(3):
        for candidate in candidates:
            raw = workdir / ("raw_%s_%s_%d.mp3" % (
                tag, candidate.replace("+", "p").replace("%", ""),
                attempt_pass,
            ))
            if _edge_try(speech, voice, candidate, raw, attempts=1,
                         timeout=45.0):
                mono = base._read_mono(raw)
                used_rate = candidate
                break
        if mono is not None:
            break
        time.sleep(4.0 + 2.0 * attempt_pass)

    if mono is None:
        print("   пробую разбить фразу на куски…")
        mono = _edge_chunked(speech, voice, rate, workdir)
        if mono is not None:
            used_rate = rate + " (по кускам)"
    if mono is None:
        google_path = base._tts_google(speech)
        if google_path is not None:
            print("   голос: Google TTS (fallback)")
            mono = base._read_mono(google_path)
            used_rate = "google"
    if mono is None:
        system_path = base._tts_system(speech)
        if system_path is not None:
            print("   голос: системный pyttsx3 (fallback)")
            mono = base._read_mono(system_path)
            used_rate = "system"
    if mono is None:
        raise RuntimeError("Не удалось синтезировать: %s" % speech[:50])

    mono = base._trim_silence(np.asarray(mono, dtype=np.float32))
    base._write_wav(final_wav, mono)
    return final_wav, used_rate


def build_audio(sc, workdir, shared_dir):
    specs = (
        ("hook", sc["hook"], VOICE_AUTHOR, RATE_AUTHOR),
        ("demo", sc["demo"], VOICE_KATYA, RATE_KATYA),
        ("close", CLOSE_SPEECH, VOICE_AUTHOR, RATE_AUTHOR),
    )
    print("[озвучка]")
    paths = []
    durations = []
    for name, text, voice, rate in specs:
        print("  %s: %s" % (name, text[:58]))
        line_dir = shared_dir if name == "close" else workdir
        path, used = synth_line(text, voice, rate, line_dir)
        duration = len(base._read_mono(path)) / float(SAMPLE_RATE)
        print("   %s, %.2f с" % (used, duration))
        paths.append(path)
        durations.append(duration)
        time.sleep(1.2)  # мягкая пауза между запросами к edge-tts

    start1 = 0.20
    start2 = max(4.85, start1 + durations[0] + 0.30)
    start3 = max(11.35, start2 + durations[1] + 0.40)
    start3 = min(start3, DURATION - 0.30 - durations[2])
    start3 = max(start3, start2 + durations[1] + 0.22)
    starts = [start1, start2, start3]

    total = int(DURATION * SAMPLE_RATE)
    mixed = np.zeros(total, dtype=np.float32)
    arrays = [base._read_mono(path) for path in paths]
    for start, array in zip(starts, arrays):
        offset = int(start * SAMPLE_RATE)
        end = min(total, offset + len(array))
        if end > offset:
            mixed[offset:end] += array[: end - offset]

    frames = int(DURATION * FPS)
    hop = SAMPLE_RATE // FPS
    envelope = np.zeros(frames, dtype=np.float32)
    for index in range(frames):
        segment = mixed[index * hop: (index + 1) * hop]
        if len(segment):
            envelope[index] = float(np.sqrt(np.mean(segment ** 2)))
    peak = float(np.percentile(envelope, 95)) if frames else 0.0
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
        "%.2f+%.2f" % (start, duration) for start, duration in timeline
    ))
    return audio, envelope.tolist(), timeline, clips


def build_subs(sc, timeline):
    start1, duration1 = timeline[0]
    start2, duration2 = timeline[1]
    start3, duration3 = timeline[2]
    first_end = min(start1 + duration1 + 0.10, start2 - 0.10)
    second_end = min(start2 + duration2 + 0.10, start3 - 0.10)
    third_end = min(start3 + duration3 + 0.18, DURATION - 0.12)
    subs = [
        prepare_subtitle(start1 - 0.05, first_end, sc["hook"].upper()),
        prepare_subtitle(start2 - 0.08, second_end, sc["demo"].upper()),
        prepare_subtitle(start3 - 0.05, third_end, CLOSE_SUB),
    ]
    payoff_start = max(second_end + 0.12, start3 - 2.35)
    payoff_end = min(start3 - 0.15, payoff_start + 2.10)
    if payoff_end - payoff_start >= 0.65:
        subs.append(prepare_subtitle(payoff_start, payoff_end,
                                     sc["payoff"]))
    link_start = third_end + 0.10
    link_end = DURATION - 0.12
    if link_end - link_start >= 0.50:
        subs.append(prepare_subtitle(link_start, link_end, LINK_SUB))
    return subs


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------
def prepare_scenario(sc):
    font = base.fit_font(sc["title"], 960, 72, 44, "black", max_lines=2)
    sc["_title_font"] = font
    sc["_title_lines"] = base.wrap_text(sc["title"], font, 960)


def render_video(index, sc, out_dir, shared_dir):
    global ENV, TIMELINE, SUBS, CARD_IMAGES
    CURRENT.clear()
    CURRENT.update(sc)
    CARD_IMAGES = build_card_images(sc)

    workdir = TMP_ROOT / ("video_%02d_%d" % (index, int(time.time())))
    workdir.mkdir(parents=True, exist_ok=True)
    base.AUDIO_DIR = workdir
    audio = None
    clips = []
    video = None
    out_path = out_dir / ("video_%02d.mp4" % index)
    started = time.time()
    try:
        audio, envelope, timeline, clips = build_audio(
            sc, workdir, shared_dir
        )
        ENV = envelope
        TIMELINE = timeline
        SUBS = build_subs(sc, timeline)
        print("[рендер] %d кадров 1080x1920 @ %d FPS" % (
            int(DURATION * FPS), FPS))
        video = VideoClip(make_frame, duration=DURATION).with_audio(audio)
        video.write_videofile(
            str(out_path), fps=FPS, codec="libx264", audio_codec="aac",
            preset="veryfast", bitrate="5500k", audio_bitrate="160k",
            threads=max(2, (__import__("os").cpu_count() or 4) // 2),
            ffmpeg_params=["-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            logger=None,
        )
        size = out_path.stat().st_size if out_path.is_file() else 0
        print("[готово] %s — %.1f МБ за %.0f с" % (
            out_path.name, size / 1048576.0, time.time() - started))
    finally:
        for clip in [video, audio] + list(clips):
            if clip is not None:
                try:
                    clip.close()
                except Exception:
                    pass
        shutil.rmtree(workdir, ignore_errors=True)


def write_descriptions(out_dir, selected):
    lines = [
        "ПАКЕТ РЕКЛАМНЫХ РОЛИКОВ «КАТЯ 3.0»",
        "15 вертикальных видео 1080x1920, 30 FPS, 15–18 секунд",
        "Ссылка: %s" % TELEGRAM_URL,
        "",
    ]
    for index, sc in selected:
        lines.extend([
            "=" * 68,
            "%02d. %s" % (index, sc["title"]),
            "=" * 68,
            "",
            "ЗАГОЛОВОК:",
            sc["post_title"],
            sc["hashtags"],
            "",
            "ОПИСАНИЕ:",
            sc["description"],
            "",
            "Скачать Катю 3.0: %s" % TELEGRAM_URL,
            "Telegram: @KatyaAibrain",
            "",
            "ХЕШТЕГИ:",
            sc["hashtags"],
            "",
            "",
        ])
    path = out_dir / "descriptions.txt"
    path.write_text("\n".join(lines), encoding="utf-8")
    print("[тексты] %s" % path)


def preflight_close(shared_dir):
    """Пытаемся заранее синтезировать финальную реплику Дмитрия."""
    print("[preflight] проверяю голос автора для финала…")
    try:
        path, used = synth_line(CLOSE_SPEECH, VOICE_AUTHOR, RATE_AUTHOR,
                                shared_dir)
        dur = len(base._read_mono(path)) / float(SAMPLE_RATE)
        print("  финал: %s, %.2f с" % (used, dur))
    except Exception as error:
        print("  финал пока не готов: %s: %s" % (
            type(error).__name__, error))


def main():
    parser = argparse.ArgumentParser(
        description="Пакетная генерация 15 рекламных роликов Кати 3.0"
    )
    parser.add_argument("--only", type=int, default=0,
                        help="сгенерировать только один ролик (номер)")
    parser.add_argument("--from", dest="start", type=int, default=1,
                        help="начать с номера (по умолчанию 1)")
    parser.add_argument("--to", dest="end", type=int, default=15,
                        help="закончить номером (по умолчанию 15)")
    parser.add_argument("--out", default="promo_pack",
                        help="папка результата (по умолчанию promo_pack)")
    args = parser.parse_args()

    out_dir = SCRIPT_DIR / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    shared_dir = TMP_ROOT / "shared_close"
    shared_dir.mkdir(parents=True, exist_ok=True)

    if args.only:
        indices = [args.only]
    else:
        indices = list(range(args.start, args.end + 1))
    selected = [
        (index, SCENARIOS[index - 1])
        for index in indices if 1 <= index <= len(SCENARIOS)
    ]
    if not selected:
        print("Нет роликов в выбранном диапазоне.")
        return

    preflight_close(shared_dir)

    started = time.time()
    failed = []
    for position, (index, sc) in enumerate(selected, 1):
        prepare_scenario(sc)
        print("\n[%d/%d] video_%02d.mp4 — %s" % (
            position, len(selected), index, sc["title"]))
        try:
            render_video(index, sc, out_dir, shared_dir)
        except Exception as error:
            print("[ОШИБКА] video_%02d: %s: %s" % (
                index, type(error).__name__, error))
            failed.append(index)

    shutil.rmtree(shared_dir, ignore_errors=True)
    write_descriptions(out_dir, selected)
    print("\nПакет: %d/%d роликов, %.1f мин." % (
        len(selected) - len(failed), len(selected),
        (time.time() - started) / 60.0))
    if failed:
        print("Не удались: " + ", ".join("video_%02d" % i for i in failed))
        sys.exit(1)


if __name__ == "__main__":
    main()


