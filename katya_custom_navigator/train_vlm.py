# -*- coding: utf-8 -*-
"""Дообучение (QLoRA / LoRA) полноценной VLM-модели штурмана «Катя».

База: Qwen/Qwen2.5-VL-3B-Instruct (или HuggingFaceTB/SmolVLM-Instruct).
4-bit QLoRA через bitsandbytes + peft: обучение на видеокарте с 6 ГБ VRAM.
После обучения LoRA сливается с базой через merge_and_unload() и сохраняется
в models/merged для последующего квантования в GGUF.

ВАЖНО: стек torch/transformers/peft/bitsandbytes требует Python 3.11–3.14.
На Python 3.15 wheels пока могут отсутствовать — используйте отдельный venv:
    py -3.11 -m venv .venv_train
    .venv_train\\Scripts\\activate
    pip install -r requirements_train.txt
"""
import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass

from config import (
    ADAPTER_DIR,
    ALT_HF_MODEL,
    BASE_DIR,
    BASE_HF_MODEL,
    IMAGES_DIR,
    MERGED_DIR,
    SYSTEM_PROMPT,
    TRAIN_JSONL,
    USER_QUESTION,
    ensure_dirs,
    load_jsonl,
)


@dataclass
class TrainingConfig:
    base_model: str = BASE_HF_MODEL
    jsonl_path: str = TRAIN_JSONL
    output_adapter: str = ADAPTER_DIR
    output_merged: str = MERGED_DIR
    epochs: int = 3
    learning_rate: float = 2e-4
    batch_size: int = 1
    grad_accum: int = 8
    max_length: int = 1024
    max_image_pixels: int = 512 * 512
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    load_in_4bit: bool = True
    max_samples: int = 0
    seed: int = 42


class EnvironmentCheck:
    """Проверяет, готов ли Python-стек для QLoRA."""

    PACKAGES = ("torch", "transformers", "peft", "bitsandbytes", "accelerate", "PIL")

    @classmethod
    def missing(cls):
        import importlib.util
        return [name for name in cls.PACKAGES if importlib.util.find_spec(name) is None]

    @classmethod
    def report(cls, config: TrainingConfig):
        missing = cls.missing()
        print("Python:", sys.version.split()[0])
        print("Базовая модель:", config.base_model)
        if missing:
            print("НЕДОСТАЁТ:", ", ".join(missing))
            print("Создайте venv на Python 3.11/3.12/3.14 и установите requirements_train.txt")
            return False
        import torch
        print("Torch:", torch.__version__, "CUDA:", torch.cuda.is_available())
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            print("GPU:", props.name, "VRAM: %.1f ГБ" % (props.total_memory / 1024 ** 3))
            if props.total_memory < 5.5 * 1024 ** 3:
                print("ВНИМАНИЕ: 4-bit QLoRA рассчитана минимум на 6 ГБ VRAM")
            if props.major < 7:
                print("ВНИМАНИЕ: GPU старше sm_70 может не поддерживать 4-bit BitsAndBytes")
        else:
            print("CUDA не найдена — обучение на CPU будет очень медленным")
        return True


class VLMJsonlDataset:
    """Читает dataset/train.jsonl и кодирует диалоги <image> + команда через processor."""

    def __init__(self, processor, rows, config: TrainingConfig):
        self.processor = processor
        self.config = config
        self.samples = []
        for row in rows:
            msgs = row.get("messages") or []
            images = row.get("images") or []
            if len(msgs) < 3 or not images:
                continue
            cmd = (msgs[-1].get("content") or "").strip()
            if not cmd or cmd.upper().startswith("ПАУЗА"):
                continue
            img_path = images[0]
            if not os.path.isabs(img_path):
                img_path = os.path.join(BASE_DIR, img_path)
            if not os.path.exists(img_path):
                continue
            self.samples.append({"image": img_path, "command": cmd})
        if not self.samples:
            raise RuntimeError("В dataset/train.jsonl нет валидных пар image + команда")
        print("Загружено примеров:", len(self.samples))

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, index):
        from PIL import Image

        item = self.samples[index]
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "<image>\n" + USER_QUESTION},
            {"role": "assistant", "content": item["command"]},
        ]
        try:
            prompt_text = self.processor.apply_chat_template(
                messages[:-1], add_generation_prompt=True, tokenize=False
            )
            full_text = self.processor.apply_chat_template(
                messages, add_generation_prompt=False, tokenize=False
            )
        except Exception:
            prompt_text = "%s\n%s\n" % (SYSTEM_PROMPT, USER_QUESTION)
            full_text = prompt_text + item["command"]

        with Image.open(item["image"]) as image:
            image = image.convert("RGB")
            encoded = self.processor(
                text=[full_text],
                images=[image],
                return_tensors="pt",
                truncation=True,
                max_length=self.config.max_length,
            )

        input_ids = encoded["input_ids"][0]
        labels = input_ids.clone()
        # Маскируем системный/пользовательский промпт: обучаем только ответ штурмана.
        prompt_ids = self.processor.tokenizer(
            prompt_text, add_special_tokens=False, return_tensors="pt"
        )["input_ids"][0]
        mask_len = min(len(prompt_ids), len(labels))
        labels[:mask_len] = -100

        result = {
            "input_ids": input_ids,
            "attention_mask": encoded["attention_mask"][0],
            "labels": labels,
        }
        for key, value in encoded.items():
            if key in ("input_ids", "attention_mask"):
                continue
            result[key] = value[0] if isinstance(value, list) and len(value) == 1 else value
        return result


