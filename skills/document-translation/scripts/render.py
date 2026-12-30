"""Build the English PDF (JA erased, EN vector text) and the Japanese one.

original.py decides which original pages the Japanese PDF keeps. If it keeps all, the file is a copy of the
input. If it keeps some, the others are replaced inside a copy of the input by the cleaned scan with an
invisible Japanese text layer. If it keeps none, the PDF is built from such pages, with links and bookmarks.

Usage:
  render.py                 full build: both PDFs -> out/staging -> verify.py gate -> publish_dir.
                            Publishes BOTH or NOTHING. Exit 0 published, 1 QA failed, 2 NO FIT/build error.
  render.py --pages 3,6     English (or --lang ja) previews only, out/prev/; exit 2 if any NO FIT

Spec files: specs/sNN.json  (NN = source page). Coordinates: clean-image pixels (clean/sNN.png).
Page keys:
  printed_page   number printed on the page, verified visually ("" if none) - drives TOC mapping/labels
  label          PDF page label override (e.g. "Cover", "Back cover", "Blank")
  blank, note    blank: true for an intentionally blank page (needs note, no blocks, checked for ink)
  body_pt, min_pt  default English size; shrink floor (default 5 pt; below = NO FIT)
Block keys:
  id, bbox [x0,y0,x1,y1]   Japanese text region (text layer; default erase and placement rect)
  ja   [str, ...]           verified Japanese transcription, one entry per visual line (〓 = illegible char)
  en   str                  English HTML (<b>, <i>, <br>, <span style="color:#c00">); "" = erase only
  keep str                  reason the Japanese stays without English / stays visible (required then)
  heading int (+heading_en) visually verified heading level; drives generated navigation (no printed TOC)
  erase  [[x0,y0,x1,y1],..] | false   rects to erase (default [bbox]); false requires keep
  place  [x0,y0,x1,y1]      rect for English text (default bbox)
  bg     "auto" | "#rrggbb" | "inpaint"   erase fill (default auto = median of ring around rect)
  color  "auto" | "#rrggbb" text color (auto: white on dark bg, else near-black)
  size, min_pt              max font size in pt (default page body_pt); per-block shrink floor
  bold, italic   bool
  align  left|center|right|justify  (default left)
  valign top|middle|bottom (default middle for 1-line blocks, else top)
  rotate 0|90|270           rotation of English text (270 = reads top-to-bottom)
  vertical bool             Japanese is a vertical column (text layer)
  lh     CSS line-height (default 1.12)
  dots   [x0,x1,y,step,r]   TOC leader dots redrawn after the English title (toc_build.py)
"""
import io, json, shutil, sys, argparse
from pathlib import Path
import cv2
import numpy as np
import pymupdf

import original
from common import (A4, CLEAN, OUT, ROOT, Layout, ProjectError, font_archive, geom, load_project, load_spec,
                    to_pt)

CJK = pymupdf.Font("cjk")

CSS_BASE = """
@font-face {font-family: NS; src: url(NotoSans-Regular.ttf);}
@font-face {font-family: NS; src: url(NotoSans-Bold.ttf); font-weight: bold;}
@font-face {font-family: NS; src: url(NotoSans-Italic.ttf); font-style: italic;}
@font-face {font-family: NS; src: url(NotoSans-BoldItalic.ttf); font-weight: bold; font-style: italic;}
* {font-family: NS; margin: 0; padding: 0;}
"""
ARCH = font_archive()
MIN_PT = 5.0  # auto-shrink below this (or below a block's "min_pt") counts as NO FIT


def hexrgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def ring_color(img, r, pad=3):
    h, w = img.shape[:2]
    x0, y0, x1, y1 = [int(round(v)) for v in r]
    X0, Y0, X1, Y1 = max(0, x0 - pad - 3), max(0, y0 - pad - 3), min(w, x1 + pad + 3), min(h, y1 + pad + 3)
    region = img[Y0:Y1, X0:X1].reshape(-1, 3)
    mask = np.ones((Y1 - Y0, X1 - X0), bool)
    mask[max(0, y0 - pad - Y0):max(0, y1 + pad - Y0), max(0, x0 - pad - X0):max(0, x1 + pad - X0)] = False
    px = img[Y0:Y1, X0:X1][mask]
    if len(px) == 0:
        px = region
    # dominant light-ish tone: median of the brighter 70% of ring pixels (skip lines/strokes)
    lum = px.mean(1)
    keep = px[lum >= np.percentile(lum, 30)]
    return np.median(keep, 0)


def erase(img, blk):
    rects = blk.get("erase", [blk["bbox"]])
    if rects is False:
        return None
    mode = blk.get("bg", "auto")
    pad = blk.get("pad", 3)
    colors = []
    h, w = img.shape[:2]
    for r in rects:
        x0, y0, x1, y1 = [int(round(v)) for v in r]
        x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad)
        if mode == "inpaint":
            c = ring_color(img, r, pad)
            sub = img[y0:y1, x0:x1].astype(np.int16)
            m = (np.abs(sub - c).max(2) > 45).astype(np.uint8) * 255
            m = cv2.dilate(m, np.ones((5, 5), np.uint8))
            img[y0:y1, x0:x1] = cv2.inpaint(img[y0:y1, x0:x1], m, 5, cv2.INPAINT_TELEA)
            colors.append(c)
        else:
            c = ring_color(img, r, pad) if mode == "auto" else np.array(hexrgb(mode)[::-1], float)
            img[y0:y1, x0:x1] = c.astype(np.uint8)
            colors.append(c)
    return np.mean(colors, 0)  # BGR


def en_html(blk, color, size):
    style = [f"font-size:{size:.2f}pt", f"color:{color}", f"line-height:{blk.get('lh', 1.12)}",
             f"text-align:{blk.get('align', 'left')}"]
    if blk.get("bold"):
        style.append("font-weight:bold")
    if blk.get("italic"):
        style.append("font-style:italic")
    return f'<div style="{";".join(style)}">{blk["en"]}</div>'


def place_en(page, blk, g, bgcolor, report, n, body_pt, min_pt=MIN_PT):
    s = g[0]
    rect = to_pt(blk.get("place", blk["bbox"]), g)
    size = blk.get("size") or body_pt
    col = blk.get("color", "auto")
    if col == "auto":
        lum = 255 if bgcolor is None else (0.114 * bgcolor[0] + 0.587 * bgcolor[1] + 0.299 * bgcolor[2])
        col = "#ffffff" if lum < 120 else "#1a1a1a"
    html = en_html(blk, col, size)
    rot = blk.get("rotate", 0)
    nl = max(1, len(blk.get("ja", [""])))
    valign = blk.get("valign", "middle" if nl == 1 else "top")
    # measure on scratch page
    tmp = pymupdf.open()
    tp = tmp.new_page(width=page.rect.width, height=page.rect.height)
    spare, scale = tp.insert_htmlbox(rect, html, css=CSS_BASE, archive=ARCH, scale_low=0, rotate=rot)
    tmp.close()
    floor = blk.get("min_pt", min_pt)
    if spare < 0 or size * scale < floor:
        report.append((n, blk["id"], f"NO FIT (needs {size*scale:.1f}pt, floor {floor}pt)"))
        return
    if scale < 0.999:
        report.append((n, blk["id"], f"scaled {scale:.2f} -> {size*scale:.1f}pt"))
    r = pymupdf.Rect(rect)
    if valign != "top" and spare > 0 and rot == 0:
        sh = spare * (0.5 if valign == "middle" else 1.0)
        r.y0 += sh
    elif valign != "top" and spare > 0 and rot in (90, 270):
        sh = spare * (0.5 if valign == "middle" else 1.0)
        if rot == 270:
            r.x1 -= sh
        else:
            r.x0 += sh
    page.insert_htmlbox(r, html, css=CSS_BASE, archive=ARCH, scale_low=0, rotate=rot)


