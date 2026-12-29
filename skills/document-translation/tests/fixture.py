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
"""
import hashlib
import json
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


def make_project(root, mode):
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    (root / "src").mkdir(parents=True)
    (root / "specs").mkdir()
    gen = mode == "generated"
    specs = {}

    # source page numbering: 1 = body A, 2 = body B, 3 = blank, 4 = cover, 5 = TOC (source mode only)
    a = Page()
    h1 = a.text(60, 90, "はじめに", 20)
    p1 = a.text(60, 135, "この製品は家庭用の試験品です。", 12)
    h2 = a.text(60, 185, "警告", 14)
    p2 = a.text(60, 215, "使用前に説明書をよく読んでください。", 12)
    a.latin(290, 800, "1", 12)
    a.save_png(root / "src/p-000.png")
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
    b.save_png(root / "src/p-001.png", rotate=ROT_DEG)
    specs[2] = {"page": 2, "printed_page": "2", "body_pt": 11, "blocks": [
        block("h3", h3, "Care", ja="お手入れ", bold=True, size=16, **({"heading": 1} if gen else {})),
        block("p3", p3, "Do not wash with water.", ja="水洗いはしないでください。")]}

    Page().save_png(root / "src/p-002.png")
    specs[3] = {"page": 3, "printed_page": "", "label": "Blank", "blank": True,
                "note": "intentionally blank page, verified visually", "blocks": []}

    c = Page()
    t1 = c.text(60, 200, "テスト製品", 30)
    t2 = c.text(60, 250, "取扱説明書", 20)
    c.save_png(root / "src/p-003.png")
    specs[4] = {"page": 4, "printed_page": "", "label": "Cover", "blocks": [
        block("t1", t1, "Test Product", ja="テスト製品", bold=True, size=24, place_extra=20),
        block("t2", t2, "Instruction Manual", ja="取扱説明書", size=16)]}

    if gen:
        for n, ja, en in ((5, "保管", "Storage"), (6, "廃棄", "Disposal")):
            d = Page()
            h = d.text(60, 90, ja, 20)
            d.latin(290, 800, str(n - 2), 12)
            d.save_png(root / f"src/p-{n - 1:03d}.png")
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
            t.save_png(root / f"src/p-{n - 1:03d}.png")
            (root / f"specs/s{n:02d}_static.json").write_text(json.dumps({"body_pt": 11, "blocks": [
                block("mk", mk, "Contents", ja="もくじ", bold=True, size=16)]}, ensure_ascii=False))
            cfg_pages.append({"toc_page": n, "col_x0": int(50 * K), "col_x1": int(540 * K), "num_x0": int(490 * K),
                              "toc_pt": 11, "printed_page": "", "label": "Contents", "rows": cfg_rows})
        (root / "specs/toc_config.json").write_text(json.dumps({"pages": cfg_pages, "sections": []},
                                                               ensure_ascii=False))

    for n, s in specs.items():
        (root / f"specs/s{n:02d}.json").write_text(json.dumps(s, ensure_ascii=False, indent=1))

    # the 'source scan' file whose hash/revision both PDFs must carry
    src_pdf = pymupdf.open()
    for p in sorted((root / "src").glob("p-*.png")):
        pg = src_pdf.new_page()
        pg.insert_image(pg.rect, filename=str(p))
    src_pdf.save(str(root / "source-scan.pdf"))
    sha = hashlib.sha256((root / "source-scan.pdf").read_bytes()).hexdigest()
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
    fake_reader(root)
    return root
