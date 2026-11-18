import sys
import fitz
import numpy as np
from scipy.ndimage import median_filter, uniform_filter

# Usage: clean_scan_wm.py IN.pdf OUT.pdf
# Removes a tiled, multiply-blended gray/green/blue watermark from full-page scans:
#  - white background: light non-red pixels -> white
#  - red UL ribbon: invert the multiply blend using the ribbon's own blue-vs-red relation
#    (clean ribbon: B ~= C0 + C1*R, so watermark factor w = (B - C1*R) / C0)

C0, C1 = 27.93, 0.0337
RIBBON = 1150  # top-left square (px at 300 dpi) holding the UL certificate ribbon


def fix_ribbon(a):
    reg = a[:RIBBON, :RIBBON].astype(float)
    r, g, b = reg[..., 0], reg[..., 1], reg[..., 2]
    m = ((r > g + 25) & (r > b + 25) & (g < 20)).astype(float)
    if m.mean() < 0.3:
        return
    w = np.clip((b - C1 * r) / C0, 0.5, 1.0)
    ws = uniform_filter(w * m, 9) / np.maximum(uniform_filter(m, 9), 1e-6)
    ws = np.clip(np.where(ws > 0.95, 1.0, ws), 0.5, 1.0)
    for i in (0, 2):
        reg[..., i] = np.where(m > 0, np.clip(reg[..., i] / ws, 0, 255), reg[..., i])
    # Ribbon is a smooth gradient: replace residual outliers with a robust local mean.
    inner = uniform_filter(m, 7) > 0.999
    good = inner.copy()
    for size in (41, 81, 121):
        for i in (0, 1, 2):
            ch = reg[..., i]
            s = uniform_filter(ch * good, size) / np.maximum(uniform_filter(good.astype(float), size), 1e-6)
            if i == 0:
                good = inner & (np.abs(ch - s) < 4)
        smooth = [uniform_filter(reg[..., i] * good, size) / np.maximum(uniform_filter(good.astype(float), size), 1e-6) for i in range(3)]
    for i in range(3):
        reg[..., i] = np.where(inner & ~good, smooth[i], reg[..., i])
        reg[..., i] = np.where(inner, median_filter(reg[..., i], 7), reg[..., i])
    a[:RIBBON, :RIBBON] = np.clip(reg, 0, 255).astype(np.uint8)


src, dst = sys.argv[1], sys.argv[2]
doc = fitz.open(src)
out = fitz.open()
for page in doc:
    pm = fitz.Pixmap(doc, page.get_images(full=True)[0][0])
    if pm.n != 3:
        pm = fitz.Pixmap(fitz.csRGB, pm)
    a = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width, 3).copy()
    fix_ribbon(a)
    r, g, b = (a[..., i].astype(int) for i in range(3))
    reddish = (r > g + 25) & (r > b + 25)
    a[(a.min(axis=2) >= 150) & ~reddish] = 255
    clean = fitz.Pixmap(fitz.csRGB, pm.width, pm.height, a.tobytes(), False)
    p = out.new_page(width=page.rect.width, height=page.rect.height)
    p.insert_image(p.rect, stream=clean.tobytes("jpg", jpg_quality=88))
out.save(dst, garbage=4, deflate=True)
print(dst, out.page_count, "pages")