def ja_text_layer(page, blk, g):
    lines = [l for l in blk.get("ja", []) if l.strip()]
    if not lines:
        return
    s = g[0]
    R = to_pt(blk["bbox"], g)
    n = len(lines)
    if blk.get("vertical"):
        # one column per entry, right-to-left; text drawn rotated to run top-to-bottom
        cw = R.width / n
        for i, t in enumerate(lines):
            fs = cw * 0.9
            nat = CJK.text_length(t, fs)
            sy = min(R.height / nat, 3.0) if nat > 0 else 1
            x = R.x1 - (i + 1) * cw + cw * 0.15
            p = pymupdf.Point(x, R.y0)
            page.insert_text(p, t, fontsize=fs, fontname="jcjk", render_mode=3, rotate=-90,
                             morph=(p, pymupdf.Matrix(1, sy)))
        return
    lh = R.height / n
    fs = lh if n == 1 else lh / 1.3
    for i, t in enumerate(lines):
        nat = CJK.text_length(t, fs)
        sx = 1.0
        if nat > 0 and (nat > R.width or nat > 0.8 * R.width or n == 1):
            sx = R.width / nat
        y_base = R.y0 + lh * i + (lh + fs * 0.8) / 2
        p = pymupdf.Point(R.x0, y_base)
        page.insert_text(p, t, fontsize=fs, fontname="jcjk", render_mode=3, morph=(p, pymupdf.Matrix(sx, 1)))


def jpeg_bytes(img, q=88):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q, cv2.IMWRITE_JPEG_OPTIMIZE, 1])
    return buf.tobytes()


def ja_page(page, img, spec):
    """Fill an empty page with the cleaned scan and the invisible text layer."""
    h, w = img.shape[:2]
    g = geom(w, h, (page.rect.width, page.rect.height))
    page.insert_image(to_pt([0, 0, w, h], g), stream=jpeg_bytes(img))
    page.insert_font(fontname="jcjk", fontbuffer=CJK.buffer)
    for blk in spec["blocks"]:
        ja_text_layer(page, blk, g)


def build_from_source(proj, plan, out_path):
    """Japanese PDF that keeps original pages: nothing but the pages in plan.rebuild differs from the input."""
    src = original.source_path(proj)
    if not plan.rebuild:
        shutil.copyfile(src, out_path)
        return
    with pymupdf.open(str(src)) as doc:
        for n in plan.rebuild:
            page = doc[n - 1]
            new = pymupdf.open()
            ja_page(new.new_page(width=page.rect.width, height=page.rect.height),
                    cv2.imread(str(CLEAN / f"s{n:02d}.png"), cv2.IMREAD_COLOR), load_spec(n))
            new.subset_fonts()
            # only the content is replaced: links and bookmarks point to the page object, which stays
            doc.xref_set_key(page.xref, "Contents", "null")
            doc.xref_set_key(page.xref, "Resources", "<<>>")
            page = doc.reload_page(page)
            page.show_pdf_page(page.rect * page.derotation_matrix, new, 0, rotate=page.rotation)
        doc.save(str(out_path), garbage=3, deflate=True)


