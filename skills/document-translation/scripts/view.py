"""Inspection images for editing specs.

  view.py N                      whole clean page with 100px grid (prev/vN.png)
  view.py N --blocks [draft]     overlay block boxes + ids from specs/sNN.json (or specs/draft/sNN.json)
  view.py N --crop x0,y0,x1,y1   zoomed crop with px rulers every 20/100 px (prev/vN_crop.png)
  view.py N --en [--crop ...]    same, but on the English preview (run render.py --pages N first)
Outputs printed; open them with the read tool.
"""
import argparse, json
import cv2
import numpy as np

from common import A4, ROOT, geom

PV = ROOT / "prev"; PV.mkdir(exist_ok=True)

ap = argparse.ArgumentParser()
ap.add_argument("n", type=int)
ap.add_argument("--blocks", nargs="?", const="final")
ap.add_argument("--crop")
ap.add_argument("--en", action="store_true")
ap.add_argument("--maxw", type=int, default=1500)
a = ap.parse_args()
n = a.n

img = cv2.imread(str(ROOT / "clean" / f"s{n:02d}.png"))
H, W = img.shape[:2]
if a.en:
    pv = cv2.imread(str(ROOT / "out" / "prev" / f"en_s{n:02d}.png"))
    s, ox, oy = geom(W, H)
    k = pv.shape[1] / A4[0]
    x0, y0 = int(ox * k), int(oy * k)
    pv = pv[y0:y0 + int(H * s * k), x0:x0 + int(W * s * k)]
    img = cv2.resize(pv, (W, H), interpolation=cv2.INTER_CUBIC)

if a.blocks:
    p = ROOT / "specs" / ("draft/" if a.blocks == "draft" else "") / f"s{n:02d}.json"
    spec = json.loads(p.read_text())
    ov = img.copy()
    for b in spec["blocks"]:
        x0, y0, x1, y1 = b["bbox"]
        col = (0, 0, 255) if "en" in b or a.blocks == "draft" else (255, 0, 0)
        cv2.rectangle(ov, (x0, y0), (x1, y1), col, 2)
        if "place" in b:
            px = b["place"]
            cv2.rectangle(ov, (px[0], px[1]), (px[2], px[3]), (0, 160, 0), 2)
        cv2.putText(ov, b["id"], (x0, max(12, y0 - 3)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 200), 2)
    img = ov

if a.crop:
    x0, y0, x1, y1 = [int(v) for v in a.crop.split(",")]
    c = img[y0:y1, x0:x1].copy()
    z = max(1.0, min(4.0, 1400 / max(1, (x1 - x0)), 1400 / max(1, (y1 - y0))))
    c = cv2.resize(c, None, fx=z, fy=z, interpolation=cv2.INTER_CUBIC)
    m = 40
    canvas = np.full((c.shape[0] + m, c.shape[1] + m, 3), 255, np.uint8)
    canvas[m:, m:] = c
    for x in range((x0 // 20 + 1) * 20, x1, 20):
        X = int((x - x0) * z) + m
        big = x % 100 == 0
        cv2.line(canvas, (X, m - (14 if big else 6)), (X, m), (0, 0, 0), 1)
        if big:
            cv2.putText(canvas, str(x), (X - 15, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 180), 1)
            cv2.line(canvas, (X, m), (X, canvas.shape[0]), (255, 180, 180), 1)
    for y in range((y0 // 20 + 1) * 20, y1, 20):
        Y = int((y - y0) * z) + m
        big = y % 100 == 0
        cv2.line(canvas, (m - (14 if big else 6), Y), (m, Y), (0, 0, 0), 1)
        if big:
            cv2.putText(canvas, str(y), (0, Y + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 180), 1)
            cv2.line(canvas, (m, Y), (canvas.shape[1], Y), (255, 180, 180), 1)
    out = PV / f"v{n}{'_en' if a.en else ''}_crop_{x0}_{y0}_{x1}_{y1}.png"
    cv2.imwrite(str(out), canvas)
else:
    if not a.blocks:
        for x in range(100, W, 100):
            cv2.line(img, (x, 0), (x, H), (255, 160, 160), 1)
            cv2.putText(img, str(x), (x + 2, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 0, 0), 2)
        for y in range(100, H, 100):
            cv2.line(img, (0, y), (W, y), (255, 160, 160), 1)
            cv2.putText(img, str(y), (2, y - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 0, 0), 2)
    z = min(1.0, a.maxw / W)
    img = cv2.resize(img, None, fx=z, fy=z, interpolation=cv2.INTER_AREA)
    out = PV / f"v{n}{'_en' if a.en else ''}{'_blk' if a.blocks else ''}.png"
    cv2.imwrite(str(out), img)
print(out)
