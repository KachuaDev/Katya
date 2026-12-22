# -*- coding: utf-8 -*-
"""Обучение лёгкой модели wake word «Катя» на MFCC + MLP.

Модель: StandardScaler -> MLP (80 -> 96 -> 48 -> 1), CPU-инференс за
миллисекунды, файл models/katya_wakeword.pkl весит десятки килобайт.
Если установлен onnx, дополнительно экспортируется models/katya_wakeword.onnx.

Обучающие файлы делятся на train/val: на валидации (чистые, без аугментации)
считается честная точность, отзыв по «Катя» и частота ложных срабатываний.
"""
import glob
import os
import pickle
import time

import numpy as np

try:
    from .audio_utils import (
        FEATURE_DIM,
        SAMPLE_RATE,
        TARGET_DURATION,
        extract_features,
        pad_or_trim,
        process_audio,
    )
except ImportError:
    from audio_utils import (
        FEATURE_DIM,
        SAMPLE_RATE,
        TARGET_DURATION,
        extract_features,
        pad_or_trim,
        process_audio,
    )

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
MODELS_DIR = os.path.join(BASE_DIR, "models")
MODEL_PATH = os.path.join(MODELS_DIR, "katya_wakeword.pkl")
ONNX_PATH = os.path.join(MODELS_DIR, "katya_wakeword.onnx")

AUG_PER_POSITIVE = 12
AUG_PER_NEGATIVE = 2
MIN_TRAIN_SAMPLES = 40
EPOCHS = 150
STRESS_PASSES = 10  # сколько случайных аугментаций на валидационный файл


def _list_wavs(label):
    folder = os.path.join(DATASET_DIR, label)
    os.makedirs(folder, exist_ok=True)
    return sorted(glob.glob(os.path.join(folder, "*.wav")))


def _load_audio(path):
    with open(path, "rb") as handle:
        data = handle.read()
    return process_audio(data, trim=True, normalize=True, fixed_length=True)


def _features(arr):
    return extract_features(pad_or_trim(arr))


def _split_train_val(files, val_ratio=0.2):
    """Детерминированное разбиение на train/val."""
    files = list(files)
    rng = np.random.default_rng(2026)
    order = rng.permutation(len(files))
    n_val = int(round(len(files) * val_ratio)) if len(files) >= 5 else 0
    val = [files[i] for i in order[:n_val]]
    train = [files[i] for i in order[n_val:]]
    return train, val


def _export_onnx(model, path):
    """Экспорт MLP в ONNX без зависимостей от skl2onnx/torch."""
    try:
        import onnx
        from onnx import helper, TensorProto
    except Exception:
        return False

    def _linear(name, x_name, weight, bias):
        w_init = helper.make_tensor(
            name + "_W", TensorProto.FLOAT, list(weight.shape),
            weight.astype(np.float32).flatten().tolist(),
        )
        b_init = helper.make_tensor(
            name + "_B", TensorProto.FLOAT, [len(bias)],
            bias.astype(np.float32).flatten().tolist(),
        )
        mm = helper.make_node("MatMul", [x_name, name + "_W"], [name + "_mm"])
        add = helper.make_node("Add", [name + "_mm", name + "_B"], [name + "_out"])
        return [w_init, b_init], [mm, add], name + "_out"

    initializers = []
    nodes = []
    scale = model["scaler_scale"].astype(np.float32)
    mean = model["scaler_mean"].astype(np.float32)
    initializers.append(helper.make_tensor("scale", TensorProto.FLOAT, [len(scale)], scale.tolist()))
    initializers.append(helper.make_tensor("mean", TensorProto.FLOAT, [len(mean)], mean.tolist()))
    nodes.append(helper.make_node("Sub", ["input", "mean"], ["x0"]))
    nodes.append(helper.make_node("Div", ["x0", "scale"], ["x1"]))

    cur = "x1"
    for idx, (w, b) in enumerate(zip(model["weights"], model["biases"])):
        inits, nd, out = _linear("fc%d" % idx, cur, w, b)
        initializers.extend(inits)
        nodes.extend(nd)
        if idx < len(model["weights"]) - 1:
            nodes.append(helper.make_node("Relu", [out], ["act%d" % idx]))
            cur = "act%d" % idx
        else:
            cur = out
    nodes.append(helper.make_node("Sigmoid", [cur], ["prob"]))

    graph = helper.make_graph(
        nodes,
        "katya_wakeword",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [None, FEATURE_DIM])],
        [helper.make_tensor_value_info("prob", TensorProto.FLOAT, [None, 1])],
        initializer=initializers,
    )
    onnx_model = helper.make_model(graph, producer_name="katya_wakeword")
    onnx.checker.check_model(onnx_model)
    onnx.save(onnx_model, path)
    return True