def build(lang, pages, report, preview_dir=None):
    doc = pymupdf.open()
    for n in pages:
        img = cv2.imread(str(CLEAN / f"s{n:02d}.png"), cv2.IMREAD_COLOR)
        h, w = img.shape[:2]
        g = geom(w, h)
        spec = load_spec(n)
        page = doc.new_page(width=A4[0], height=A4[1])
        imgrect = to_pt([0, 0, w, h], g)
        if lang == "ja":
            ja_page(page, img, spec)
        else:
            bgs = {}
            for blk in spec["blocks"]:
                if "en" in blk:
                    bgs[blk["id"]] = erase(img, blk)
            page.insert_image(imgrect, stream=jpeg_bytes(img))
            for blk in spec["blocks"]:
                if "en" in blk and blk["en"] != "":
                    place_en(page, blk, g, bgs.get(blk["id"]), report, n, spec.get("body_pt", 9.5),
                             spec.get("min_pt", MIN_PT))
                if "dots" in blk:  # TOC leader dots [x0, x1, y, step, r] in px, redrawn after the English title
                    x0, x1, y, step, r = blk["dots"]
                    s, ox, oy = g
                    x = x0
                    while x <= x1:
                        page.draw_circle((ox + x * s, oy + y * s), r * s, color=None, fill=(0.13, 0.13, 0.13))
                        x += step
        if preview_dir:
            pix = page.get_pixmap(dpi=150)
            pix.save(str(preview_dir / f"{lang}_s{n:02d}.png"))
    return doc


def main():
    """Exit codes: 0 = both PDFs built, verified and published; 1 = QA failed (nothing published);
    2 = NO FIT / build error (nothing published). Preview mode (--pages) exits 2 on NO FIT."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages")
    ap.add_argument("--lang", default="en")
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    pv = OUT / "prev"; pv.mkdir(exist_ok=True)
    report = []
    if a.pages:
        pages = [int(x) for x in a.pages.split(",")]
        build(a.lang, pages, report, pv)
        for r in report:
            print("FIT", *r)
        print("previews:", ", ".join(str(pv / f"{a.lang}_s{n:02d}.png") for n in pages))
        sys.exit(2 if any("NO FIT" in r[2] for r in report) else 0)

    # ---- full build: both languages or nothing --------------------------------------------
    import finalize
    import verify
    try:
        proj = load_project()
        lay = Layout(proj)
        for n in proj["order"]:
            load_spec(n)
        plan = original.plan(proj)
    except ProjectError as e:
        print("BUILD ERROR:", e)
        sys.exit(2)
    publish = ROOT / proj.get("publish_dir", "out/final")
    names = {"ja": proj["out_ja"], "en": proj["out_en"], "copy": proj["out_original"]}
    # an earlier published pair must not survive a failed rebuild looking current
    for nm in names.values():
        (publish / nm).unlink(missing_ok=True)
    staging = OUT / "staging"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    docs, nofit = {}, []
    for lang in ("ja", "en") if plan.full else ("en",):
        rep = []
        docs[lang] = build(lang, proj["order"], rep)
        for r in rep:
            print(lang, "FIT", *r)
        nofit += [r for r in rep if "NO FIT" in r[2]]
    if nofit:
        print(f"BUILD FAILED: {len(nofit)} block(s) do not fit; nothing published.")
        sys.exit(2)
    for lang, doc in docs.items():
        finalize.finish(doc, lang, staging / names[lang], proj)
    if not plan.full:
        build_from_source(proj, plan, staging / names["ja"])
    if plan.copy:
        shutil.copyfile(original.source_path(proj), staging / names["copy"])
    else:
        del names["copy"]
    problems = verify.run(staging, OUT / "qa-report.json")
    if problems:
        failed = OUT / "failed-unverified"
        shutil.rmtree(failed, ignore_errors=True)
        staging.rename(failed)
        print(f"QA FAILED ({len(problems)} problem(s)); pair kept only in {failed} and NOT published:")
        for p in problems:
            print("  -", p)
        sys.exit(1)
    publish.mkdir(parents=True, exist_ok=True)
    for nm in names.values():
        shutil.copy2(staging / nm, publish / nm)
    shutil.copy2(OUT / "qa-report.json", OUT / "qa-report.published.json")
    print("PUBLISHED (QA passed):", *(str(publish / nm) for nm in names.values()), sep="\n  ")


if __name__ == "__main__":
    main()
