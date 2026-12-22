# Катя · Штурман Dataset / QLoRA / GGUF Pipeline

Полный локальный пайплайн создания собственной мультимодальной модели Штурмана
под «Катю 3.0»: сбор пар «скриншот → тактическая команда», 4-bit QLoRA-дообучение
VLM на 6 ГБ VRAM, слияние LoRA, квантование в GGUF Q4_K_M/Q5_K_M, регистрация
в Ollama как `katya-navigator:q4` и быстрый инференс в реальном времени.

## Состав

| Файл | Назначение |
|---|---|
| `config.py` | Пути, системный промпт штурмана, формат `train.jsonl`, тёмная тема |
| `collect_dataset.py` | Тёмный GUI-сборщик: F9 → скриншот (mss) → голос (faster-whisper) или быстрый ввод |
| `train_vlm.py` | Qwen2.5-VL-3B-Instruct / SmolVLM-Instruct + peft LoRA + bitsandbytes 4-bit QLoRA, `merge_and_unload()`, конфиг Unsloth |
| `quantize_model.py` | `convert_hf_to_gguf.py` + `llama-quantize` (Q4_K_M/Q5_K_M), mmproj, `ollama create`, ONNX INT8, бенчмарк до/после |
| `navigator_engine.py` | Класс `QuantizedNavigator`: кадр в `io.BytesIO`, `keep_alive="20m"`, motion-gate, контекстные советы |
| `requirements.txt` | Зависимости рантайма (сбор + инференс) |
| `requirements_train.txt` | Зависимости обучения (отдельный venv Python 3.11–3.14) |

## 0. Установка

```powershell
cd F:\katya\PythonApplication1\PythonApplication1\katya_custom_navigator
pip install -r requirements.txt

# Обучение: отдельное окружение (на Python 3.15 нет wheels torch/peft/bitsandbytes)
py -3.11 -m venv .venv_train
.\.venv_train\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements_train.txt

# Голосовые комментарии при сборе (опционально):
pip install faster-whisper
```

GPU: NVIDIA GTX 1660 SUPER 6 ГБ, compute capability 7.5 → **только fp16** (bf16 не поддерживается),
4-bit nf4 + double quant + gradient checkpointing + `paged_adamw_8bit`.

## 1. Сбор датасета (F9)

```powershell
python collect_dataset.py --target 100 --whisper small
```

Во время игры нажмите **F9**: делается снимок экрана, короткий звуковой сигнал / микро-пауза,
далее либо голосовой комментарий через локальный `faster-whisper` (3.5 сек), либо быстрый ввод
в тёмном окне и `Enter`. Пары сохраняются в:

- `dataset/images/<timestamp>_<rand>.jpg` — JPEG 512px
- `dataset/train.jsonl` — диалоги VLM:

```json
{"images": ["dataset/images/....jpg"], "messages": [
  {"role": "system", "content": "Ты игровой штурман Катя..."},
  {"role": "user", "content": "<image>\nЧто делать прямо сейчас?..."},
  {"role": "assistant", "content": "Монстр близко справа, присядь и выключи фонарик"}
]}
```

Рекомендуется 100–300 пар, включая кадры «не игры» с ответом `ПАУЗА` (они не обучаются,
но нужны как negative-контроль в инференсе).

## 2. Дообучение QLoRA + слияние

```powershell
.\.venv_train\Scripts\activate
python train_vlm.py --check
python train_vlm.py --epochs 3 --lr 2e-4 --lora-r 16
```

По умолчанию база `Qwen/Qwen2.5-VL-3B-Instruct`; альтернатива `python train_vlm.py --alt`
(`HuggingFaceTB/SmolVLM-Instruct`). LoRA-адаптер → `models/adapter`, после чего выполняется
загрузка базы в fp16 на CPU и `merge_and_unload()` → `models/merged`.
Для Unsloth записан готовый конфиг: `python train_vlm.py --config-only` → `configs/unsloth_config.json`.

## 3. Квантование GGUF + Ollama + бенчмарк

```powershell
python quantize_model.py --check
python quantize_model.py --ensure-tools          # один раз: скачать convert_hf_to_gguf.py + llama-quantize
python quantize_model.py --convert --register --benchmark
```

Результат:
- `models/gguf/katya-navigator-q4_k_m.gguf` (Q4_K_M) и `katya-navigator-q5_k_m.gguf` (Q5_K_M)
- `models/gguf/Modelfile`, модель зарегистрирована в Ollama как **`katya-navigator:q4`**
- сравнение размера и токенов/секунд: `qwen2.5vl:3b` (до) vs `katya-navigator:q4` (после)
- если llama.cpp находит `mmproj*.gguf`, проектор кладётся рядом с основной моделью
- `--onnx` дополнительно экспортирует vision-энкодер в ONNX INT8 (нужны `onnx` + `onnxruntime`)
- `--gui` открывает тёмное окно прогресса

Если интернет недоступен, установите llama.cpp вручную:
```powershell
git clone --recursive https://github.com/ggml-org/llama.cpp
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release --target llama-quantize
# скопируйте convert_hf_to_gguf.py, папку gguf-py и llama-quantize.exe в tools\llamacpp\
```

## 4. Инференс в проекте «Катя»

```python
from katya_custom_navigator.navigator_engine import QuantizedNavigator

nav = QuantizedNavigator(keep_alive="20m")
if nav.is_available():
    advice = nav.advise()          # "" если кадр статичен / команда повторяется
    # или фоновый режим:
    nav.start(callback=lambda text: print("Штурман:", text))
```

Кадр аудируется в памяти (`io.BytesIO`, 512px, JPEG 50%), без записи на диск.
`has_major_change()` на мини-кадре 64×36 отсекает статику, а `keep_alive="20m"`
держит квантованную модель в VRAM между кадрами.

## Частые проблемы

- **`Нет wheels torch/peft`** → используйте `.venv_train` на Python 3.11–3.14, не системный 3.15.
- **`CUDA out of memory`** → уменьшите `--max-samples`/`max_length` (по умолчанию 1024), `--lora-r 8`,
  `--grad-accum 16`; не включайте `bf16` на Turing (sm_75).
- **`llama-quantize не найден`** → `python quantize_model.py --ensure-tools` или ручная сборка llama.cpp.
- **Модель не видна в Ollama** → проверьте `ollama list`, перезапустите `ollama serve`,
  затем `python quantize_model.py --register`.
