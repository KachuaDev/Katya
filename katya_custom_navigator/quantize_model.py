# -*- coding: utf-8 -*-
"""Квантование обученной VLM штурмана в GGUF и регистрация в локальной Ollama.

Пайплайн:
  1. GGUFConverter: convert_hf_to_gguf.py (HF -> f16 GGUF) + llama-quantize
     (f16 -> Q4_K_M / Q5_K_M), с поддержкой mmproj*.gguf для vision-проектора.
  2. OllamaRegistrar: Modelfile + `ollama create katya-navigator:q4`.
  3. ONNXExporter: опциональный INT8-экспорт vision-энкодера.
  4. Benchmark: размер и скорость (tok/s) до/после квантования через /api/chat.

Инструменты llama.cpp ищутся в PATH, в папке tools/ и в стандартных каталогах.
При отсутствии — можно скачать готовые Windows-бинарники (--ensure-tools)
или склонировать https://github.com/ggml-org/llama.cpp вручную.
"""
import argparse
import base64
import glob
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
import zipfile

import requests

from config import (
    BASE_DIR,
    DARK_THEME,
    GGUF_DIR,
    MERGED_DIR,
    OLLAMA_HOST,
    OLLAMA_MODEL,
    SYSTEM_PROMPT,
    TOOLS_DIR,
    USER_QUESTION,
    ensure_dirs,
)

LLAMACPP_RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
LLAMACPP_RAW = "https://raw.githubusercontent.com/ggml-org/llama.cpp/master/"
GGUF_PY_FILES = (
    "convert_hf_to_gguf.py",
    "gguf-py/gguf/__init__.py",
    "gguf-py/gguf/constants.py",
    "gguf-py/gguf/gguf_reader.py",
    "gguf-py/gguf/gguf_writer.py",
    "gguf-py/gguf/tensor_mapping.py",
    "gguf-py/gguf/quants.py",
    "gguf-py/gguf/vocab.py",
)

QWEN_TEMPLATE = (
    "{{- if messages }}"
    "{{- if messages[0]['role'] == 'system' }}"
    "{{- set system_message = messages[0]['content'] }}"
    "{{- else }}"
    "{{- set system_message = '' }}"
    "{{- endif }}"
    "{{- for message in messages }}"
    "{{- if message['role'] == 'system' }}"
    "{{- continue }}"
    "{{- endif }}"
    "<|im_start|>{{ message['role'] }}\n"
    "{{- if message['content'] is string }}"
    "{{ message['content'] }}"
    "{{- else }}"
    "{{- for part in message['content'] }}"
    "{{- if part['type'] == 'image' }}"
    "<|vision_start|><|image_pad|><|vision_end|>"
    "{{- elif part['type'] == 'text' }}"
    "{{ part['text'] }}"
    "{{- endif }}"
    "{{- endfor }}"
    "{{- endif }}"
    "<|im_end|>\n"
    "{{- endfor }}"
    "{{- if add_generation_prompt }}"
    "<|im_start|>assistant\n"
    "{{- endif }}"
    "{{- else }}"
    "<|im_start|>system\n{{ .System }}<|im_end|>\n"
    "<|im_start|>user\n"
    "{{- if .Images }}"
    "<|vision_start|><|image_pad|><|vision_end|>"
    "{{- end }}"
    "{{ .Prompt }}<|im_end|>\n"
    "<|im_start|>assistant\n"
    "{{- end }}"
)


class ToolchainError(RuntimeError):
    pass


