"""Scan PDF -> src/p-NNN.png, one image per page (NNN = page number - 1).

  extract.py SCAN.pdf

A page that is just one upright full-page image is extracted at its native pixels, without resampling.
Any other page (rotated, several images, visible text or drawings on top) is rendered at the highest
resolution of its images, at least 300 dpi. Prints the source SHA-256 for specs/project.json.
"""
import argparse
import hashlib
from pathlib import Path

import pymupdf

MIN_DPI = 300


def native_image(doc, page, infos):
    """Pixmap of the page's only content if that is one upright full-page image, else None."""
    if len(infos) != 1 or not infos[0]["xref"] or page.rotation or page.first_annot or page.get_drawings():
        return None
    if any(span["type"] != 3 for span in page.get_texttrace()):  # 3 = invisible OCR text
        return None
    a, b, c, d, _, _ = infos[0]["transform"]
    box, rect = pymupdf.Rect(infos[0]["bbox"]), page.rect
    tol = 0.02 * max(rect.width, rect.height)
    if abs(b) > 0.01 or abs(c) > 0.01 or a <= 0 or d <= 0 or max(abs(p - q) for p, q in zip(box, rect)) > tol:
        return None
    if doc.xref_get_key(infos[0]["xref"], "SMask")[0] != "null":
        return None
    pix = pymupdf.Pixmap(doc, infos[0]["xref"])
    if pix.colorspace is None:  # stencil mask
        return None
    return pix if pix.n == 3 and not pix.alpha else pymupdf.Pixmap(pymupdf.csRGB, pix)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path)
    a = ap.parse_args()
    out = Path("src")
    out.mkdir(exist_ok=True)
    with pymupdf.open(a.pdf) as doc:
        for old in out.glob("p-*.png"):
            old.unlink()
        for i, page in enumerate(doc):
            infos = page.get_image_info(xrefs=True)
            pix, how = native_image(doc, page, infos), "native"
            if pix is None:
                native = [72 * im["width"] / pymupdf.Rect(im["bbox"]).width for im in infos
                          if pymupdf.Rect(im["bbox"]).width > 0.5 * page.rect.width]
                dpi = round(max([MIN_DPI, *native]))
                pix, how = page.get_pixmap(dpi=dpi), f"rendered at {dpi} dpi"
            pix.save(out / f"p-{i:03d}.png")
            print(f"page {i + 1}: {pix.width}x{pix.height} {how}")
    print("sha256:", hashlib.sha256(a.pdf.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
