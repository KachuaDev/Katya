# -*- coding: utf-8 -*-
import gc
import os
import tempfile


class ScreenEye:
    """
    Делает скриншот, сжимает его и сохраняет в JPEG.
    Для штурмана используется маленький быстрый кадр (512px, JPEG 50%).
    """

    def __init__(self, target_size):
        self.target_size = target_size
        self._last_small = None

    def take_screenshot(self, save_path=None, max_width=512, quality=50):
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
                if width > max_width:
                    new_height = max(1, int(height * (max_width / float(width))))
                    picture = picture.resize((max_width, new_height), Image.LANCZOS)
                picture.save(
                    save_path,
                    format="JPEG",
                    quality=quality,
                    optimize=True,
                )
            finally:
                try:
                    picture.close()
                except Exception:
                    pass
                del picture
                gc.collect()
        return save_path

    def take_screenshot_fast(self, save_path=None):
        """Маленький скриншот для штурмана/облака: быстро передаётся."""
        return self.take_screenshot(save_path=save_path, max_width=512, quality=50)

    def has_major_change(self, image_path, threshold=6.0):
        """True, если кадр заметно изменился относительно предыдущего."""
        try:
            from PIL import Image, ImageChops, ImageStat
            img = Image.open(image_path).convert("L").resize((96, 54))
            try:
                if self._last_small is None:
                    self._last_small = img.copy()
                    return True
                diff = ImageChops.difference(img, self._last_small)
                stat = ImageStat.Stat(diff)
                mean_diff = stat.mean[0] if stat.mean else 0.0
                # Обновляем эталон только когда есть изменение, чтобы не "плыть".
                if mean_diff >= threshold:
                    self._last_small = img.copy()
                    return True
                return False
            finally:
                try:
                    img.close()
                except Exception:
                    pass
        except Exception:
            # При ошибке детектора лучше не блокировать штурмана.
            return True

    def reset_motion(self):
        self._last_small = None
