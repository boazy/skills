"""Tighten approximate rects to the ink they contain.

  snap.py N x0,y0,x1,y1 [x0,y0,x1,y1 ...]
Prints the tight bbox of pixels that contrast with the rect's border colour (works for dark-on-light and
light-on-dark). Give a rect slightly larger than the text and not touching other strokes/lines.
"""
import sys
import cv2
import numpy as np

from common import CLEAN

if {"-h", "--help"} & set(sys.argv):
    print(__doc__)
    sys.exit()
if len(sys.argv) < 3:
    sys.exit(__doc__)
n = int(sys.argv[1])
img = cv2.imread(str(CLEAN / f"s{n:02d}.png")).astype(np.int16)
for arg in sys.argv[2:]:
    x0, y0, x1, y1 = [int(v) for v in arg.split(",")]
    sub = img[y0:y1, x0:x1]
    border = np.concatenate([sub[0], sub[-1], sub[:, 0], sub[:, -1]])
    bg = np.median(border, 0)
    diff = np.abs(sub - bg).max(2)
    m = (diff > 70).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    ys, xs = np.nonzero(m)
    if len(xs) == 0:
        print(arg, "-> no ink")
        continue
    print(f"{arg} -> [{x0 + xs.min()},{y0 + ys.min()},{x0 + xs.max() + 1},{y0 + ys.max() + 1}]  bg={bg.astype(int)[::-1].tolist()}")
