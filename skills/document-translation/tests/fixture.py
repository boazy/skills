"""Synthetic Japanese 'scan' projects for the pipeline tests (no network, no real documents).

make_project(root, mode) builds a complete project under root:
  mode "source":    cover page + separate printed TOC page (dotted leaders, page numbers) + 2 body pages
                    + 1 blank page;  order = [cover, toc, body1, body2, blank]
  mode "source2":   the printed TOC runs over two pages; its last row has no number and names its target
                    order = [cover, toc1, toc2, body1, body2, blank]
  mode "generated": no printed TOC and 6 pages, so navigation is generated from headings
                    order = [cover, body1, body2, blank, body3, body4]
  mode "none":      no printed TOC and only 4 pages, so no navigation at all
                    order = [cover, body1, body2, blank]
Body page 2 is rotated 0.8 degrees before 'scanning' to exercise deskew.

make_project(root, mode, source) chooses the kind of input PDF:
  "scan":        page images only
  "ocr":         page images with a correct invisible text layer
  "bad_ocr":     the same, but the text layer of page 1 is garbage
  "digital":     born-digital pages with real text
  "bad_digital": the same, but a broken font mapping makes the text extract as garbage
  "mixed":       pages 1 and 2 born-digital, the others scans without text; the cover is stored rotated
All but "scan" also have a bookmark and two links, one of them to the cover.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pymupdf
from PIL import Image

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
DPI = 150
K = DPI / 72.0
CJK = pymupdf.Font("cjk")
ROT_DEG = 0.8


def _px(r, pad=5):
    return [int(r[0] * K) - pad, int(r[1] * K) - pad, int(r[2] * K) + pad, int(r[3] * K) + pad]


class Page:
    def __init__(self):
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=595.28, height=841.89)
        self.page.insert_font(fontname="cj", fontbuffer=CJK.buffer)
        self.items = []

    def text(self, x, y, t, fs, **meta):
        self.page.insert_text((x, y), t, fontsize=fs, fontname="cj")
        x1 = x + CJK.text_length(t, fs)
        r = (x, y - fs * 0.88, x1, y + fs * 0.12)
        self.items.append({"t": t, "fs": fs, "rect": r, **meta})
        return r

    def latin(self, x, y, t, fs):
        self.page.insert_text((x, y), t, fontsize=fs, fontname="helv")

    def dots(self, x0, x1, y, step=6.0, r=1.2):
        x = x0
        while x <= x1:
            self.page.draw_circle((x, y), r, color=None, fill=(0, 0, 0))
            x += step

    def save_png(self, path, rotate=0.0):
        pix = self.page.get_pixmap(dpi=DPI)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if rotate:
            im = im.rotate(rotate, resample=Image.BICUBIC, fillcolor=(255, 255, 255))
        im.save(path)


def block(bid, item, en, place_right=560, place_extra=10, **kw):
    r = item
    b = {"id": bid, "bbox": _px(r), "ja": [kw.pop("ja")], "en": en,
         "place": [int(r[0] * K) - 5, int(r[1] * K) - 8, int(place_right * K), int(r[3] * K) + place_extra]}
    b.update(kw)
    return b


def run(stage, cwd, *args):
    r = subprocess.run([sys.executable, str(SCRIPTS / stage), *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{stage} failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


def fake_reader(root):
    """Stand in for the blind reader: answer every packet of a fresh project with the specs' own text."""
    run("review.py", root, "prepare")
    toc = json.loads((root / "specs/project.json").read_text())["toc"]
    for packet in root.glob("review/s*/packet-1"):
        n = int(packet.parent.name[1:])
        spec = json.loads((root / f"specs/s{n:02d}.json").read_text())
        labels = json.loads((packet / "request.json").read_text())["crops"]
        texts = [b["ja"] for b in spec["blocks"] if b.get("ja")]
        (packet / "read.json").write_text(json.dumps({
            "reader": "fixture", "crops": dict(zip(labels, texts, strict=True)),
            "page": {"contents_page": n in toc.get("pages", []), "printed_page": spec["printed_page"],
                     "outside_boxes": []}}, ensure_ascii=False))