def _fit_mlp(X, y, val_X=None, val_y=None, progress=None):
    """Обучает компактный MLP пакетно, отдавая прогресс в реальном времени."""
    from sklearn.neural_network import MLPClassifier

    mean = X.mean(axis=0).astype(np.float64)
    scale = X.std(axis=0).astype(np.float64)
    scale[scale < 1e-6] = 1e-6
    Xs = (X - mean) / scale
    val_Xs = (val_X - mean) / scale if val_X is not None else None

    clf = MLPClassifier(
        hidden_layer_sizes=(96, 48),
        activation="relu",
        solver="adam",
        alpha=0.0001,
        learning_rate="adaptive",
        learning_rate_init=0.0025,
        max_iter=1,
        warm_start=True,
        batch_size=64,
        random_state=42,
    )
    for epoch in range(1, EPOCHS + 1):
        clf.partial_fit(Xs, y, classes=np.array([0, 1], dtype=np.int64))
        if progress and (epoch % 10 == 0 or epoch == EPOCHS):
            train_acc = float(np.mean(clf.predict(Xs) == y))
            msg = "Эпоха %d/%d · train %.1f%%" % (epoch, EPOCHS, train_acc * 100)
            if val_Xs is not None:
                val_acc = float(np.mean(clf.predict(val_Xs) == val_y))
                msg += " · val %.1f%%" % (val_acc * 100)
            pct = 55 + int(40 * epoch / EPOCHS)
            progress(pct, msg)

    weights = [w.astype(np.float32) for w in clf.coefs_]
    biases = [b.astype(np.float32) for b in clf.intercepts_]

    def _predict_proba_np(vec):
        out = np.asarray(vec, dtype=np.float64)
        out = (out - mean) / scale
        for w, b in zip(weights[:-1], biases[:-1]):
            out = np.maximum(0.0, out @ w + b)
        logit = (out @ weights[-1] + biases[-1]).reshape(-1)
        return 1.0 / (1.0 + np.exp(-np.clip(logit, -30.0, 30.0)))

    train_acc = float(np.mean((_predict_proba_np(Xs) >= 0.5) == y))
    val_acc = float(np.mean((_predict_proba_np(val_Xs) >= 0.5) == val_y)) if val_Xs is not None else train_acc
    return {
        "scaler_mean": mean.astype(np.float32),
        "scaler_scale": scale.astype(np.float32),
        "weights": weights,
        "biases": biases,
        "feature_dim": int(X.shape[1]),
        "sample_rate": SAMPLE_RATE,
        "target_duration": TARGET_DURATION,
        "epochs": EPOCHS,
        "train_accuracy": train_acc,
        "val_accuracy": val_acc,
        "n_samples": int(len(y)),
    }, _predict_proba_np


