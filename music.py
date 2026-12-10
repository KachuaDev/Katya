# -*- coding: cp1251 -*-
import ctypes
import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request

SUPPORTED_MUSIC = (".mp3", ".wav", ".wma")
MUSIC_EMPTY = (
    "Не нашла музыку на компьютере. "
    "Положи MP3 или WAV в папку music рядом с программой."
)


class MusicPlayer:
    def __init__(self, base_dir, scan_now=True):
        self.base_dir = base_dir
        self.local_music_dir = os.path.join(self.base_dir, "music")
        os.makedirs(self.local_music_dir, exist_ok=True)
        self.tracks = []
        self.index = -1
        self.alias = "katya_music"
        self.opened = False
        self.paused = False
        self.started_at = 0.0
        self.display_title = ""
        self._mci = None
        if os.name == "nt":
            try:
                self._mci = ctypes.windll.winmm.mciSendStringW
                self._mci.argtypes = [
                    ctypes.c_wchar_p,
                    ctypes.c_wchar_p,
                    ctypes.c_uint,
                    ctypes.c_void_p,
                ]
                self._mci.restype = ctypes.c_uint
            except Exception:
                self._mci = None
        if scan_now:
            self.scan()

    def _send(self, command):
        if self._mci is None:
            return 1, ""
        buffer = ctypes.create_unicode_buffer(512)
        try:
            code = self._mci(command, buffer, 511, None)
        except Exception:
            return 1, ""
        return code, buffer.value

    def _music_folder(self):
        if os.name == "nt":
            try:
                buffer = ctypes.create_unicode_buffer(260)
                ctypes.windll.shell32.SHGetFolderPathW(None, 13, None, 0, buffer)
                if buffer.value:
                    return buffer.value
            except Exception:
                pass
        return os.path.join(os.path.expanduser("~"), "Music")

    def scan(self):
        found = []
        seen = set()
        home = os.path.expanduser("~")
        groups = [
            [self.local_music_dir, self._music_folder()],
            [
                self.base_dir,
                os.path.join(home, "Downloads"),
                os.path.join(home, "Desktop"),
            ],
        ]
        for folders in groups:
            for folder in folders:
                if not os.path.isdir(folder):
                    continue
                for root, dirs, files in os.walk(folder):
                    dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                    for name in sorted(files):
                        if name.lower().endswith(SUPPORTED_MUSIC):
                            full = os.path.join(root, name)
                            key = full.lower()
                            if key not in seen:
                                seen.add(key)
                                found.append(full)
            if found:
                break
        found.sort(key=lambda path: os.path.basename(path).lower())
        self.tracks = found
        return self.tracks

    def _close(self):
        if self.opened:
            self._send("close " + self.alias)
        self.opened = False
        self.paused = False
        self.started_at = 0.0
        self.display_title = ""

    def play(self, index=None, title=""):
        if not self.tracks:
            self.scan()
        if not self.tracks:
            return None
        if index is None:
            if self.index < 0:
                self.index = 0
        else:
            self.index = index % len(self.tracks)
        self._close()
        path = self.tracks[self.index]
        ext = os.path.splitext(path)[1].lower()
        kind = "waveaudio" if ext == ".wav" else "mpegvideo"
        code, _ = self._send('open "%s" type %s alias %s' % (path, kind, self.alias))
        if code != 0:
            code, _ = self._send('open "%s" alias %s' % (path, self.alias))
        if code != 0:
            self.opened = False
            return None
        self.opened = True
        self.display_title = title
        self._send("setaudio %s volume to 700" % self.alias)
        self._send("play " + self.alias)
        self.started_at = time.time()
        return path

    def play_file(self, path, title=""):
        self._close()
        self.tracks = [path]
        self.index = 0
        return self.play(0, title)

    def toggle_pause(self):
        if not self.opened:
            return False
        if self.paused:
            self._send("resume " + self.alias)
            self.paused = False
            self.started_at = time.time()
        else:
            self._send("pause " + self.alias)
            self.paused = True
        return True

    def stop(self):
        self._close()

    def next(self):
        if not self.tracks:
            return None
        if self.index < 0:
            return self.play(0)
        return self.play(self.index + 1)

    def prev(self):
        if not self.tracks:
            return None
        if self.index < 0:
            return self.play(0)
        return self.play(self.index - 1)

    def current_name(self):
        if self.display_title:
            return self.display_title
        if 0 <= self.index < len(self.tracks):
            return os.path.splitext(os.path.basename(self.tracks[self.index]))[0]
        return ""

    def mode(self):
        if not self.opened:
            return "closed"
        code, value = self._send("status %s mode" % self.alias)
        if code != 0:
            return "closed"
        return value.strip().lower()
