"""Generate the printed contents pages' specs (specs/sNN.json) and specs/toc.json (link rows / bookmarks).

Input: specs/toc_config.json, filled in by hand after looking at the contents pages:
{
  "pages": [{                             # one entry per printed contents page, in reading order
    "toc_page": 12,                       # source page number (example)
    "col_x0": 900, "col_x1": 1780,        # px column band containing titles + leaders + numbers
    "num_x0": 1640,                       # px: components starting right of this are page numbers
    "toc_pt": 8.6,                        # English TOC font size (pt)
    "printed_page": "",                   # printed number on this page ("" if none)
    "label": "Contents",                  # PDF page label for this page (optional)
    "rows": [[level, "ja title", "English title", printed_page_or_null, approx_row_centre_y], ...]
  }],
  "sections": [["ja section", "English section", first_row_index, end_row_index_exclusive], ...]
}
Section indices count the rows of all pages together. A row may have a sixth item, the source page number
it links to: use it when the printed number is missing or does not identify one page.
Optional specs/sNN_static.json holds the non-TOC blocks of the same page (title, cover text ...).

TOC row geometry is measured from the clean image: within each row band, tall connected components left of
the page-number column form the title; small round blobs are leader dots; the page number is the
rightmost tall cluster. English titles get the Japanese title + all dots erased, then vector dots are
redrawn from the end of the English title (render.py `dots` key).
"""
import argparse
import json
import cv2
import numpy as np
import pymupdf

from common import ROOT

argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
CONFIG = json.loads((ROOT / "specs/toc_config.json").read_text())
FONT = pymupdf.Font("notos")


def measure(ink, X0, X1, NUMX, yc):
    y0, y1 = yc - 30, yc + 30
    band = ink[y0:y1, X0:X1]
    n, lab, st, _ = cv2.connectedComponentsWithStats(band, 8)
    tall = [(st[i, 0] + X0, st[i, 1] + y0, st[i, 0] + st[i, 2] + X0, st[i, 1] + st[i, 3] + y0)
            for i in range(1, n) if st[i, 3] >= 14 and st[i, 4] > 25]
    dots = [st[i] for i in range(1, n) if st[i, 3] < 12 and st[i, 2] < 12 and st[i, 4] > 8]
    num = [b for b in tall if b[0] > NUMX]
    title = [b for b in tall if b[0] <= NUMX]
    tb = [min(b[0] for b in title), min(b[1] for b in title), max(b[2] for b in title), max(b[3] for b in title)]
    # grow the title box with nearby small fragments (kanji strokes split into separate components);
    # leader dots sit further apart than glyph fragments, so a small gap threshold keeps them out
    gap = max(4.0, 0.25 * float(np.median([b[3] - b[1] for b in title])))
    frags = [(st[i, 0] + X0, st[i, 1] + y0, st[i, 0] + st[i, 2] + X0, st[i, 1] + st[i, 3] + y0)
             for i in range(1, n) if st[i, 4] > 3 and st[i, 0] + X0 <= NUMX]
    grown = True
    while grown:
        grown = False
        for f in frags:
            if (f[0] <= tb[2] + gap and f[2] >= tb[0] - gap and f[1] <= tb[3] + gap and f[3] >= tb[1] - gap
                    and not (tb[0] <= f[0] and f[2] <= tb[2] and tb[1] <= f[1] and f[3] <= tb[3])):
                tb = [min(tb[0], f[0]), min(tb[1], f[1]), max(tb[2], f[2]), max(tb[3], f[3])]
                grown = True
    nb = [min(b[0] for b in num), min(b[1] for b in num), max(b[2] for b in num), max(b[3] for b in num)] if num else None
    dinfo = None
    if dots and num:
        dots = [d for d in dots if d[0] + X0 > tb[2]]  # only blobs right of the title are leaders
    else:
        dots = []
    if dots:
        cx = sorted(d[0] + d[2] / 2 + X0 for d in dots)
        cy = float(np.median([d[1] + d[3] / 2 + y0 for d in dots]))
        step = float(np.median(np.diff(cx))) if len(cx) > 2 else 13.0
        r = float(np.median([(d[2] + d[3]) / 4 for d in dots]))
        dinfo = (cx[0] - r, cx[-1] + r, cy, step, r)
    return tb, nb, dinfo


def build_page(cfg, toc):
    """Write the spec of one contents page and append its rows to toc."""
    tp, x1, pt = cfg["toc_page"], cfg["col_x1"], cfg.get("toc_pt", 8.6)
    img = cv2.imread(str(ROOT / f"clean/s{tp:02d}.png"))
    h, w = img.shape[:2]
    s = min(595.28 / w, 841.89 / h)
    ink = (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) < 140).astype(np.uint8)
    blocks = []
    for lvl, ja, en, pg, yc, *target in cfg["rows"]:
        i = len(toc) + 1
        tb, nb, dinfo = measure(ink, cfg["col_x0"], x1, cfg["num_x0"], yc)
        tb = [int(v) for v in tb]
        nb = [int(v) for v in nb] if nb else None
        en_w = FONT.text_length(en, pt) / s  # px
        x_start = tb[0]
        row = [x_start - 6, tb[1] - 8, (nb[0] - 6) if nb else x1, tb[3] + 8]
        blk = {"id": f"toc{i}", "bbox": tb, "ja": [ja], "en": en, "size": pt, "pad": 4,
               "place": [x_start, tb[1] - 10, int(max(tb[2], x_start + en_w) + 60), tb[3] + 10], "valign": "middle"}
        if dinfo:
            # erase the Japanese title and all leader dots; redraw dots from the end of the English title
            _, dx1, dy, step, r = dinfo
            blk["erase"] = [[tb[0], tb[1], int(dx1 + 2), tb[3]]]
            start = x_start + en_w + 1.6 * step
            start = dx1 - step * int((dx1 - start) / step)  # keep the original dot phase, aligned to the right end
            blk["dots"] = [round(start, 1), round(dx1 - r, 1), round(dy, 1), round(step, 2), round(r, 2)]
        blocks.append(blk)
        if nb:
            blocks.append({"id": f"tocn{i}", "bbox": nb, "ja": [str(pg)],
                           "keep": "TOC page number: digits kept from the scan"})  # text layer only
        toc.append({"level": lvl, "ja": ja, "en": en, "printed_page": pg, "row_px": row, "toc_page": tp,
                    "target": target[0] if target else None})
        print(i, ja, tb, nb, round(en_w), dinfo and [round(v, 1) for v in dinfo])

    sp = ROOT / f"specs/s{tp:02d}_static.json"
    static = json.loads(sp.read_text()) if sp.exists() else {"blocks": []}
    spec = {"page": tp, "printed_page": cfg.get("printed_page", ""), "body_pt": static.get("body_pt", 9.5),
            **({"label": cfg["label"]} if cfg.get("label") else {}),
            "blocks": static["blocks"] + blocks}
    (ROOT / f"specs/s{tp:02d}.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1))


rows = []
for page in CONFIG["pages"]:
    build_page(page, rows)
sections = [{"ja": a, "en": b, "first": c, "end": d} for a, b, c, d in CONFIG.get("sections", [])]
(ROOT / "specs/toc.json").write_text(json.dumps({"rows": rows, "sections": sections}, ensure_ascii=False, indent=1))