def write_source(path, pages, root, source):
    """The input PDF. pages: {source page number: Page}."""
    pdf = pymupdf.open()
    for n, p in sorted(pages.items()):
        png = str(root / f"src/p-{n - 1:03d}.png")
        if source in ("digital", "bad_digital") or (source == "mixed" and n < 3):
            pdf.insert_pdf(p.doc)
        elif source == "mixed" and n == 4:
            pg = pdf.new_page(width=842, height=595)
            pg.insert_image(pg.rect, filename=png, rotate=90, keep_proportion=False)
            pg.set_rotation(90)
        else:
            pg = pdf.new_page()
            pg.insert_image(pg.rect, filename=png)
            if source in ("ocr", "bad_ocr") and p.items:
                pg.insert_font(fontname="cj", fontbuffer=CJK.buffer)
                for it in p.items:
                    text = "".join(chr(ord(c) + 7) for c in it["t"]) if source == "bad_ocr" and n == 1 else it["t"]
                    pg.insert_text((it["rect"][0], it["rect"][3]), text, fontsize=it["fs"], fontname="cj", render_mode=3)
    if source == "bad_digital":
        pdf = pymupdf.open("pdf", pdf.tobytes())
        broken = 0
        for xref in range(1, pdf.xref_length()):
            kind, ref = pdf.xref_get_key(xref, "ToUnicode")
            if kind == "xref":
                cmap = int(ref.split()[0])
                data = re.sub(rb"<([0-9a-fA-F]{4})>(?=\s*(?:\n|$))", lambda m: b"<%04x>" % ((int(m[1], 16) + 7) % 0xD800),
                              pdf.xref_stream(cmap))
                pdf.update_stream(cmap, data)
                broken += 1
        assert broken, "no font mapping to break"
    if source != "scan":
        pdf[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(60, 700, 200, 720), "page": 3,
                            "to": pymupdf.Point(0, 0)})
        pdf[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(60, 730, 200, 750),
                            "uri": "https://example.com/"})
        pdf.set_toc([[1, "表紙", 4]])
    pdf.save(str(path))


