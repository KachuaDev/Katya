# -*- coding: utf-8 -*-
"""Локальный веб-сервис сбора датасета и обучения wake word «Катя»."""
import os
import threading
import time
import uuid
from werkzeug.utils import secure_filename

from flask import Flask, jsonify, render_template, request, send_from_directory

try:
    from .audio_utils import process_audio, write_wav
    from .katya_detector import DEFAULT_MODEL, KatyaWakeWordDetector
except ImportError:
    from audio_utils import process_audio, write_wav
    from katya_detector import DEFAULT_MODEL, KatyaWakeWordDetector

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
MODELS_DIR = os.path.join(BASE_DIR, "models")
LABELS = ("positive", "negative")
GOAL_POSITIVE = 25

for _label in LABELS:
    os.makedirs(os.path.join(DATASET_DIR, _label), exist_ok=True)
os.makedirs(MODELS_DIR, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

_train_lock = threading.Lock()
_train_state = {
    "running": False,
    "progress": 0,
    "logs": [],
    "result": None,
    "error": None,
    "started_at": None,
}
_detector = None
_detector_lock = threading.Lock()


def _files(label):
    folder = os.path.join(DATASET_DIR, label)
    return sorted(
        (f for f in os.listdir(folder) if f.lower().endswith(".wav")),
        key=lambda name: os.path.getmtime(os.path.join(folder, name)),
        reverse=True,
    )


def _safe_parts(label, filename):
    if label not in LABELS:
        return None
    name = os.path.basename(secure_filename(filename or ""))
    if not name or not name.lower().endswith(".wav"):
        return None
    path = os.path.join(DATASET_DIR, label, name)
    if os.path.commonpath([os.path.abspath(path), os.path.abspath(DATASET_DIR)]) != os.path.abspath(DATASET_DIR):
        return None
    return name, path


def _get_detector():
    global _detector
    with _detector_lock:
        if _detector is None or _detector.model_path != DEFAULT_MODEL:
            if os.path.exists(DEFAULT_MODEL):
                _detector = KatyaWakeWordDetector(DEFAULT_MODEL)
        return _detector


def _model_info():
    if not os.path.exists(DEFAULT_MODEL):
        return {"trained": False}
    try:
        with open(DEFAULT_MODEL, "rb") as handle:
            import pickle
            m = pickle.load(handle)
        return {
            "trained": True,
            "accuracy": round(float(m.get("val_accuracy", m.get("train_accuracy", 0.0))) * 100, 1),
            "pos_recall": round(float(m.get("pos_recall", 0.0)) * 100, 1),
            "neg_fpr": round(float(m.get("neg_fpr", 0.0)) * 100, 1),
            "stress_fpr": round(float(m.get("stress_fpr", 0.0)) * 100, 1),
            "epochs": int(m.get("epochs", 0)),
            "threshold": 95,
            "samples": int(m.get("n_samples", 0)),
            "size_kb": round(os.path.getsize(DEFAULT_MODEL) / 1024.0, 1),
            "onnx": os.path.exists(os.path.join(MODELS_DIR, "katya_wakeword.onnx")),
            "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(DEFAULT_MODEL))),
        }
    except Exception as error:
        return {"trained": True, "error": str(error)}


def _run_training():
    from train import train_model

    def _progress(pct, msg):
        with _train_lock:
            _train_state["progress"] = int(pct)
            _train_state["logs"].append("[%3d%%] %s" % (pct, msg))
            _train_state["logs"] = _train_state["logs"][-80:]

    try:
        result = train_model(progress=_progress)
        with _train_lock:
            _train_state["result"] = result
            global _detector
            _detector = None
    except Exception as error:
        with _train_lock:
            _train_state["error"] = str(error)
            _train_state["logs"].append("ОШИБКА: %s" % error)
    finally:
        with _train_lock:
            _train_state["running"] = False
            _train_state["progress"] = 100 if not _train_state["error"] else _train_state["progress"]


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/stats")
def stats():
    pos = _files("positive")
    neg = _files("negative")
    return jsonify({
        "positive": len(pos),
        "negative": len(neg),
        "goal": GOAL_POSITIVE,
        "model": _model_info(),
    })


@app.route("/api/records")
def records():
    items = []
    for label in LABELS:
        for name in _files(label)[:15]:
            path = os.path.join(DATASET_DIR, label, name)
            items.append({
                "label": label,
                "filename": name,
                "size": os.path.getsize(path),
                "time": time.strftime("%H:%M:%S", time.localtime(os.path.getmtime(path))),
            })
    items.sort(key=lambda r: r["filename"], reverse=True)
    return jsonify({"records": items[:20]})


@app.route("/api/upload/<label>", methods=["POST"])
def upload(label):
    if label not in LABELS:
        return jsonify({"error": "Неверная метка"}), 400
    data = request.get_data(cache=False)
    if not data:
        return jsonify({"error": "Пустое аудио"}), 400
    try:
        arr = process_audio(data, trim=True, normalize=True, fixed_length=True)
    except Exception as error:
        return jsonify({"error": "Не удалось обработать аудио: %s" % error}), 400
    if arr.size == 0 or float(max(abs(arr))) < 0.005:
        return jsonify({"error": "Запись почти тихая — попробуйте ещё раз ближе к микрофону"}), 400
    name = "%d_%s.wav" % (int(time.time() * 1000), uuid.uuid4().hex[:6])
    path = os.path.join(DATASET_DIR, label, name)
    write_wav(path, arr)
    return jsonify({
        "ok": True,
        "label": label,
        "filename": name,
        "duration": round(len(arr) / 16000.0, 2),
        "stats": {
            "positive": len(_files("positive")),
            "negative": len(_files("negative")),
        },
    })


@app.route("/api/audio/<label>/<filename>")
def get_audio(label, filename):
    parts = _safe_parts(label, filename)
    if not parts:
        return jsonify({"error": "Not found"}), 404
    return send_from_directory(os.path.join(DATASET_DIR, label), parts[0], mimetype="audio/wav")


@app.route("/api/delete/<label>/<filename>", methods=["POST", "DELETE"])
def delete_record(label, filename):
    parts = _safe_parts(label, filename)
    if not parts:
        return jsonify({"error": "Not found"}), 404
    _, path = parts
    if not os.path.exists(path):
        return jsonify({"error": "Файл уже удалён"}), 404
    os.remove(path)
    return jsonify({
        "ok": True,
        "stats": {
            "positive": len(_files("positive")),
            "negative": len(_files("negative")),
        },
    })


@app.route("/api/train", methods=["POST"])
def start_training():
    with _train_lock:
        if _train_state["running"]:
            return jsonify({"error": "Обучение уже идёт"}), 409
        _train_state.update({
            "running": True,
            "progress": 0,
            "logs": ["Запуск обучения..."],
            "result": None,
            "error": None,
            "started_at": time.time(),
        })
    thread = threading.Thread(target=_run_training, daemon=True)
    thread.start()
    return jsonify({"ok": True})


@app.route("/api/train/status")
def train_status():
    with _train_lock:
        state = dict(_train_state)
        state["logs"] = list(_train_state["logs"])
    return jsonify(state)


@app.route("/api/predict", methods=["POST"])
def predict():
    data = request.get_data(cache=False)
    if not data:
        return jsonify({"error": "Пустое аудио"}), 400
    detector = _get_detector()
    if detector is None:
        return jsonify({"error": "Модель ещё не обучена"}), 400
    try:
        conf = detector.predict(data)
    except Exception as error:
        return jsonify({"error": str(error)}), 400
    return jsonify({
        "confidence": round(conf * 100, 1),
        "detected": conf >= detector.threshold,
        "threshold": round(detector.threshold * 100, 1),
    })


if __name__ == "__main__":
    print("Катя Wake Word: http://127.0.0.1:5000", flush=True)
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