class VLMDataCollator:
    """Динамический padding текстов и конкатенация image-тензоров (1 кадр на пример)."""

    def __init__(self, pad_token_id):
        self.pad_token_id = pad_token_id

    def __call__(self, features):
        import torch

        max_len = max(len(f["input_ids"]) for f in features)
        batch = {"input_ids": [], "attention_mask": [], "labels": []}
        for feat in features:
            n = len(feat["input_ids"])
            pad = max_len - n
            batch["input_ids"].append(torch.cat([feat["input_ids"], torch.full((pad,), self.pad_token_id, dtype=torch.long)]))
            batch["attention_mask"].append(torch.cat([feat["attention_mask"], torch.zeros(pad, dtype=torch.long)]))
            batch["labels"].append(torch.cat([feat["labels"], torch.full((pad,), -100, dtype=torch.long)]))
        batch = {k: torch.stack(v) for k, v in batch.items()}

        text_keys = set(batch.keys())
        for key in features[0].keys():
            if key in text_keys:
                continue
            values = [f[key] for f in features]
            try:
                if all(isinstance(v, torch.Tensor) for v in values):
                    batch[key] = torch.cat(values, dim=0)
                else:
                    batch[key] = values
            except Exception:
                batch[key] = values
        return batch


class QLoRATrainer:
    """Полный цикл: 4-bit загрузка -> LoRA -> обучение -> merge_and_unload()."""

    def __init__(self, config: TrainingConfig):
        self.config = config
        self.processor = None
        self.model = None
        ensure_dirs()

    def _load_processor(self):
        from transformers import AutoProcessor

        kwargs = {"trust_remote_code": True}
        if "Qwen" in self.config.base_model:
            kwargs.update({"min_pixels": 256 * 28 * 28, "max_pixels": self.config.max_image_pixels})
        self.processor = AutoProcessor.from_pretrained(self.config.base_model, **kwargs)
        if self.processor.tokenizer.pad_token is None:
            self.processor.tokenizer.pad_token = self.processor.tokenizer.eos_token
        self.processor.tokenizer.padding_side = "right"
        return self.processor

    def _load_base_model(self):
        import torch
        from transformers import AutoModelForImageTextToText, BitsAndBytesConfig

        dtype = torch.float16  # GTX 1660 SUPER / Turing: bf16 не поддерживается
        bnb = BitsAndBytesConfig(
            load_in_4bit=self.config.load_in_4bit,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=dtype,
        )
        kwargs = {
            "torch_dtype": dtype,
            "trust_remote_code": True,
            "attn_implementation": "sdpa",
            "low_cpu_mem_usage": True,
        }
        if self.config.load_in_4bit:
            kwargs["quantization_config"] = bnb
            kwargs["device_map"] = {"": 0}
        else:
            kwargs["device_map"] = {"": 0}

        errors = []
        for cls in (AutoModelForImageTextToText,):
            try:
                return cls.from_pretrained(self.config.base_model, **kwargs)
            except Exception as error:
                errors.append("%s: %s" % (cls.__name__, error))
        # Совместимость со старыми версиями transformers.
        try:
            from transformers import AutoModelForVision2Seq
            return AutoModelForVision2Seq.from_pretrained(self.config.base_model, **kwargs)
        except Exception as error:
            errors.append("AutoModelForVision2Seq: %s" % error)
        raise RuntimeError("Не удалось загрузить VLM: " + " | ".join(errors))

    def _apply_lora(self, model):
        from peft import LoraConfig, TaskType, get_peft_model, prepare_model_for_kbit_training

        lora = LoraConfig(
            r=self.config.lora_r,
            lora_alpha=self.config.lora_alpha,
            lora_dropout=self.config.lora_dropout,
            bias="none",
            task_type=TaskType.CAUSAL_LM,
            target_modules=[
                "q_proj", "k_proj", "v_proj", "o_proj",
                "gate_proj", "up_proj", "down_proj",
            ],
        )
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
        model = get_peft_model(model, lora)
        model.print_trainable_parameters()
        return model

    def train(self):
        if not EnvironmentCheck.report(self.config):
            return None
        import torch
        from transformers import Trainer, TrainingArguments

        self._load_processor()
        rows = load_jsonl(self.config.jsonl_path)
        if self.config.max_samples > 0:
            rows = rows[:self.config.max_samples]
        dataset = VLMJsonlDataset(self.processor, rows, self.config)
        collator = VLMDataCollator(self.processor.tokenizer.pad_token_id)

        self.model = self._apply_lora(self._load_base_model())
        self.model.config.use_cache = False

        args = TrainingArguments(
            output_dir=os.path.join(self.config.output_adapter, "checkpoints"),
            per_device_train_batch_size=self.config.batch_size,
            gradient_accumulation_steps=self.config.grad_accum,
            num_train_epochs=self.config.epochs,
            learning_rate=self.config.learning_rate,
            lr_scheduler_type="cosine",
            warmup_ratio=0.05,
            optim="paged_adamw_8bit" if self.config.load_in_4bit else "adamw_torch",
            fp16=True,
            bf16=False,
            gradient_checkpointing=True,
            logging_steps=5,
            save_strategy="epoch",
            save_total_limit=2,
            report_to="none",
            remove_unused_columns=False,
            seed=self.config.seed,
        )
        trainer = Trainer(
            model=self.model,
            args=args,
            train_dataset=dataset,
            data_collator=collator,
        )
        trainer.train()
        self.model.save_pretrained(self.config.output_adapter)
        self.processor.save_pretrained(self.config.output_adapter)
        print("Адаптер LoRA сохранён:", self.config.output_adapter)
        return self.model

    def merge_and_save(self):
        """Сливает LoRA с базой в fp16 на CPU (4-битные веса нельзя напрямую мержить)."""
        import torch
        from peft import PeftModel
        from transformers import AutoModelForImageTextToText

        if self.processor is None:
            self._load_processor()
        print("Загружаю базовую модель в fp16 на CPU для merge_and_unload() ...")
        base = None
        for cls_name in ("AutoModelForImageTextToText", "AutoModelForVision2Seq"):
            try:
                cls = __import__("transformers", fromlist=[cls_name])
                base = getattr(cls, cls_name).from_pretrained(
                    self.config.base_model,
                    torch_dtype=torch.float16,
                    trust_remote_code=True,
                    low_cpu_mem_usage=True,
                    device_map="cpu",
                )
                break
            except Exception as error:
                print("  %s не подошёл: %s" % (cls_name, str(error)[:160]))
        if base is None:
            raise RuntimeError("Не удалось загрузить базовую модель для слияния")

        peft_model = PeftModel.from_pretrained(base, self.config.output_adapter)
        merged = peft_model.merge_and_unload()
        os.makedirs(self.config.output_merged, exist_ok=True)
        merged.save_pretrained(self.config.output_merged, safe_serialization=True)
        self.processor.save_pretrained(self.config.output_merged)
        print("Слитая модель сохранена:", self.config.output_merged)


