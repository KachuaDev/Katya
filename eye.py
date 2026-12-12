# -*- coding: cp1251 -*-
import gc
import os
import tempfile


class ScreenEye:
    """
    Делает скриншот, сжимает его до ширины 800px
    и сохраняет в JPEG с качеством 65% — быстро даже на слабых ПК.
    """

    def __init__(self, target_size):
        self.target_size = target_size

    def take_screenshot(self, save_path=None):
        if not save_path:
            save_path = os.path.join(tempfile.gettempdir(), "katya_eye.jpg")
        save_dir = os.path.dirname(save_path)
        if save_dir:
            os.makedirs(save_dir, exist_ok=True)
        import mss
        from PIL import Image
        with mss.mss() as sct:
            shot = sct.grab(sct.monitors[1])
            picture = Image.frombytes(
                "RGB", shot.size, shot.bgra, "raw", "BGRX"
            )
            try:
                width, height = picture.size
                max_width = 800
                if width > max_width:
                    new_height = max(
                        1, int(height * (max_width / float(width)))
                    )
                    picture = picture.resize(
                        (max_width, new_height), Image.LANCZOS
                    )
                picture.save(
                    save_path,
                    format="JPEG",
                    quality=65,
                    optimize=True,
                )
            finally:
                try:
                    picture.close()
                except Exception:
                    pass
                del picture
                gc.collect()
        print("Скриншот сохранён:", save_path)
        return save_path