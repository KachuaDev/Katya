# -*- coding: cp1251 -*-
import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("Устанавливаю PyInstaller...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconsole",
        "--onefile",
        "--clean",
        "--name",
        "Katya",
        "--add-data",
        "textures;textures",
        "--hidden-import",
        "pyttsx3.drivers",
        "--hidden-import",
        "pyttsx3.drivers.sapi5",
        "PythonApplication1.py",
    ]

    print("Собираю Katya.exe... Это может занять 1-2 минуты.")
    subprocess.check_call(cmd)
    print("Готово! EXE лежит в:", os.path.join(BASE_DIR, "dist"))


if __name__ == "__main__":
    main()
