# -*- coding: cp1251 -*-
import psutil
class Optimizer:
    def __init__(self):
        self.ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 1)
        self.model_name = "qwen3-vl:4b"

    def check_ram(self):
        print("Твоя память:", self.ram_gb, "ГБ")
        if self.ram_gb <= 8.5:
            print("Включена сжатая модель Qwen3-VL 2B")
            self.model_name = "qwen3-vl:2b"
        else:
            print("Включена полная версия")
            self.model_name = "qwen3-vl:4b"

    def get_texture_size(self):
        if self.ram_gb <= 8.5:
            return (128, 128)
        else:
            return (512, 512)