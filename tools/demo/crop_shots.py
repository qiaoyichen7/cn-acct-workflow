# -*- coding: utf-8 -*-
"""按 shots_raw/manifest.json 记录的 CSS 像素区域，把 2x 视口截图裁成单张 PNG（输出到 shots/）。"""
import json
import os
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
m = json.load(open("shots_raw/manifest.json", encoding="utf-8"))
os.makedirs("shots", exist_ok=True)
for name, meta in m["shots"].items():
    raw = "shots_raw/" + name + ".png"
    if not os.path.exists(raw):
        print("missing", name)
        continue
    im = Image.open(raw)
    W, H = im.size
    sc = W / 1440.0
    r = meta["rect"]
    box = (int(round(max(0, r["x"]) * sc)), int(round(max(0, r["y"]) * sc)),
           int(round(min(1440, r["x"] + r["w"]) * sc)), int(round(min(960, r["y"] + r["h"]) * sc)))
    im.crop(box).save("shots/" + name + ".png")
print("cropped", len(os.listdir("shots")))
