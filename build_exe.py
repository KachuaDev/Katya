# -*- coding: utf-8 -*-
"""
Сборка Катя 3.0 в один exe через PyInstaller.

Использование:
    python build.py                  # полная сборка (по умолчанию onefile)
    python build.py --onedir         # папка вместо одного exe (быстрее старт)
    python build.py --console        # с консолью (для отладки)
    python build.py --clean-only     # только почистить артефакты
    python build.py --skip-check     # не проверять зависимости

Результат:
    dist/Katya3.exe                  (при onefile)
    release/Katya3/                  готовая папка для раздачи
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
RELEASE = ROOT / "release"
SPEC_FILE = ROOT / "katya.spec"
ENTRY = ROOT / "PythonApplication1.py"

APP_NAME = "Katya3"

# Модули, которые PyInstaller должен подхватить явно.
# gigachat и ollama грузятся динамически — без hiddenimports будет
# ModuleNotFoundError на этапе логина.
REQUIRED_MODULES = [
    "gigachat",
    "ollama",
    "requests",
    "PIL",
    "psutil",
]
OPTIONAL_MODULES = [
    "vosk",
    "sounddevice",
    "edge_tts",
    "pygame",
]

# Файлы и папки, которые НЕ должны попасть в релиз даже случайно.
FORBIDDEN_IN_RELEASE = [
    "license.key",
    "support_id.txt",
    "eula_accepted.flag",
    "brain_secrets.py",
    ".env",
]


def log(msg: str) -> None:
    print("[build] " + msg)


def fail(msg: str) -> None:
    print("[build][ERROR] " + msg, file=sys.stderr)
    sys.exit(1)


# ---------- Проверки ----------
def check_python() -> None:
    if sys.version_info < (3, 8):
        fail("Нужен Python 3.8+, у вас %s" % sys.version.split()[0])
    log("Python: %s" % sys.version.split()[0])


def check_entry() -> None:
    if not ENTRY.exists():
        fail("Не найден входной файл: %s" % ENTRY)
    log("Входной файл: %s" % ENTRY.name)


def check_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        fail("PyInstaller не установлен. Выполните: pip install pyinstaller")
    try:
        from PyInstaller import __version__ as pi_ver
        log("PyInstaller: %s" % pi_ver)
    except Exception:
        pass


def check_modules() -> None:
    missing_required = []
    missing_optional = []
    for name in REQUIRED_MODULES:
        try:
            __import__(name)
        except Exception:
            missing_required.append(name)
    for name in OPTIONAL_MODULES:
        try:
            __import__(name)
        except Exception:
            missing_optional.append(name)

    if missing_required:
        fail(
            "Не установлены обязательные пакеты: %s\n"
            "Установите: pip install %s"
            % (", ".join(missing_required), " ".join(missing_required))
        )
    if missing_optional:
        log(
            "Не найдены необязательные модули (могут быть нужны voice/music): %s"
            % ", ".join(missing_optional)
        )


def check_textures() -> None:
    textures = ROOT / "textures"
    if not textures.exists():
        log("Папка textures/ отсутствует — фон не будет включён в exe")
        return
    if not (textures / "dg.jpg").exists():
        log("textures/dg.jpg не найден — приложение будет использовать тёмный фон")
    else:
        log("Фон: textures/dg.jpg (OK)")


# ---------- Очистка ----------
def clean_artifacts() -> None:
    for path in (DIST, BUILD, RELEASE):
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
            log("Удалено: %s" % path.name)
    if SPEC_FILE.exists():
        SPEC_FILE.unlink()
        log("Удалено: %s" % SPEC_FILE.name)


# ---------- Генерация .spec ----------
def write_spec(onefile: bool, console: bool, upx: bool) -> None:
    datas_lines = [
        "datas += [('textures', 'textures')]",
        "datas += collect_data_files('gigachat')",
    ]
    textures = ROOT / "textures"
    if not textures.exists():
        datas_lines = ["datas += collect_data_files('gigachat')"]

    # Модель Vosk, если лежит рядом с проектом — кладём внутрь бандла.
    vosk_model_dir = None
    for candidate in ROOT.glob("vosk-model-*"):
        if candidate.is_dir():
            vosk_model_dir = candidate
            break
    if vosk_model_dir is not None:
        datas_lines.append(
            "datas += [('%s', '%s')]" % (vosk_model_dir.name, vosk_model_dir.name)
        )

    icon_line = "icon=None"
    if (ROOT / "katya.ico").exists():
        icon_line = "icon='katya.ico'"

    version_line = "version=None"
    if (ROOT / "version_info.txt").exists():
        version_line = "version='version_info.txt'"

    console_flag = "True" if console else "False"
    upx_flag = "True" if upx else "False"

    if onefile:
        exe_block = """exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='%s',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=%s,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=%s,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    %s,
    %s,
)""" % (APP_NAME, upx_flag, console_flag, icon_line, version_line)
        extra = ""
    else:
        exe_block = """exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='%s',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=%s,
    console=%s,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    %s,
    %s,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=%s,
    upx_exclude=[],
    name='%s',
)""" % (APP_NAME, upx_flag, console_flag, icon_line, version_line, upx_flag, APP_NAME)
        extra = ""

    spec = """# -*- mode: python ; coding: utf-8 -*-
