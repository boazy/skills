"""Shared project model: paths, project.json, page specs, output layout, expected links and outline.

render.py, finalize.py and verify.py all derive page indices, labels, TOC links and bookmarks from here,
so the verifier checks the built PDFs against the same expectation the builder used.

Project layout (relative to the project root = working directory, set by doctrans.py):
  clean/sNN.png cleaned page images (preprocess.py), NN = source page number
  specs/        project.json, sNN.json, toc.json (source-TOC mode, from toc_build.py)
  review/       packets for the blind second read, its answers and resolutions (review.py)
  out/          staging/, failed-unverified/, qa-report.json, prev/; published pair in publish_dir
"""
import csv
import hashlib
import html
import io
import json
import math
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

ROOT = Path.cwd()
CLEAN = ROOT / "clean"
SPECS = ROOT / "specs"
OUT = ROOT / "out"
A4 = (595.28, 841.89)
CJK_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uff66-\uff9f]")  # kana + kanji (not CJK punctuation)
NAV_PER_PAGE = 30
NAV_MIN_PAGES = 6  # a contents page is only ever added to documents longer than 5 pages

DEFAULT_LABELS = {
    "cover": {"ja": "表紙", "en": "Front Cover"},
    "contents": {"ja": "もくじ", "en": "Contents"},
    "nav": {"ja": "ナビゲーション（このPDF用に生成。原本にはありません）",
            "en": "Navigation (generated for this PDF; not part of the original document)"},
    "nav_note": {"ja": "見出しは、スキャン各ページで目視確認した見出しから作成しています。",
                 "en": "Entries are the visually verified headings of the scanned pages."},
    "back_cover": {"ja": "裏表紙", "en": "Back Cover"},
    "nav_page_label": "Nav",
}


class ProjectError(Exception):
    pass


class OCRError(Exception):
    pass