def make_project(root, mode, source="scan"):
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    (root / "src").mkdir(parents=True)
    (root / "specs").mkdir()
    gen = mode == "generated"
    specs, pages = {}, {}

    def save(n, page, rotate=0.0):
        page.save_png(root / f"src/p-{n - 1:03d}.png", rotate)
        pages[n] = page

    # source page numbering: 1 = body A, 2 = body B, 3 = blank, 4 = cover, 5 = TOC (source mode only)
    a = Page()
    h1 = a.text(60, 90, "はじめに", 20)
    p1 = a.text(60, 135, "この製品は家庭用の試験品です。", 12)
    h2 = a.text(60, 185, "警告", 14)
    p2 = a.text(60, 215, "使用前に説明書をよく読んでください。", 12)
    a.latin(290, 800, "1", 12)
    save(1, a)
    specs[1] = {"page": 1, "printed_page": "1", "body_pt": 11, "blocks": [
        block("h1", h1, "Introduction", ja="はじめに", bold=True, size=16, **({"heading": 1} if gen else {})),
        block("p1", p1, "This product is a test item for household use.", ja="この製品は家庭用の試験品です。"),
        block("h2", h2, "WARNING", ja="警告", bold=True, color="#c62828", size=12, **({"heading": 2} if gen else {})),
        block("p2", p2, "Read the manual carefully before use.",
              ja="使用前に説明書をよく読んでください。")]}

    b = Page()
    h3 = b.text(60, 90, "お手入れ", 20)
    p3 = b.text(60, 135, "水洗いはしないでください。", 12)
    b.latin(290, 800, "2", 12)
    save(2, b, rotate=ROT_DEG)
    specs[2] = {"page": 2, "printed_page": "2", "body_pt": 11, "blocks": [
        block("h3", h3, "Care", ja="お手入れ", bold=True, size=16, **({"heading": 1} if gen else {})),
        block("p3", p3, "Do not wash with water.", ja="水洗いはしないでください。")]}

    save(3, Page())
    specs[3] = {"page": 3, "printed_page": "", "label": "Blank", "blank": True,
                "note": "intentionally blank page, verified visually", "blocks": []}

    c = Page()
    t1 = c.text(60, 200, "テスト製品", 30)
    t2 = c.text(60, 250, "取扱説明書", 20)
    save(4, c)
    specs[4] = {"page": 4, "printed_page": "", "label": "Cover", "blocks": [
        block("t1", t1, "Test Product", ja="テスト製品", bold=True, size=24, place_extra=20),
        block("t2", t2, "Instruction Manual", ja="取扱説明書", size=16)]}

    if gen:
        for n, ja, en in ((5, "保管", "Storage"), (6, "廃棄", "Disposal")):
            d = Page()
            h = d.text(60, 90, ja, 20)
            d.latin(290, 800, str(n - 2), 12)
            save(n, d)
            specs[n] = {"page": n, "printed_page": str(n - 2), "body_pt": 11, "blocks": [
                block("h", h, en, ja=ja, bold=True, size=16, heading=1)]}

    toc_pages = {"source": [5], "source2": [5, 6]}.get(mode, [])
    if toc_pages:
        rows = [(1, "はじめに", "Introduction", 1), (2, "警告", "WARNING", None), (1, "お手入れ", "Care", 2)]
        cfg_pages = []
        for n, page_rows in zip(toc_pages, [rows] if mode == "source" else [rows[:2], [(*rows[2][:3], None, 2)]]):
            t = Page()
            mk = t.text(60, 90, "もくじ", 20)
            cfg_rows = []
            y = 160
            for lvl, ja, en, pg, *target in page_rows:
                x = 60 if lvl == 1 else 80
                r = t.text(x, y, ja, 14)
                if pg is not None:
                    t.dots(r[2] + 12, 470, y - 4)
                    t.latin(500, y, str(pg), 14)
                cfg_rows.append([lvl, ja, en, pg, int((y - 5) * K), *target])
                y += 40
            save(n, t)
            (root / f"specs/s{n:02d}_static.json").write_text(json.dumps({"body_pt": 11, "blocks": [
                block("mk", mk, "Contents", ja="もくじ", bold=True, size=16)]}, ensure_ascii=False))
            cfg_pages.append({"toc_page": n, "col_x0": int(50 * K), "col_x1": int(540 * K), "num_x0": int(490 * K),
                              "toc_pt": 11, "printed_page": "", "label": "Contents", "rows": cfg_rows})
        (root / "specs/toc_config.json").write_text(json.dumps({"pages": cfg_pages, "sections": []},
                                                               ensure_ascii=False))

    write_source(root / "source-scan.pdf", pages, root, source)
    run("extract.py", root, "source-scan.pdf")
    sha = json.loads((root / "src/pages.json").read_text())["sha256"]
    for n, s in specs.items():
        # pages that extract.py had to render have more pixels than DPI gives
        z = pymupdf.Pixmap(str(root / f"src/p-{n - 1:03d}.png")).width / (595.28 * K)
        if z > 1.1:
            for blk in s["blocks"]:
                blk.update({k: [round(v * z) for v in blk[k]] for k in ("bbox", "place")})
        (root / f"specs/s{n:02d}.json").write_text(json.dumps(s, ensure_ascii=False, indent=1))
    proj = {"order": [4, *toc_pages, 1, 2, 3, *([5, 6] if gen else [])], "cover_page": 4, "back_cover": None,
            "toc": {"mode": "source", "pages": toc_pages} if toc_pages else {"mode": mode},
            "out_ja": "Fixture - Japanese.pdf", "out_en": "Fixture - English.pdf",
            "title_ja": "テスト製品 取扱説明書", "title_en": "Test Product - Instruction Manual",
            "source": {"file": "source-scan.pdf", "sha256": sha, "revision": "TEST-REV-1"},
            "search_terms_ja": ["警告", "お手入れ"], "search_terms_en": ["WARNING", "Care"]}
    (root / "specs/project.json").write_text(json.dumps(proj, ensure_ascii=False, indent=1))

    run("preprocess.py", root)
    if toc_pages:
        run("toc_build.py", root)
    if source != "scan":
        run("ocr.py", root)
    fake_reader(root)
    return root