# Этот файл сгенерирован build.py — правки будут перезаписаны.

from PyInstaller.utils.hooks import collect_submodules, collect_data_files

hiddenimports = []
hiddenimports += collect_submodules('gigachat')
hiddenimports += collect_submodules('ollama')

datas = []
%s

a = Analysis(
    ['PythonApplication1.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=['tkinter.test', 'test', 'unittest'],
    noarchive=False,
)

pyz = PYZ(a.pure)

%s
%s
""" % ("\n".join(datas_lines), exe_block, extra)

    SPEC_FILE.write_text(spec, encoding="utf-8")
    log("Сгенерирован: %s" % SPEC_FILE.name)


# ---------- Запуск PyInstaller ----------
def run_pyinstaller() -> None:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        str(SPEC_FILE.name),
    ]
    log("Запуск: " + " ".join(cmd))
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        fail("PyInstaller завершился с кодом %d" % result.returncode)


# ---------- Сборка релиза ----------
def build_release(onefile: bool) -> None:
    RELEASE.mkdir(parents=True, exist_ok=True)
    target = RELEASE / APP_NAME
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)

    if onefile:
        exe_src = DIST / ("%s.exe" % APP_NAME)
        if not exe_src.exists():
            fail("Не найден %s" % exe_src)
        shutil.copy2(exe_src, target / exe_src.name)
        log("Скопировано: %s" % exe_src.name)
    else:
        onedir_src = DIST / APP_NAME
        if not onedir_src.exists():
            fail("Не найдена папка %s" % onedir_src)
        for item in onedir_src.iterdir():
            if item.is_dir():
                shutil.copytree(item, target / item.name)
            else:
                shutil.copy2(item, target / item.name)
        log("Скопирована onedir-сборка")

    # Внешние ресурсы, которые пользователь может менять без пересборки
    textures_src = ROOT / "textures"
    if textures_src.exists():
        shutil.copytree(textures_src, target / "textures")
        log("Скопировано: textures/")

    (target / "music").mkdir(exist_ok=True)
    log("Создано: music/")

    readme = target / "README.txt"
    readme.write_text(
        "Катя 3.0 — голосовой помощник\n"
        "================================\n\n"
        "Запуск: %s%s\n"
        "Первый запуск: примите EULA.\n"
        "Pro-режим: нажмите «Подписка Pro» и введите пароль доступа.\n\n"
        "Папка music/  — положите сюда свои MP3/WAV, Катя их найдёт.\n"
        "Файл license.key создаётся автоматически и привязан к этому ПК.\n"
        "Не переносите его на другой компьютер — Pro там не активируется.\n"
        % (APP_NAME, "" if onefile else ".exe"),
        encoding="utf-8",
    )
    log("Создано: README.txt")

    # Санитарная проверка: никаких секретов рядом с exe
    leaked = [
        name
        for name in FORBIDDEN_IN_RELEASE
        if (target / name).exists()
    ]
    if leaked:
        fail(
            "В папку релиза попали секреты: %s — удалите вручную и проверьте .gitignore"
            % ", ".join(leaked)
        )

    total_size = sum(
        f.stat().st_size for f in target.rglob("*") if f.is_file()
    )
    log(
        "Готово: %s (%.1f МБ)"
        % (target, total_size / (1024 * 1024))
    )


# ---------- Точка входа ----------
def main() -> None:
    parser = argparse.ArgumentParser(description="Сборка Катя 3.0 в exe")
    parser.add_argument(
        "--onedir",
        action="store_true",
        help="Собрать папку вместо одного exe (быстрее запуск)",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="Показать консоль (для отладки трейсбеков)",
    )
    parser.add_argument(
        "--no-upx",
        action="store_true",
        help="Отключить UPX (лечит ложные срабатывания антивирусов)",
    )
    parser.add_argument(
        "--clean-only",
        action="store_true",
        help="Только очистить артефакты и выйти",
    )
    parser.add_argument(
        "--skip-check",
        action="store_true",
        help="Не проверять установленные пакеты",
    )
    args = parser.parse_args()

    log("Корень проекта: %s" % ROOT)
    check_python()
    check_entry()

    if args.clean_only:
        clean_artifacts()
        log("Очистка завершена")
        return

    check_pyinstaller()
    if not args.skip_check:
        check_modules()
    check_textures()

    clean_artifacts()

    onefile = not args.onedir
    write_spec(onefile=onefile, console=args.console, upx=not args.no_upx)

    run_pyinstaller()
    build_release(onefile=onefile)

    log("Сборка успешно завершена")


if __name__ == "__main__":
    main()