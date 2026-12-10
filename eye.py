# -*- coding: cp1251 -*-
import os
import tempfile

import mss
from PIL import Image


class ScreenEye:
    def __init__(self, target_size):
        self.target_size = target_size

    def take_screenshot(self, save_path=None):
        if not save_path:
            save_path = os.path.join(tempfile.gettempdir(), "katya_eye.jpg")
        save_dir = os.path.dirname(save_path)
        if save_dir:
            os.makedirs(save_dir, exist_ok=True)
        with mss.mss() as sct:
            shot = sct.grab(sct.monitors[1])
            picture = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            small_img = picture.resize(self.target_size)
            small_img.save(save_path)
        print("Скриншот сохранён:", save_path)
        return save_path
