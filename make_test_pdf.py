#!/usr/bin/env python3
"""生成一个含三种水印的测试 PDF: 图层(OCG)水印 + 旋转文字水印 + 图片Logo水印。"""
import fitz

doc = fitz.open()
ocg = doc.add_ocg("Watermark Layer", on=True)  # 图层水印

# 造一个红色小方块当 Logo 图片
pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40), False)
pix.set_rect(pix.irect, (220, 40, 40))
img_bytes = pix.tobytes("png")

for i in range(3):
    page = doc.new_page(width=595, height=842)
    # 正常正文内容
    page.insert_text((72, 100), f"这是第 {i+1} 页的正文内容 body text.", fontsize=14)
    page.insert_text((72, 130), "Real content that must be preserved.", fontsize=12)
    # 1) 图层水印: 放在 OCG 里
    page.insert_text((150, 400), "CONFIDENTIAL-LAYER", fontsize=30,
                     color=(0.8, 0.8, 0.8), oc=ocg)
    # 2) 旋转的文字叠加水印
    page.insert_text((180, 700), "SAMPLE 样品", fontsize=40,
                     color=(0.85, 0.85, 0.85), rotate=90)
    # 3) 图片 Logo 水印 (每页右上角, 同一张图)
    page.insert_image(fitz.Rect(500, 40, 540, 80), stream=img_bytes)

doc.save("test.pdf")
print("已生成 test.pdf (3 页, 含 OCG/文字/图片 三种水印)")