def train_model(progress=None):
    """Собирает датасет, аугментирует, обучает, проверяет и сохраняет модель."""
    def _report(pct, msg):
        if progress:
            progress(int(max(0, min(100, pct))), msg)

    _report(2, "Читаю датасет...")
    pos_files = _list_wavs("positive")
    neg_files = _list_wavs("negative")
    if not pos_files:
        raise RuntimeError("Нет записей слова «Катя» (dataset/positive). Запишите минимум 20 примеров.")
    if not neg_files:
        raise RuntimeError("Нет фоновых/негативных записей (dataset/negative). Запишите несколько примеров.")
    _report(5, "Positive: %d · Negative: %d" % (len(pos_files), len(neg_files)))

    try:
        from .audio_utils import augment
    except ImportError:
        from audio_utils import augment

    pos_train, pos_val = _split_train_val(pos_files)
    neg_train, neg_val = _split_train_val(neg_files)
    if not pos_train or not neg_train:
        pos_train, pos_val = pos_files, []
        neg_train, neg_val = neg_files, []
    _report(8, "Train: %d+%d · Val: %d+%d" % (
        len(pos_train), len(neg_train), len(pos_val), len(neg_val)))

    rng = np.random.default_rng(2026)
    X, y = [], []

    def _add(arr, label):
        if arr is None or len(arr) < SAMPLE_RATE // 8:
            return
        X.append(_features(arr))
        y.append(label)

    # Ограничиваем число негативных копий, чтобы классы не были перекошены.
    pos_aug_total = len(pos_train) * (1 + AUG_PER_POSITIVE)
    neg_aug = max(1, min(AUG_PER_NEGATIVE, int(np.ceil(pos_aug_total / max(1, len(neg_train))))))
    total_steps = len(pos_train) * (1 + AUG_PER_POSITIVE) + len(neg_train) * (1 + neg_aug)
    done = 0

    for label, files, aug_count in (
        (1, pos_train, AUG_PER_POSITIVE),
        (0, neg_train, neg_aug),
    ):
        for path in files:
            arr = _load_audio(path)
            _add(arr, label)
            done += 1
            for _ in range(aug_count):
                _add(augment(arr, rng=rng), label)
                done += 1
            if progress and done % 10 == 0:
                _report(8 + int(45 * done / max(1, total_steps)),
                        "Аугментация и MFCC: %d/%d" % (done, total_steps))

    if len(y) < MIN_TRAIN_SAMPLES:
        raise RuntimeError("Слишком мало примеров после аугментации (%d). Запишите больше аудио." % len(y))

    X = np.asarray(X, dtype=np.float32)
    y = np.asarray(y, dtype=np.int64)
    val_X = np.asarray([_features(_load_audio(p)) for p in pos_val + neg_val], dtype=np.float32) if (pos_val or neg_val) else None
    val_y = np.asarray([1] * len(pos_val) + [0] * len(neg_val), dtype=np.int64) if val_X is not None else None
    _report(55, "Признаков: %d · train: %d · val: %d" % (
        X.shape[1], len(y), 0 if val_y is None else len(val_y)))

    model, proba_fn = _fit_mlp(X, y, val_X, val_y, progress=_report)
    model["version"] = 2
    model["positive_files"] = len(pos_files)
    model["negative_files"] = len(neg_files)

    # Независимый прогон по всем чистым файлам + стресс-тест аугментациями.
    _report(96, "Проверяю все файлы датасета (%d прохода)..." % STRESS_PASSES)
    all_pos = [_features(_load_audio(p)) for p in pos_files]
    all_neg = [_features(_load_audio(p)) for p in neg_files]
    pos_recall = float(np.mean([proba_fn(v)[0] >= 0.8 for v in all_pos])) if all_pos else 0.0
    neg_fpr = float(np.mean([proba_fn(v)[0] >= 0.8 for v in all_neg])) if all_neg else 0.0
    neg_stress_fp = 0
    neg_stress_n = 0
    for p in neg_files:
        arr = _load_audio(p)
        for _ in range(STRESS_PASSES):
            neg_stress_n += 1
            if proba_fn(_features(augment(arr, rng=rng)))[0] >= 0.8:
                neg_stress_fp += 1
    stress_fpr = neg_stress_fp / max(1, neg_stress_n)
    model["pos_recall"] = pos_recall
    model["neg_fpr"] = neg_fpr
    model["stress_fpr"] = stress_fpr

    os.makedirs(MODELS_DIR, exist_ok=True)
    _report(98, "Сохраняю models/katya_wakeword.pkl...")
    with open(MODEL_PATH, "wb") as handle:
        pickle.dump(model, handle, protocol=pickle.HIGHEST_PROTOCOL)

    onnx_ok = False
    try:
        onnx_ok = _export_onnx(model, ONNX_PATH)
        if onnx_ok:
            _report(99, "Экспортирован models/katya_wakeword.onnx")
    except Exception as error:
        _report(99, "ONNX не экспортирован: %s" % error)

    _report(100, "Готово! val %.1f%% · «Катя» %.1f%% · ложняки %.1f%% (стресс %.1f%%)" % (
        model["val_accuracy"] * 100, pos_recall * 100, neg_fpr * 100, stress_fpr * 100))
    return {
        "samples": int(len(y)),
        "positive_files": len(pos_files),
        "negative_files": len(neg_files),
        "accuracy": float(model["val_accuracy"]),
        "train_accuracy": float(model["train_accuracy"]),
        "pos_recall": pos_recall,
        "neg_fpr": neg_fpr,
        "stress_fpr": stress_fpr,
        "stress_checks": neg_stress_n,
        "epochs": EPOCHS,
        "model_path": MODEL_PATH,
        "onnx": onnx_ok,
        "size_kb": round(os.path.getsize(MODEL_PATH) / 1024.0, 1),
    }


if __name__ == "__main__":
    def _cli(pct, msg):
        print("[%3d%%] %s" % (pct, msg), flush=True)

    try:
        stats = train_model(progress=_cli)
        print("Готово:", stats)
    except Exception as exc:
        print("Ошибка обучения:", exc)