class Toolchain:
    """Ищет или устанавливает convert_hf_to_gguf.py и llama-quantize."""

    def __init__(self, tools_dir=TOOLS_DIR, prefer_cuda=True):
        self.tools_dir = tools_dir
        self.prefer_cuda = prefer_cuda
        self.convert_script = ""
        self.quantize_exe = ""

    def _candidate_roots(self):
        roots = [self.tools_dir, os.path.join(self.tools_dir, "llamacpp")]
        for env in ("LLAMA_CPP_DIR", "LLAMACPP_DIR"):
            if os.environ.get(env):
                roots.append(os.environ[env])
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            roots.extend([
                os.path.join(local, "Programs", "llama.cpp"),
                os.path.join(local, "llama.cpp"),
                os.path.join(local, "Programs", "Ollama", "llama.cpp"),
            ])
        roots.extend([os.path.join(os.path.expanduser("~"), "llama.cpp"), r"C:\llama.cpp", r"F:\llama.cpp"])
        return roots

    def locate(self):
        """Ищет инструменты в PATH и известных каталогах. Возвращает (convert, quantize)."""
        for exe_name in ("llama-quantize", "llama-quantize.exe", "quantize", "quantize.exe"):
            found = shutil.which(exe_name)
            if found:
                self.quantize_exe = found
                break

        for script_name in ("convert_hf_to_gguf.py", "convert-hf-to-gguf.py"):
            found = shutil.which(script_name)
            if found:
                self.convert_script = found
                break

        for root in self._candidate_roots():
            if not os.path.isdir(root):
                continue
            if not self.convert_script:
                for pattern in ("convert_hf_to_gguf.py", "tools/quantize/convert_hf_to_gguf.py",
                                "**/convert_hf_to_gguf.py"):
                    matches = glob.glob(os.path.join(root, pattern), recursive=(pattern.startswith("**")))
                    if matches:
                        self.convert_script = matches[0]
                        break
            if not self.quantize_exe:
                for pattern in ("llama-quantize.exe", "llama-quantize", "bin/llama-quantize.exe",
                                "build/bin/Release/llama-quantize.exe", "**/llama-quantize.exe"):
                    matches = glob.glob(os.path.join(root, pattern), recursive=(pattern.startswith("**")))
                    if matches:
                        self.quantize_exe = matches[0]
                        break
        return self.convert_script, self.quantize_exe

    @property
    def ready(self):
        return bool(self.convert_script and os.path.exists(self.convert_script)
                    and self.quantize_exe and os.path.exists(self.quantize_exe))

    def download_prebuilt(self, tag=None):
        """Скачивает готовые бинарники llama.cpp для Windows (CUDA либо CPU) и convert_hf_to_gguf.py."""
        ensure_dirs()
        dest = os.path.join(self.tools_dir, "llamacpp")
        os.makedirs(dest, exist_ok=True)
        print("Запрашиваю последний релиз llama.cpp ...", flush=True)
        api = (LLAMACPP_RELEASES if not tag else
               "https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/%s" % tag)
        req = urllib.request.Request(api, headers={"User-Agent": "KatyaNavigator", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            release = json.loads(resp.read().decode("utf-8"))
        tag = release.get("tag_name", tag or "latest")
        assets = release.get("assets", [])

        def _pick():
            patterns = (
                ["bin-win-cuda-cu12.2-x64.zip", "bin-win-cuda-cu12.4-x64.zip", "bin-win-cuda-x64.zip"]
                if self.prefer_cuda else []
            ) + ["bin-win-cpu-x64.zip", "bin-win-vulkan-x64.zip"]
            for pat in patterns:
                for asset in assets:
                    if pat.lower() in asset["name"].lower():
                        return asset
            return None

        asset = _pick()
        if asset is None:
            raise ToolchainError("В релизе %s не найден Windows-архив llama.cpp" % tag)

        zip_path = os.path.join(self.tools_dir, asset["name"])
        print("Скачиваю %s (%.1f МБ) ..." % (asset["name"], asset["size"] / 1024 ** 2), flush=True)
        urllib.request.urlretrieve(asset["browser_download_url"], zip_path)
        with zipfile.ZipFile(zip_path, "r") as archive:
            for member in archive.infolist():
                name = os.path.basename(member.filename)
                if name.lower().startswith(("llama-quantize", "llama.dll", "ggml", "cuBLAS", "cublas", "cuda")) \
                        or name.lower().endswith((".dll", ".exe")):
                    target = os.path.join(dest, name)
                    with archive.open(member) as src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out)
        os.remove(zip_path)
        print("Бинарники распакованы:", dest, flush=True)

        # convert_hf_to_gguf.py и gguf-py не входят в бинарный zip — берём из исходников релиза.
        ok_files = 0
        for rel in GGUF_PY_FILES:
            url = LLAMACPP_RAW.replace("/master/", "/%s/" % tag) + rel
            target = os.path.join(dest, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "KatyaNavigator"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    with open(target, "wb") as out:
                        out.write(resp.read())
                ok_files += 1
            except Exception as error:
                print("  не удалось скачать %s: %s" % (rel, error), flush=True)
        self.locate()
        if not self.quantize_exe or ok_files == 0:
            raise ToolchainError(
                "Автоустановка неполная. Установите вручную:\n"
                "  git clone --recursive https://github.com/ggml-org/llama.cpp\n"
                "  cmake -B build -DCMAKE_BUILD_TYPE=Release\n"
                "  cmake --build build --config Release --target llama-quantize\n"
                "  и положите convert_hf_to_gguf.py + gguf-py/ в tools/llamacpp/"
            )
        return self.ready

    def ensure(self, allow_download=True):
        self.locate()
        if self.ready:
            return True
        if allow_download and os.name == "nt":
            return self.download_prebuilt()
        raise ToolchainError(
            "Не найдены convert_hf_to_gguf.py и llama-quantize.\n"
            "Варианты:\n"
            "  1) python quantize_model.py --ensure-tools   (скачать готовые бинарники Windows)\n"
            "  2) git clone --recursive https://github.com/ggml-org/llama.cpp\n"
            "     cmake -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --config Release\n"
            "  3) задать переменные LLAMA_CPP_DIR / положить инструменты в katya_custom_navigator/tools/llamacpp/"
        )


class GGUFConverter:
    """HF -> f16 GGUF -> Q4_K_M / Q5_K_M через llama.cpp."""

    def __init__(self, toolchain=None, merged_dir=MERGED_DIR, output_dir=GGUF_DIR):
        self.toolchain = toolchain or Toolchain()
        self.merged_dir = merged_dir
        self.output_dir = output_dir
        ensure_dirs()

    @staticmethod
    def _run(cmd, label):
        print("[%s] %s" % (label, " ".join(cmd)), flush=True)
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError("%s завершился с кодом %d:\n%s" % (label, proc.returncode, proc.stdout[-3000:]))
        for line in proc.stdout.splitlines()[-8:]:
            print("   ", line, flush=True)
        return proc.stdout

    def detect_mmproj(self, folder=None):
        folder = folder or self.output_dir
        return sorted(glob.glob(os.path.join(folder, "mmproj*.gguf")))

    def convert_to_fp16(self):
        if not os.path.isdir(self.merged_dir):
            raise ToolchainError("Нет слитой модели: %s — сначала выполните train_vlm.py" % self.merged_dir)
        self.toolchain.ensure()
        out_file = os.path.join(self.output_dir, "katya-navigator-f16.gguf")
        py = sys.executable
        env = os.environ.copy()
        env["PYTHONPATH"] = os.path.dirname(self.toolchain.convert_script) + os.pathsep + env.get("PYTHONPATH", "")
        cmd = [py, self.toolchain.convert_script, self.merged_dir,
               "--outfile", out_file, "--outtype", "f16"]
        print("[convert_hf_to_gguf.py]", " ".join(cmd), flush=True)
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", env=env)
        if proc.returncode != 0:
            raise RuntimeError("convert_hf_to_gguf.py код %d:\n%s" % (proc.returncode, proc.stdout[-3000:]))
        for line in proc.stdout.splitlines()[-6:]:
            print("   ", line, flush=True)
        return out_file

    def quantize(self, src_gguf, qtype="Q4_K_M"):
        self.toolchain.ensure()
        dst = os.path.join(self.output_dir, "katya-navigator-%s.gguf" % qtype.lower())
        cmd = [self.toolchain.quantize_exe, src_gguf, dst, qtype]
        self._run(cmd, "llama-quantize " + qtype)
        return dst

    def run(self, quants=("Q4_K_M", "Q5_K_M"), keep_fp16=False):
        f16 = self.convert_to_fp16()
        results = {}
        for qtype in quants:
            path = self.quantize(f16, qtype)
            results[qtype] = {
                "path": path,
                "size_mb": round(os.path.getsize(path) / 1024 ** 2, 1),
                "mmproj": self.detect_mmproj(),
            }
        if not keep_fp16 and os.path.exists(f16):
            os.remove(f16)
        return results


class OllamaRegistrar:
    """Регистрирует квантованную модель в локальной Ollama."""

    def __init__(self, host=OLLAMA_HOST, ollama_exe=None):
        self.host = host.rstrip("/")
        self.ollama_exe = ollama_exe or shutil.which("ollama") or os.path.join(
            os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")

    def is_alive(self):
        try:
            r = requests.get(self.host + "/api/tags", timeout=3)
            return r.ok
        except Exception:
            return False

    def tags(self):
        if not self.is_alive():
            return []
        return requests.get(self.host + "/api/tags", timeout=5).json().get("models", [])

    def exists(self, name):
        return any(m.get("name", "").split(":")[0] == name.split(":")[0] for m in self.tags())

    def model_size_mb(self, name):
        for item in self.tags():
            if item.get("name") == name or item.get("name", "").startswith(name.split(":")[0] + ":"):
                return round(item.get("size", 0) / 1024 ** 2, 1)
        return 0.0

    def build_modelfile(self, gguf_path, name=OLLAMA_MODEL, system=SYSTEM_PROMPT, mmproj=None):
        """Modelfile с шаблоном Qwen2.5-VL (визия через <|image_pad|>)."""
        lines = [
            "# Квантованный штурман «Катя»",
            "FROM %s" % os.path.abspath(gguf_path).replace("\\", "/"),
            "",
            'TEMPLATE """%s"""' % QWEN_TEMPLATE,
            "",
            'SYSTEM """%s"""' % system.replace('"""', "'"),
            "",
            "PARAMETER temperature 0.2",
            "PARAMETER top_p 0.9",
            "PARAMETER num_predict 25",
            "PARAMETER stop <|im_end|>",
        ]
        if mmproj:
            lines.append("")
            lines.append("# mmproj-проектор рядом с моделью: %s" % os.path.basename(mmproj))
            lines.append("# Ollama (>=0.12) подхватывает vision-проектор из того же каталога/модели;")
            lines.append("# при отдельном mmproj объедините vision-веса в один GGUF через convert_hf_to_gguf.py.")
        path = os.path.join(GGUF_DIR, "Modelfile")
        os.makedirs(GGUF_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        return path

    def create(self, gguf_path, name=OLLAMA_MODEL, system=SYSTEM_PROMPT, mmproj=None):
        if not self.is_alive():
            raise RuntimeError("Ollama не запущена на %s" % self.host)
        if mmproj:
            # Ollama ищет mmproj-файл рядом с исходным GGUF.
            target = os.path.join(os.path.dirname(gguf_path), os.path.basename(mmproj))
            if os.path.abspath(target) != os.path.abspath(mmproj):
                shutil.copy2(mmproj, target)
        modelfile = self.build_modelfile(gguf_path, name=name, system=system, mmproj=mmproj)
        if not self.ollama_exe or not os.path.exists(self.ollama_exe):
            raise RuntimeError("Не найден ollama.exe — добавьте Ollama в PATH")
        cmd = [self.ollama_exe, "create", name, "-f", modelfile]
        print("[ollama]", " ".join(cmd), flush=True)
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError("ollama create код %d:\n%s" % (proc.returncode, proc.stdout[-2500:]))
        print("   ", proc.stdout.strip()[-500:], flush=True)
        return {"name": name, "modelfile": modelfile, "size_mb": self.model_size_mb(name)}

    def remove(self, name):
        if not self.ollama_exe or not os.path.exists(self.ollama_exe):
            return False
        proc = subprocess.run([self.ollama_exe, "rm", name], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return proc.returncode == 0


class ONNXExporter:
    """Опциональный экспорт vision-энкодера в ONNX INT8 (dynamic quantization)."""

    def __init__(self, model_dir=MERGED_DIR, output_dir=None):
        self.model_dir = model_dir
        self.output_dir = output_dir or os.path.join(GGUF_DIR, "onnx")

    def available(self):
        import importlib.util
        return all(importlib.util.find_spec(m) for m in ("torch", "onnx", "onnxruntime"))

    def export(self):
        if not self.available():
            return {"ok": False, "reason": "Нужны torch, onnx, onnxruntime (pip install -r requirements_train.txt + onnx onnxruntime)"}
        import torch
        from onnxruntime.quantization import QuantType, quantize_dynamic
        from transformers import AutoModelForImageTextToText

        os.makedirs(self.output_dir, exist_ok=True)
        model = AutoModelForImageTextToText.from_pretrained(
            self.model_dir, torch_dtype=torch.float16, trust_remote_code=True, device_map="cpu"
        )
        vision = getattr(model, "vision_model", None) or getattr(model, "model", None)
        if vision is None:
            return {"ok": False, "reason": "Vision-энкодер не найден в архитектуре модели"}
        fp16_path = os.path.join(self.output_dir, "katya-vision-fp16.onnx")
        int8_path = os.path.join(self.output_dir, "katya-vision-int8.onnx")
        dummy = torch.randn(1, 3, 512, 512, dtype=torch.float16)
        torch.onnx.export(vision, (dummy,), fp16_path, opset_version=17,
                          input_names=["pixel_values"], output_names=["image_embeds"],
                          dynamic_axes={"pixel_values": {0: "batch"}})
        quantize_dynamic(fp16_path, int8_path, weight_type=QuantType.QInt8)
        os.remove(fp16_path)
        return {"ok": True, "path": int8_path, "size_mb": round(os.path.getsize(int8_path) / 1024 ** 2, 1)}


class Benchmark:
    """Сравнение размера и tok/s двух Ollama-моделей на одном и том же кадре."""

    def __init__(self, host=OLLAMA_HOST):
        self.host = host.rstrip("/")
        self.registrar = OllamaRegistrar(host)

    @staticmethod
    def _sample_image(width=512):
        from PIL import Image
        image = Image.new("RGB", (width, int(width * 0.6)), (24, 32, 48))
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=50)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def measure(self, model, repeats=2, prompt=USER_QUESTION):
        image_b64 = self._sample_image()
        latencies, tok_s, counts = [], [], []
        for _ in range(max(1, repeats)):
            t0 = time.perf_counter()
            resp = requests.post(
                self.host + "/api/chat",
                json={
                    "model": model,
                    "stream": False,
                    "keep_alive": "20m",
                    "messages": [{
                        "role": "user",
                        "content": prompt,
                        "images": [image_b64],
                    }],
                    "options": {"temperature": 0.2, "num_predict": 25},
                },
                timeout=180,
            )
            elapsed = time.perf_counter() - t0
            resp.raise_for_status()
            data = resp.json()
            eval_ns = float(data.get("eval_duration", 0) or 0)
            n_tok = int(data.get("eval_count", 0) or 0)
            latencies.append(elapsed)
            counts.append(n_tok)
            if eval_ns > 0 and n_tok > 0:
                tok_s.append(n_tok / (eval_ns / 1e9))
        return {
            "model": model,
            "size_mb": self.registrar.model_size_mb(model),
            "avg_latency_s": round(sum(latencies) / len(latencies), 3),
            "avg_tokens": round(sum(counts) / len(counts), 1),
            "tok_per_s": round(sum(tok_s) / len(tok_s), 1) if tok_s else 0.0,
            "answer": (data.get("message") or {}).get("content", "").strip(),
        }

    def compare(self, baseline="qwen2.5vl:3b", candidate=OLLAMA_MODEL, repeats=2):
        if not self.registrar.is_alive():
            raise RuntimeError("Ollama не запущена на %s" % self.host)
        before = self.measure(baseline, repeats=repeats)
        after = self.measure(candidate, repeats=repeats)
        speedup = round(after["tok_per_s"] / before["tok_per_s"], 2) if before["tok_per_s"] else 0.0
        saved = round(before["size_mb"] - after["size_mb"], 1)
        result = {"before": before, "after": after, "speedup": speedup, "saved_mb": saved}
        print("\n=== СРАВНЕНИЕ ДО / ПОСЛЕ КВАНТОВАНИЯ ===", flush=True)
        for label, item in (("ДО  ", before), ("ПОСЛЕ", after)):
            print("%s %-22s %7.1f МБ | %6.3f с | %5.1f tok/s | «%s»" % (
                label, item["model"], item["size_mb"], item["avg_latency_s"],
                item["tok_per_s"], item["answer"][:60]), flush=True)
        print("Размер: %+.1f МБ · ускорение генерации: %.2fx" % (-saved, speedup), flush=True)
        return result


class QuantizerApp(tk.Tk):
    """Тёмное GUI-окно для квантования и бенчмарка (--gui)."""

    def __init__(self, args):
        super().__init__()
        self.args = args
        t = DARK_THEME
        self.title("КАТЯ · GGUF Quantizer")
        self.geometry("820x560")
        self.configure(bg=t["bg"])
        head = tk.Frame(self, bg=t["bg"])
        head.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(head, text="КАТЯ  ·  GGUF QUANTIZER & OLLAMA", bg=t["bg"],
                 fg=t["accent"], font=("Segoe UI", 16, "bold")).pack(side="left")
        card = tk.Frame(self, bg=t["card"], highlightbackground=t["line"], highlightthickness=1)
        card.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.log = tk.Text(card, bg=t["entry_bg"], fg=t["text"], insertbackground=t["text"],
                           relief="flat", font=("Consolas", 10), wrap="word", padx=12, pady=10)
        self.log.pack(fill="both", expand=True, padx=10, pady=10)
        bar = tk.Frame(self, bg=t["bg"])
        bar.pack(fill="x", padx=16, pady=(0, 14))
        self.btn = tk.Button(bar, text="Запустить пайплайн", command=self._start,
                             bg=t["green"], fg="#06140c", relief="flat", cursor="hand2",
                             font=("Segoe UI", 10, "bold"), padx=16, pady=8)
        self.btn.pack(side="left")
        self.status = tk.Label(bar, text="Готово", bg=t["bg"], fg=t["muted"], font=("Segoe UI", 10))
        self.status.pack(side="left", padx=12)

    def _print(self, text):
        self.after(0, lambda: (self.log.insert("end", text + "\n"), self.log.see("end")))

    def _start(self):
        self.btn.configure(state="disabled")
        self.status.configure(text="Работаю...", fg=DARK_THEME["amber"])
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        try:
            run_pipeline(self.args, writer=self._print)
            self.after(0, lambda: self.status.configure(text="Готово", fg=DARK_THEME["green"]))
        except Exception as error:
            self._print("ОШИБКА: %s" % error)
            self.after(0, lambda: self.status.configure(text="Ошибка", fg=DARK_THEME["red"]))
        finally:
            self.after(0, lambda: self.btn.configure(state="normal"))


def run_pipeline(args, writer=print):
    """Полный цикл: инструменты -> GGUF -> Ollama -> ONNX -> бенчмарк."""
    tc = Toolchain(prefer_cuda=not args.cpu_tools)
    writer("1/4 Инструменты llama.cpp: %s" % ("найдены" if tc.locate()[0] and tc.locate()[1] else "не найдены"))
    if args.ensure_tools or args.convert or args.quant:
        tc.ensure(allow_download=not args.no_download)
        writer("   convert: %s" % tc.convert_script)
        writer("   quantize: %s" % tc.quantize_exe)

    results = {}
    if args.convert or args.quant or args.register:
        converter = GGUFConverter(tc, merged_dir=args.model_dir)
        quants = tuple(args.quants)
        if args.convert or args.quant:
            writer("2/4 Квантование %s ..." % ", ".join(quants))
            results = converter.run(quants=quants, keep_fp16=args.keep_fp16)
            for q, info in results.items():
                writer("   %s -> %.1f МБ" % (q, info["size_mb"]))
        else:
            src = os.path.join(GGUF_DIR, "katya-navigator-%s.gguf" % quants[0].lower())
            if not os.path.exists(src):
                raise ToolchainError("Нет файла %s" % src)
            results = {quants[0]: {"path": src, "size_mb": round(os.path.getsize(src) / 1024 ** 2, 1),
                                   "mmproj": converter.detect_mmproj()}}

        if args.register:
            primary = quants[0]
            info = results[primary]
            writer("3/4 Регистрация в Ollama как %s ..." % args.name)
            reg = OllamaRegistrar()
            registered = reg.create(info["path"], name=args.name, mmproj=info.get("mmproj"))
            writer("   %s: %.1f МБ" % (registered["name"], registered["size_mb"]))

    if args.onnx:
        writer("ONNX INT8 (vision): ...")
        writer("   " + json.dumps(ONNXExporter(args.model_dir).export(), ensure_ascii=False))

    if args.benchmark:
        writer("4/4 Бенчмарк %s vs %s ..." % (args.baseline, args.name))
        bench = Benchmark().compare(baseline=args.baseline, candidate=args.name, repeats=args.repeats)
        results["benchmark"] = bench
    return results


def main():
    parser = argparse.ArgumentParser(description="Квантование VLM штурмана в GGUF + Ollama")
    parser.add_argument("--model-dir", default=MERGED_DIR, help="Слитая HF-модель (models/merged)")
    parser.add_argument("--quants", nargs="+", default=["Q4_K_M", "Q5_K_M"], choices=["Q4_K_M", "Q5_K_M", "Q8_0"])
    parser.add_argument("--name", default=OLLAMA_MODEL, help="Имя модели в Ollama")
    parser.add_argument("--baseline", default="qwen2.5vl:3b", help="Модель для сравнения «до»")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--convert", action="store_true", help="HF -> f16 GGUF и квантование")
    parser.add_argument("--quant", action="store_true", help="Только квантование f16 GGUF")
    parser.add_argument("--register", action="store_true", help="Создать модель в Ollama")
    parser.add_argument("--benchmark", action="store_true", help="Сравнить размер и tok/s")
    parser.add_argument("--onnx", action="store_true", help="Экспорт vision-энкодера в ONNX INT8")
    parser.add_argument("--ensure-tools", action="store_true", help="Скачать инструменты llama.cpp")
    parser.add_argument("--no-download", action="store_true", help="Не скачивать инструменты автоматически")
    parser.add_argument("--cpu-tools", action="store_true", help="Выбрать CPU-сборку llama.cpp вместо CUDA")
    parser.add_argument("--keep-fp16", action="store_true")
    parser.add_argument("--check", action="store_true", help="Проверить инструменты и Ollama")
    parser.add_argument("--gui", action="store_true", help="Тёмный GUI-режим")
    args = parser.parse_args()

    if args.check:
        tc = Toolchain()
        cv, qz = tc.locate()
        print("convert_hf_to_gguf.py:", cv or "НЕ НАЙДЕН")
        print("llama-quantize       :", qz or "НЕ НАЙДЕН")
        print("Ollama               :", "запущена" if OllamaRegistrar().is_alive() else "НЕ ЗАПУЩЕНА")
        print("Слитая модель        :", "есть" if os.path.isdir(args.model_dir) else "НЕТ (" + args.model_dir + ")")
        return

    if args.gui:
        app = QuantizerApp(args)
        app.mainloop()
        return

    if not any((args.convert, args.quant, args.register, args.benchmark, args.onnx, args.ensure_tools)):
        args.convert = args.register = args.benchmark = True
    run_pipeline(args)


if __name__ == "__main__":
    main()
