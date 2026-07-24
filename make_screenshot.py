#!/usr/bin/env python3
"""生成 CLI --help 的终端风格截图 -> docs/help.png。
ASCII 用 Menlo(等宽,保证 argparse 列对齐), CJK 用 Arial Unicode, 逐字符 fallback。"""
import subprocess
import sys
from PIL import Image, ImageDraw, ImageFont

WMRM = sys.argv[1] if len(sys.argv) > 1 else "wmrm"
MONO = "/System/Library/Fonts/Menlo.ttc"
CJK = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
SIZE = 26
PAD = 34
TITLE_H = 62
BG = (30, 30, 46)
BAR = (43, 43, 63)
COL_PROMPT = (110, 231, 183)   # 绿 $
COL_CMD = (245, 245, 245)      # 命令白
COL_OUT = (186, 194, 222)      # 输出淡灰
COL_DIM = (127, 132, 156)
LINE_H = int(SIZE * 1.5)

mono = ImageFont.truetype(MONO, SIZE)
cjk = ImageFont.truetype(CJK, SIZE)
CW = mono.getbbox("M")[2]  # 等宽字符宽度


def is_cjk(ch):
    o = ord(ch)
    return (0x2E80 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F
            or 0xFF00 <= o <= 0xFFEF or 0x20000 <= o <= 0x2FA1F)


def line_width(s):
    w = 0
    for ch in s:
        w += 2 * CW if is_cjk(ch) else CW
    return w


def draw_line(draw, x, y, s, color):
    for ch in s:
        if is_cjk(ch):
            draw.text((x, y - 2), ch, font=cjk, fill=color)
            x += 2 * CW
        else:
            draw.text((x, y), ch, font=mono, fill=color)
            x += CW


def help_of(*args):
    out = subprocess.run([WMRM, *args, "--help"], capture_output=True, text=True)
    return out.stdout.rstrip("\n")


# 组装内容: (文本, 类型) 类型 in {prompt, out, blank}
lines = []
for cmd in (["--help"], ["inspect", "--help"], ["clean", "--help"], ["batch", "--help"]):
    label = "wmrm " + " ".join(a for a in cmd if a != "--help")
    lines.append(("$ " + label.strip() + " --help", "prompt"))
    for ln in help_of(*[c for c in cmd if c != "--help"]).split("\n"):
        lines.append((ln, "out"))
    lines.append(("", "blank"))
lines.pop()  # 去掉末尾空行

maxw = max(line_width(s) for s, _ in lines)
W = maxw + 2 * PAD
H = TITLE_H + len(lines) * LINE_H + 2 * PAD

img = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img)
# 顶部标题栏 + 三个圆点
d.rectangle([0, 0, W, TITLE_H], fill=BAR)
for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
    d.ellipse([24 + i * 28, 22, 42 + i * 28, 40], fill=c)
draw_line(d, W // 2 - line_width("wmrm — PDF watermark remover") // 2,
          TITLE_H // 2 - SIZE // 2, "wmrm — PDF watermark remover", COL_DIM)

y = TITLE_H + PAD
for s, kind in lines:
    if kind == "prompt":
        draw_line(d, PAD, y, "$ ", COL_PROMPT)
        draw_line(d, PAD + 2 * CW, y, s[2:], COL_CMD)
    elif kind == "out":
        draw_line(d, PAD, y, s, COL_OUT)
    y += LINE_H

import os
os.makedirs("docs", exist_ok=True)
img.save("docs/help.png")
print(f"已生成 docs/help.png  {W}x{H}")
