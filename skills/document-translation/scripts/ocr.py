"""OCR drafts for writing page specs: clean/sNN.png -> specs/draft/sNN.json.

  ocr.py [N ...]        source page numbers (default: every cleaned page)

Draft fields:
  blocks          one per tesseract paragraph (psm 3): bbox [x0,y0,x1,y1] in clean-image px, ocr = raw
                  lines, ocr_conf = mean word confidence per line
  sparse_psm11    single lines from psm 11; the best line boxes
  inverted_psm11  the same on the inverted image; catches white text on dark bars
  embedded        text already in the PDF: its lines with boxes, and `agreement`, the part of tesseract's
                  confident Japanese that it contains (null if there is none). Low agreement means that the
                  embedded text is probably bad, or that tesseract misread the page: look at the image.
Copy what is right into specs/sNN.json and fix the text there.
"""
import argparse
import json
import re
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import pymupdf

from common import CJK_RE, CLEAN, SPECS, ProjectError, image_sha, tesseract_words
from original import MIN_AGREEMENT, agreement, extracted, sha256

DRAFT = SPECS / "draft"


def join_words(ws):
    s = ""
    for w in ws:
        t = w["text"]
        if s and re.match(r"[A-Za-z0-9]", s[-1]) and re.match(r"[A-Za-z0-9(]", t[0]):
            s += " "
        s += t
    return s


def bounds(ws):
    return [min(w["left"] for w in ws), min(w["top"] for w in ws),
            max(w["left"] + w["width"] for w in ws), max(w["top"] + w["height"] for w in ws)]


def mean_conf(ws):
    return sum(w["conf"] for w in ws) / len(ws)


def paragraphs(words):
    pars = defaultdict(lambda: defaultdict(list))
    for w in words:
        pars[w["block_num"], w["par_num"]][w["line_num"]].append(w)
    out = []
    for i, (_, lines) in enumerate(sorted(pars.items()), 1):
        lines = [ws for _, ws in sorted(lines.items())]
        out.append({"id": f"d{i}", "bbox": bounds([w for ws in lines for w in ws]),
                    "ocr": [join_words(ws) for ws in lines], "ocr_conf": [round(mean_conf(ws)) for ws in lines]})
    return out


def sparse_lines(words, min_conf):
    lines = defaultdict(list)
    for w in words:
        lines[w["block_num"], w["par_num"], w["line_num"]].append(w)
    out = [{"bbox": bounds(ws), "text": join_words(ws), "conf": round(mean_conf(ws))}
           for ws in lines.values() if mean_conf(ws) >= min_conf]
    return sorted(out, key=lambda o: (o["bbox"][1], o["bbox"][0]))


def embedded_lines(page, n):
    """The PDF's own text lines, with boxes in clean-image pixels."""
    meta = json.loads((CLEAN / "meta.json").read_text())[str(n)]
    w, h, angle = meta["w"], meta["h"], meta["angle"]
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle if abs(angle) >= 0.05 else 0, 1.0)  # as in preprocess.py
    to_px = page.rotation_matrix * pymupdf.Matrix(w / page.rect.width, h / page.rect.height) * pymupdf.Matrix(
        turn[0, 0], turn[1, 0], turn[0, 1], turn[1, 1], turn[0, 2], turn[1, 2])
    return [{"bbox": [round(v) for v in pymupdf.Rect(line["bbox"]) * to_px], "text": text}
            for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])
            if (text := "".join(s["text"] for s in line["spans"]).strip())]


def draft(n, embedded):
    png = CLEAN / f"s{n:02d}.png"
    with tempfile.TemporaryDirectory(prefix="doctrans-ocr-") as tmp:
        inverted = Path(tmp) / png.name
        cv2.imwrite(str(inverted), 255 - cv2.imread(str(png)))
        d = {"page": n,
             "blocks": paragraphs(tesseract_words(png, 3, "-c", "preserve_interword_spaces=1")),
             "sparse_psm11": sparse_lines(tesseract_words(png, 11), 40),
             "inverted_psm11": sparse_lines(tesseract_words(inverted, 11), 50)}
    score = None
    if embedded:
        seen = [ln["text"] for ln in d["sparse_psm11"] if ln["conf"] >= 80 and len(CJK_RE.findall(ln["text"])) > 1]
        score = agreement(seen, "\n".join(ln["text"] for ln in embedded))
        d["embedded"] = {"image": image_sha(n), "agreement": score, "lines": embedded}
    (DRAFT / png.with_suffix(".json").name).write_text(json.dumps(d, ensure_ascii=False, indent=1))
    return n, len(d["blocks"]), score


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pages", nargs="*", type=int)
    a = ap.parse_args()
    pages = a.pages or sorted(int(p.stem[1:]) for p in CLEAN.glob("s*.png"))
    if not pages:
        ap.error("no clean/sNN.png; run preprocess first")
    try:
        source = extracted()
        if sha256(source["file"]) != source["sha256"]:
            raise ProjectError(f"{source['file']} has changed; run extract again")
    except (ProjectError, OSError) as e:
        ap.exit(2, f"OCR ERROR: {e}\n")
    with pymupdf.open(source["file"]) as doc:  # read here: MuPDF is not thread-safe
        embedded = [embedded_lines(doc[n - 1], n) for n in pages]
    DRAFT.mkdir(parents=True, exist_ok=True)
    suspect = []
    with ThreadPoolExecutor(4) as ex:
        for n, count, score in ex.map(draft, pages, embedded):
            note = "" if score is None else f", embedded text agreement {score:.0%}"
            print(f"page {n}: {count} blocks{note} -> {DRAFT / f's{n:02d}.json'}")
            if score is not None and score < MIN_AGREEMENT:
                suspect.append(n)
    if suspect:
        print(f"CHECK EMBEDDED TEXT of page(s) {', '.join(map(str, suspect))} against the image. If it is bad, ask the "
              "user what to do with the original (SKILL.md, section 3).")


if __name__ == "__main__":
    main()
