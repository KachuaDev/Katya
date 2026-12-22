# -*- coding: utf-8 -*-
"""Общая конфигурация и тёмная тема пайплайна штурмана «Катя»."""
import json
import os
import time
import uuid
from dataclasses import dataclass, asdict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
IMAGES_DIR = os.path.join(DATASET_DIR, "images")
TRAIN_JSONL = os.path.join(DATASET_DIR, "train.jsonl")
MODELS_DIR = os.path.join(BASE_DIR, "models")
ADAPTER_DIR = os.path.join(MODELS_DIR, "adapter")
MERGED_DIR = os.path.join(MODELS_DIR, "merged")
GGUF_DIR = os.path.join(MODELS_DIR, "gguf")
TOOLS_DIR = os.path.join(BASE_DIR, "tools")

OLLAMA_HOST = "http://127.0.0.1:11434"
OLLAMA_MODEL = "katya-navigator:q4"
BASE_HF_MODEL = "Qwen/Qwen2.5-VL-3B-Instruct"
ALT_HF_MODEL = "HuggingFaceTB/SmolVLM-Instruct"

# Системный промпт штурмана: короткие тактические команды, без рассуждений.
SYSTEM_PROMPT = (
    "Ты игровой штурман Катя. Смотри на скриншот и дай ОДНУ короткую "
    "тактическую команду по-русски (2–6 слов), что делать прямо сейчас. "
    "Учитывай опасность, направление и масштаб. Примеры: "
    "«Монстр близко справа, присядь и выключи фонарик», "
    "«Прыгай влево, займи укрытие», «Отступай назад, перезаряди». "
    "Если на экране не игра (рабочий стол, браузер, меню паузы) или "
    "ситуация не изменилась — ответь строго: ПАУЗА. Без рассуждений."
)

USER_QUESTION = "Что делать прямо сейчас? Дай одну короткую тактическую команду."

DARK_THEME = {
    "bg": "#0d1017",
    "card": "#151a24",
    "card2": "#1b2230",
    "line": "#283142",
    "text": "#e8edf7",
    "muted": "#8b97ad",
    "accent": "#6c8cff",
    "accent2": "#8aa3ff",
    "green": "#2ed573",
    "red": "#ff5f6d",
    "amber": "#ffb84d",
    "entry_bg": "#0a0d14",
}


@dataclass
class DatasetEntry:
    image: str
    command: str
    timestamp: float
    source: str = "keyboard"  # "keyboard" | "whisper"
    id: str = ""


def ensure_dirs():
    for folder in (DATASET_DIR, IMAGES_DIR, MODELS_DIR, ADAPTER_DIR, MERGED_DIR, GGUF_DIR, TOOLS_DIR):
        os.makedirs(folder, exist_ok=True)


def make_entry(image_path, command, source="keyboard"):
    """Формирует запись в формате диалогов VLM (LLaMA-Factory / Unsloth / ms-swift)."""
    rel_image = os.path.relpath(image_path, BASE_DIR).replace("\\", "/")
    return DatasetEntry(
        image=rel_image,
        command=(command or "").strip(),
        timestamp=time.time(),
        source=source,
        id=uuid.uuid4().hex[:12],
    )


def entry_to_jsonl(entry: DatasetEntry):
    """user: <image> + вопрос -> assistant: тактическая команда."""
    return {
        "id": entry.id,
        "timestamp": entry.timestamp,
        "source": entry.source,
        "images": [entry.image],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "<image>\n" + USER_QUESTION},
            {"role": "assistant", "content": entry.command},
        ],
    }


def load_jsonl(path=TRAIN_JSONL):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def save_jsonl(rows, path=TRAIN_JSONL):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def append_jsonl(row, path=TRAIN_JSONL):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