class UnslothConfigExporter:
    """Готовый конфиг/скрипт для Unsloth (если выгоднее обучать через него)."""

    @staticmethod
    def export(path=None):
        path = path or os.path.join(BASE_DIR, "configs", "unsloth_config.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cfg = {
            "model_name": BASE_HF_MODEL,
            "alternative_model": ALT_HF_MODEL,
            "max_seq_length": 1024,
            "dtype": "float16",
            "load_in_4bit": True,
            "lora_r": 16,
            "lora_alpha": 32,
            "lora_dropout": 0.05,
            "bias": "none",
            "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
            "use_gradient_checkpointing": "unsloth",
            "per_device_train_batch_size": 1,
            "gradient_accumulation_steps": 8,
            "learning_rate": 2e-4,
            "num_train_epochs": 3,
            "dataset": "dataset/train.jsonl",
            "system_prompt": SYSTEM_PROMPT,
            "user_prompt": "<image>\n" + USER_QUESTION,
            "output_merged": "models/merged",
            "vram_target_gb": 6,
            "notes": "GTX 1660 SUPER (sm_75): только fp16, без bf16; 4-bit QLoRA + градиентный чекпоинтинг.",
        }
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(cfg, handle, ensure_ascii=False, indent=2)
        print("Unsloth-конфиг записан:", path)
        return path


def main():
    parser = argparse.ArgumentParser(description="QLoRA дообучение VLM штурмана Катя")
    parser.add_argument("--base-model", default=BASE_HF_MODEL)
    parser.add_argument("--alt", action="store_true", help="Использовать SmolVLM-Instruct")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--max-samples", type=int, default=0)
    parser.add_argument("--no-4bit", action="store_true")
    parser.add_argument("--no-merge", action="store_true")
    parser.add_argument("--check", action="store_true", help="Только проверить окружение")
    parser.add_argument("--config-only", action="store_true", help="Только записать Unsloth-конфиг")
    args = parser.parse_args()

    cfg = TrainingConfig(
        base_model=ALT_HF_MODEL if args.alt else args.base_model,
        epochs=args.epochs,
        learning_rate=args.lr,
        grad_accum=args.grad_accum,
        lora_r=args.lora_r,
        load_in_4bit=not args.no_4bit,
        max_samples=args.max_samples,
    )
    if args.config_only:
        UnslothConfigExporter.export()
        return
    if args.check:
        EnvironmentCheck.report(cfg)
        return

    trainer = QLoRATrainer(cfg)
    model = trainer.train()
    if model is not None and not args.no_merge:
        trainer.merge_and_save()
    UnslothConfigExporter.export()


if __name__ == "__main__":
    main()
