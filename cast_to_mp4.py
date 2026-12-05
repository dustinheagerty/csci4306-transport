#!/usr/bin/env python3
"""Renders demo.cast to demo.mp4 (needs: pip install pyte pillow, and ffmpeg)."""
import json, os, subprocess, sys, shutil
import pyte
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FPS, CW, CH = 8, 12, 24
RGB = {"default": (204, 204, 204), "black": (20, 20, 20), "red": (205, 49, 49), "green": (13, 188, 121),
       "brown": (229, 229, 16), "blue": (36, 114, 200), "magenta": (188, 63, 188), "cyan": (17, 168, 205),
       "white": (240, 240, 240)}
BGDEF = (12, 12, 12)
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 20)
ev = [json.loads(l) for l in open(os.path.join(HERE, "demo.cast"))][1:]
sc = pyte.Screen(80, 24)
st = pyte.Stream(sc)
frames = os.path.join("/tmp", "frames")
shutil.rmtree(frames, ignore_errors=True)
os.makedirs(frames)


def color(name, default):
    if name in RGB and name != "default":
        return RGB[name]
    if isinstance(name, str) and len(name) == 6:
        try:
            return tuple(int(name[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            pass
    return default


def render(path):
    img = Image.new("RGB", (80 * CW, 24 * CH), BGDEF)
    d = ImageDraw.Draw(img)
    for y in range(24):
        for x in range(80):
            c = sc.buffer[y][x]
            fg, bg = color(c.fg, RGB["default"]), color(c.bg, BGDEF)
            if c.reverse:
                fg, bg = bg if bg != BGDEF else (12, 12, 12), RGB["default"] if c.bg == "default" else fg
            if bg != BGDEF:
                d.rectangle([x * CW, y * CH, (x + 1) * CW - 1, (y + 1) * CH - 1], fill=bg)
            if c.data.strip():
                d.text((x * CW, y * CH), c.data, font=font, fill=fg)
    img.save(path)


end, i, n, prev, prevpath = ev[-1][0] + 1, 0, 0, None, None
while n / FPS < end:
    T = n / FPS
    while i < len(ev) and ev[i][0] <= T:
        st.feed(ev[i][2])
        i += 1
    sig = (tuple(tuple((c.data, c.fg, c.bg, c.reverse) for c in (sc.buffer[y][x] for x in range(80))) for y in range(24)))
    path = os.path.join(frames, "f%05d.png" % n)
    if sig == prev:
        os.link(prevpath, path)
    else:
        render(path)
        prev, prevpath = sig, path
    n += 1
subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", os.path.join(frames, "f%05d.png"),
                       "-pix_fmt", "yuv420p", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", os.path.join(HERE, "demo.mp4")])
print("wrote demo.mp4")
