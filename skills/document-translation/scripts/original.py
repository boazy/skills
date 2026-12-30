"""Decide, page by page, whether the Japanese PDF keeps the original page or gets a rebuilt one.

Imported by the other stages. The input PDF is never modified.

  page has no Japanese        follows the other pages
  scan without a text layer   rebuilt: cleaned scan + invisible text layer
  usable embedded text        kept
  bad embedded text           the user decides: project.json "original": {"rebuild": ..., "copy": ...}

"rebuild": "no_text" (keep pages with bad text), "bad_text" (rebuild them too) or "all" (rebuild every page).
"copy": true also delivers the untouched input next to a Japanese PDF that has rebuilt pages.

Embedded text is bad if it holds less than MIN_AGREEMENT of the character pairs of the page's verified
transcription. Where the English gets its text is a separate matter (ocr.py, review.py).
"""
import hashlib
import json
import unicodedata
from collections import Counter, namedtuple
from functools import lru_cache
from pathlib import Path

import pymupdf

from common import ROOT, ProjectError, load_spec

PAGES = ROOT / "src/pages.json"
MIN_AGREEMENT = 0.8
IMAGE_AREA = 0.5    # images over at least this part of a page make it a scan ...
MIN_MARKS = 20      # ... unless this many visible characters or shapes are drawn on top of them

Plan = namedtuple("Plan", "rebuild bad full copy")  # pages, {page: agreement}, every page rebuilt?, deliver the input?


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def page_kind(page):
    """'scan' if the page is a picture, with or without an OCR layer; otherwise 'digital'."""
    log = page.get_bboxlog()
    images = [(i, abs(pymupdf.Rect(box))) for i, (what, box) in enumerate(log) if what in ("fill-image", "fill-imgmask")]
    if sum(area for _, area in images) < IMAGE_AREA * abs(page.rect):
        return "digital"
    top = images[-1][0]  # text drawn before the last image is hidden under it
    marks = sum(len(s["chars"]) for s in page.get_texttrace() if s["type"] != 3 and s["opacity"] > 0 and s["seqno"] > top)
    marks += sum(what in ("fill-path", "stroke-path") for what, _ in log[top + 1:])
    return "digital" if marks >= MIN_MARKS else "scan"


def squash(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def agreement(lines, text):
    """Part of the character pairs in `lines` that `text` also has, or None if there is nothing to compare."""
    pairs = Counter(p for line in map(squash, lines) for p in (line[i:i + 2] for i in range(max(1, len(line) - 1)))
                    if p and "〓" not in p)
    text = squash(text)
    have = Counter(text[i:i + 2] for i in range(len(text) - 1)) + Counter(text)
    return sum((pairs & have).values()) / pairs.total() if pairs else None


def extracted():
    """What extract.py recorded: {"file", "sha256", "kinds": {page: kind}}."""
    if not PAGES.exists():
        raise ProjectError("src/pages.json missing; run extract")
    return json.loads(PAGES.read_text())


def source_path(proj):
    return ROOT / Path(proj["source"]["file"]).expanduser()


@lru_cache(maxsize=None)
def _open(path, want):
    if not path.exists():
        raise ProjectError(f"source file missing: {path}")
    if sha256(path) != want:
        raise ProjectError(f"source sha256 mismatch for {path}")
    if extracted()["sha256"] != want:
        raise ProjectError("src/ was extracted from another file; run extract again")
    return pymupdf.open(str(path))


def source_doc(proj):
    """The input document, checked against the recorded hash. Shared and read-only."""
    return _open(source_path(proj), proj["source"]["sha256"])


def japanese_lines(n):
    return [line for b in load_spec(n)["blocks"] for line in b.get("ja", []) if line.strip()]


def plan(proj):
    choice = proj.get("original", {})
    scope = choice.get("rebuild")
    if scope not in (None, "no_text", "bad_text", "all") or not isinstance(choice.get("copy", False), bool):
        raise ProjectError('project.json: original must be {"rebuild": "no_text" | "bad_text" | "all", "copy": true | false}')
    doc = source_doc(proj)
    rebuild, bad, kept = [], {}, 0
    for n in proj["order"]:
        lines = japanese_lines(n)
        if not lines:
            continue
        text = doc[n - 1].get_text()
        no_text = not text.strip() and page_kind(doc[n - 1]) == "scan"
        if not no_text:
            score = agreement(lines, text)
            if score is not None and score < MIN_AGREEMENT:
                bad[n] = round(score, 2)
        if no_text or scope == "all" or (scope == "bad_text" and n in bad):
            rebuild.append(n)
        else:
            kept += 1
    if bad and scope is None:
        pages = ", ".join(f"{n} ({score:.0%})" for n, score in bad.items())
        raise ProjectError(f"the original's embedded text does not match what is printed on page(s) {pages}. Ask the user "
                           'whether to keep or rebuild these pages, and record the answer as "original" in project.json '
                           '(no answer: {"rebuild": "no_text"})')
    return Plan(rebuild, bad, not kept, bool(choice.get("copy")) and (bool(rebuild) or not kept))
