"""Conservative cleanup + deskew of scanned pages. Born-digital pages are copied unchanged.

  preprocess.py [N ...]        source page numbers (default: every page in src/)

Output: clean/sNN.png (NN = two-digit source page number), and clean/meta.json with angles.
"""
import argparse, json, shutil, sys
from pathlib import Path
import cv2
import numpy as np

from common import ProjectError
from original import extracted

SRC = Path("src")
OUT = Path("clean"); OUT.mkdir(exist_ok=True)


def skew_angle(gray):
    # binarize text, use projection-profile sharpness over candidate angles
    h, w = gray.shape
    scale = 1200 / max(h, w)
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    bw = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    # ignore outer 4% (scan borders / page edges)
    mh, mw = int(bw.shape[0] * .04), int(bw.shape[1] * .04)
    bw[:mh] = 0; bw[-mh:] = 0; bw[:, :mw] = 0; bw[:, -mw:] = 0
    c = (bw.shape[1] / 2, bw.shape[0] / 2)

    def score(a):
        M = cv2.getRotationMatrix2D(c, a, 1.0)
        r = cv2.warpAffine(bw, M, (bw.shape[1], bw.shape[0]), flags=cv2.INTER_NEAREST)
        p = r.sum(1).astype(np.float64)
        return np.sum(np.diff(p) ** 2)

    best = max(np.arange(-3, 3.01, 0.1), key=score)
    fine = max(np.arange(best - 0.1, best + 0.101, 0.02), key=score)
    return float(fine)


def clean(img):
    f = img.astype(np.float32)
    # per-channel paper white point (robust high percentile of bright pixels) -> neutral white
    lum = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bright = lum >= np.percentile(lum, 60)
    white = np.array([np.percentile(f[..., i][bright], 90) for i in range(3)])
    white = np.maximum(white, 160)
    black = np.array([np.percentile(f[..., i], 0.5) for i in range(3)])
    black = np.minimum(black, 60) * 0.6  # deepen blacks only partially
    f = (f - black) / (white - black) * 255.0
    f = np.clip(f, 0, 255)
    # gentle gamma to darken faded strokes slightly without crushing light tints
    f = 255.0 * (f / 255.0) ** 1.08
    # mild unsharp mask for blurry text
    blur = cv2.GaussianBlur(f, (0, 0), 1.2)
    f = cv2.addWeighted(f, 1.35, blur, -0.35, 0)
    return np.clip(f, 0, 255).astype(np.uint8)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pages", nargs="*", type=int)
    only = set(ap.parse_args().pages)
    meta = {}
    files = sorted(SRC.glob("p-*.png"))
    if not files:
        sys.exit("no src/p-NNN.png; run extract first")
    try:
        kinds = extracted()["kinds"]
    except ProjectError as e:
        sys.exit(str(e))
    for fp in files:
        n = int(fp.stem.split("-")[1]) + 1
        if only and n not in only:
            continue
        img = cv2.imread(str(fp), cv2.IMREAD_COLOR)
        if kinds[str(n)] == "digital":
            shutil.copyfile(fp, OUT / f"s{n:02d}.png")
            meta[n] = {"angle": 0.0, "w": img.shape[1], "h": img.shape[0]}
            print(n, "born-digital, copied unchanged", flush=True)
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        a = skew_angle(gray)
        if abs(a) >= 0.05:
            h, w = gray.shape
            M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
            img = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        out = clean(img)
        cv2.imwrite(str(OUT / f"s{n:02d}.png"), out)
        meta[n] = {"angle": a, "w": out.shape[1], "h": out.shape[0]}
        print(n, round(a, 2), flush=True)
    mp = OUT / "meta.json"
    old = json.loads(mp.read_text()) if mp.exists() else {}
    old.update({str(k): v for k, v in meta.items()})
    mp.write_text(json.dumps(old, indent=1))


if __name__ == "__main__":
    main()
