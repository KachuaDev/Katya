# -*- coding: cp1251 -*-
import os


class AppLauncher:
    def __init__(self, scan_now=True):
        self.found_apps = {}
        if scan_now:
            self.scan()

    def _candidate_dirs(self):
        dirs = []
        home = os.path.expanduser("~")
        dirs.append(os.path.join(home, "Desktop"))
        public = os.environ.get("PUBLIC", r"C:\Users\Public")
        dirs.append(os.path.join(public, "Desktop"))
        dirs.append(os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs"))
        dirs.append(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"))
        # remove duplicates while preserving order
        seen = set()
        result = []
        for path in dirs:
            key = os.path.normcase(os.path.normpath(path))
            if key not in seen:
                seen.add(key)
                result.append(path)
        return result

    def scan(self):
        self.found_apps = {}
        for folder in self._candidate_dirs():
            if not os.path.isdir(folder):
                continue
            for root, _, files in os.walk(folder):
                for file_name in files:
                    lower = file_name.lower()
                    if not lower.endswith((".lnk", ".url", ".exe")):
                        continue
                    name = os.path.splitext(file_name)[0].lower().strip()
                    if not name:
                        continue
                    path = os.path.join(root, file_name)
                    # keep first found, but don't overwrite existing name
                    if name not in self.found_apps:
                        self.found_apps[name] = path
        print("Найдено программ:", len(self.found_apps))
        return self.found_apps

    def _normalize(self, text):
        return " ".join((text or "").strip().lower().replace('"', "").replace("'", "").split())

    def run_by_name(self, app_name):
        clean_name = self._normalize(app_name)
        clean_name = clean_name.replace(".", "")
        if not clean_name:
            return False
        if not self.found_apps:
            self.scan()
        if clean_name in self.found_apps:
            os.startfile(self.found_apps[clean_name])
            return True
        # soft match: contains either way
        for key, path in self.found_apps.items():
            if clean_name in key or key in clean_name:
                os.startfile(path)
                return True
        # softer match by tokens
        parts = [p for p in clean_name.split() if len(p) > 2]
        if parts:
            best_key = None
            best_score = 0
            for key in self.found_apps:
                score = sum(1 for p in parts if p in key)
                if score > best_score:
                    best_score = score
                    best_key = key
            if best_key and best_score >= max(1, len(parts) - 1):
                os.startfile(self.found_apps[best_key])
                return True
        return False