def tesseract_words(png, psm, *options):
    """Words tesseract finds, as TSV rows with numeric geometry. Any failure raises OCRError."""
    # the TSV setting is passed directly: the "tsv" config file is absent from our language data directory
    cmd = ["tesseract", str(png), "stdout", "-l", "jpn", "--psm", str(psm), *options, "-c", "tessedit_create_tsv=1"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                           env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise OCRError(str(e)) from e
    if r.returncode != 0 or not r.stdout.startswith("level\t"):
        raise OCRError(f"tesseract rc={r.returncode}: {r.stderr.strip()[-300:]}")
    ints = ("block_num", "par_num", "line_num", "left", "top", "width", "height")
    return [{"text": w["text"], "conf": float(w["conf"]), **{k: int(w[k]) for k in ints}}
            for w in csv.DictReader(io.StringIO(r.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
            if w["level"] == "5" and (w["text"] or "").strip()]


@lru_cache(maxsize=None)
def font_archive():
    """Fonts for the HTML boxes: Noto Sans for English, MuPDF's CJK font for generated Japanese pages."""
    import pymupdf
    arch = pymupdf.Archive()
    for code, name in (("notos", "NotoSans-Regular"), ("notosbo", "NotoSans-Bold"),
                       ("notosit", "NotoSans-Italic"), ("notosbi", "NotoSans-BoldItalic"), ("cjk", "cjk")):
        arch.add(pymupdf.Font(code).buffer, f"{name}.ttf")
    return arch


def check_toc(toc, order):
    """Printed contents are linked; contents are generated only for long documents without any."""
    mode = toc.get("mode")
    if mode == "source":
        pages = toc.get("pages")
        if not isinstance(pages, list) or not pages or not set(pages) <= set(order):
            raise ProjectError("project.json: toc.pages must list the source pages of the printed contents, all in order")
    elif mode == "generated":
        if len(order) < NAV_MIN_PAGES:
            raise ProjectError(f"project.json: toc.mode 'generated' needs {NAV_MIN_PAGES} pages or more, this document "
                               f"has {len(order)}; use 'none'")
    elif mode == "none":
        if len(order) >= NAV_MIN_PAGES and not str(toc.get("reason") or "").strip():
            raise ProjectError(f"project.json: toc.mode 'none' for a document of {len(order)} pages needs a toc.reason "
                               "(for example: it has no headings); otherwise use 'generated'")
    else:
        raise ProjectError("project.json: toc.mode must be 'source' (printed contents), 'generated' (none printed, "
                           f"{NAV_MIN_PAGES}+ pages) or 'none'")


def load_project():
    p = SPECS / "project.json"
    if not p.exists():
        raise ProjectError("specs/project.json missing")
    proj = json.loads(p.read_text())
    for k in ("order", "out_ja", "out_en", "title_ja", "title_en", "toc", "source"):
        if k not in proj:
            raise ProjectError(f"project.json: required key '{k}' missing")
    check_toc(proj["toc"], proj["order"])
    for k in ("file", "sha256", "revision"):
        if not proj["source"].get(k):
            raise ProjectError(f"project.json: source.{k} required (use e.g. revision 'not printed' explicitly)")
    proj.setdefault("out_original", f"{Path(proj['out_ja']).stem} (original file).pdf")
    names = [proj[k] for k in ("out_ja", "out_en", "out_original")]
    if len(set(names)) < len(names):
        raise ProjectError("project.json: out_ja, out_en and out_original must be different names")
    source = (ROOT / Path(proj["source"]["file"]).expanduser()).resolve()
    publish = ROOT / proj.get("publish_dir", "out/final")
    if any((publish / name).resolve() == source for name in names):
        raise ProjectError("project.json: an output file would overwrite the source file; change its name or publish_dir")
    if any(source.is_relative_to((OUT / d).resolve()) for d in ("staging", "failed-unverified")):
        raise ProjectError(f"the source file is in {source.parent}, which a build deletes; move it elsewhere")
    labels = json.loads(json.dumps(DEFAULT_LABELS))
    for k, v in proj.get("labels", {}).items():
        labels[k] = v
    proj["_labels"] = labels
    return proj


@lru_cache(maxsize=None)
def load_spec(n):
    p = SPECS / f"s{n:02d}.json"
    if not p.exists():
        raise ProjectError(f"spec for source page {n} missing ({p.name})")
    spec = json.loads(p.read_text())
    spec.setdefault("blocks", [])
    return spec


@lru_cache(maxsize=None)
def image_sha(n):
    return hashlib.sha256((CLEAN / f"s{n:02d}.png").read_bytes()).hexdigest()


@lru_cache(maxsize=None)
def img_size(n):
    from PIL import Image
    with Image.open(CLEAN / f"s{n:02d}.png") as im:
        return im.size  # (w, h)


def geom(w, h, size=A4):
    """Scale and offsets that centre a w x h px image on a page of `size` pt."""
    s = min(size[0] / w, size[1] / h)
    return s, (size[0] - w * s) / 2, (size[1] - h * s) / 2


def page_geom(n):
    return geom(*img_size(n))


def to_pt(r, g):
    import pymupdf
    s, ox, oy = g
    return pymupdf.Rect(ox + r[0] * s, oy + r[1] * s, ox + r[2] * s, oy + r[3] * s)


def plain(h):
    """English HTML -> plain text as it should appear in the PDF text layer."""
    t = re.sub(r"<br\s*/?>", " ", h, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def norm(s):
    return re.sub(r"\s+", "", s or "")


def norm_title(s):
    return "".join(ch for ch in (s or "") if ch not in " 　（）()〈〉／/・\n\t")


class Layout:
    """Output page model for one project (both languages share it)."""

    def __init__(self, proj):
        self.proj = proj
        self.order = proj["order"]
        self.mode = proj["toc"]["mode"]
        self.labels = proj["_labels"]
        self.cover = proj.get("cover_page")
        self.back = proj.get("back_cover")
        self.toc_pages, self.entries, self.n_nav, self.insert_at = [], [], 0, None
        if self.mode == "source":
            toc = json.loads((SPECS / "toc.json").read_text())
            self.rows, self.sections = toc["rows"], toc.get("sections", [])
            self.toc_pages = proj["toc"]["pages"]
            if {r["toc_page"] for r in self.rows} != set(self.toc_pages):
                raise ProjectError("toc.json rows do not match toc.pages; update toc_config.json and run toc_build")
            self.entries = [self._resolve_row(r, i) for i, r in enumerate(self.rows)]
        elif self.mode == "generated":
            self.entries = self._headings()
            if not self.entries:
                raise ProjectError("generated TOC mode: no blocks marked \"heading\" in any spec")
            self.n_nav = max(1, math.ceil(len(self.entries) / NAV_PER_PAGE))
            default_at = 1 if (self.cover is not None and self.order[0] == self.cover) else 0
            self.insert_at = proj["toc"].get("insert_at", default_at)

    # ---- page indices -------------------------------------------------------------------
    def out_index(self, src):
        i = self.order.index(src)
        return i + (self.n_nav if self.n_nav and i >= self.insert_at else 0)

    def nav_index(self, k):
        return self.insert_at + k

    @property
    def total_pages(self):
        return len(self.order) + self.n_nav

    def page_sources(self):
        """List over output pages: source page number or ('nav', k)."""
        out = [None] * self.total_pages
        for s in self.order:
            out[self.out_index(s)] = s
        for k in range(self.n_nav):
            out[self.nav_index(k)] = ("nav", k)
        return out

    def page_label(self, item):
        if isinstance(item, tuple):
            return self.labels["nav_page_label"] if self.n_nav == 1 else f"{self.labels['nav_page_label']}{item[1]+1}"
        spec = load_spec(item)
        if spec.get("label"):
            return str(spec["label"])
        pp = spec.get("printed_page")
        return str(pp) if pp not in (None, "") else f"src{item}"

    def labels_list(self):
        return [self.page_label(it) for it in self.page_sources()]

    # ---- TOC entries ----------------------------------------------------------------------
    def source_of_printed(self, printed):
        hits = [s for s in self.order if str(load_spec(s).get("printed_page")) == str(printed)]
        if len(hits) != 1:
            raise ProjectError(f"printed page {printed!r} matches {len(hits)} specs (need exactly 1)")
        return hits[0]

    def heading_y(self, src, ja):
        want = norm_title(ja)
        for b in load_spec(src)["blocks"]:
            text = norm_title("".join(b.get("ja", [])))
            if text and (text == want or (text.startswith(want) and len(text) <= len(want) + 2)):
                return b["bbox"][1]
        return None

    def _dest_y(self, src, ypx):
        if ypx is None:
            return 0.0
        s, ox, oy = page_geom(src)
        return max(0.0, oy + ypx * s - 8)

    def _resolve_row(self, r, i):
        printed, src = None, r["target"]
        if src is None:
            # sub-entries without a printed number inherit the previous numbered row
            j = i
            printed = r["printed_page"]
            while printed is None and j > 0:
                j -= 1
                printed = self.rows[j]["printed_page"]
            if printed is None:
                raise ProjectError(f"TOC row {r['ja']!r} has no page number, no numbered row above it and no target")
            src = self.source_of_printed(printed)
        elif src not in self.order:
            raise ProjectError(f"TOC row {r['ja']!r}: target page {src} is not in order")
        y = self.heading_y(src, r["ja"])
        return {"level": r["level"], "ja": r["ja"], "en": r["en"], "src": src, "printed": printed,
                "y": self._dest_y(src, y), "y_found": y is not None, "row_px": r["row_px"],
                "toc_page": r["toc_page"]}

    def _headings(self):
        ents = []
        for src in self.order:
            for b in sorted(load_spec(src)["blocks"], key=lambda b: (b["bbox"][1], b["bbox"][0])):
                if "heading" in b:
                    en = b.get("heading_en") or plain(b.get("en", ""))
                    if not en:
                        raise ProjectError(f"heading block {b['id']} on s{src:02d} has no English")
                    ents.append({"level": int(b["heading"]), "ja": "".join(b.get("ja", [])), "en": en,
                                 "src": src, "y": self._dest_y(src, b["bbox"][1]), "y_found": True})
        return ents

    # ---- generated navigation page geometry ------------------------------------------------
    @staticmethod
    def nav_line_rect(j):
        import pymupdf
        y = 128 + j * 21.5
        return pymupdf.Rect(48, y - 3, 548, y + 16)

    # ---- expectations -----------------------------------------------------------------------
    def expected_links(self):
        """[(page_index, rect, dest_index, dest_y, entry)] identical for both languages."""
        out = []
        if self.mode == "source":
            for e in self.entries:
                out.append((self.out_index(e["toc_page"]), to_pt(e["row_px"], page_geom(e["toc_page"])),
                            self.out_index(e["src"]), e["y"], e))
        else:
            for j, e in enumerate(self.entries):
                k, jj = divmod(j, NAV_PER_PAGE)
                out.append((self.nav_index(k), self.nav_line_rect(jj), self.out_index(e["src"]), e["y"], e))
        return out

    def expected_outline(self, lang):
        """[[level, title, page(1-based), dest_y]]; empty without contents, so short documents get no bookmarks."""
        if self.mode == "none":
            return []
        L = self.labels
        ol = []
        if self.cover is not None:
            title = L["cover"][lang]
            if self.cover in self.toc_pages:
                title = f"{title} / {L['contents'][lang]}"
            ol.append([1, title, self.out_index(self.cover) + 1, 0.0])
        if self.mode == "source":
            if self.cover not in self.toc_pages:
                ol.append([1, L["contents"][lang], self.out_index(self.toc_pages[0]) + 1, 0.0])
            if self.sections:
                for sec in self.sections:
                    first = self.entries[sec["first"]]
                    ol.append([1, sec[lang], self.out_index(first["src"]) + 1, first["y"]])
                    for e in self.entries[sec["first"]:sec["end"]]:
                        ol.append([1 + e["level"], e[lang], self.out_index(e["src"]) + 1, e["y"]])
            else:
                for e in self.entries:
                    ol.append([e["level"], e[lang], self.out_index(e["src"]) + 1, e["y"]])
        else:
            ol.append([1, L["nav"][lang], self.nav_index(0) + 1, 0.0])
            prev = 1
            for e in self.entries:
                lvl = min(e["level"], prev + 1)  # outline levels may only deepen by one
                ol.append([lvl, e[lang], self.out_index(e["src"]) + 1, e["y"]])
                prev = lvl
        if self.back is not None:
            ol.append([1, L["back_cover"][lang], self.out_index(self.back) + 1, 0.0])
        return ol
