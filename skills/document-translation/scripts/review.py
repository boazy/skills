"""Blind second read: a fresh vision model transcribes the page images; verify.py compares it with the specs.

  review.py prepare [N ...]          write review/sNN/packet-K/ with every crop that still needs a blind read
  review.py compare [N ...]          list unread crops and disagreements; exit 1 if there are any
  review.py resolve N ITEM REASON    record why the spec is right after looking at the image again
                                     (ITEM: a block id, or page:contents_page, page:printed_page,
                                     page:outside_boxes)

A packet holds images and instructions only, never the spec's text or an OCR draft. Its reader writes
read.json into it. Reads are tied to the image and the block's bbox, so changing either voids them.
Every difference blocks publication until the spec is corrected or the difference is resolved. A difference
in numbers, Latin or katakana words, negations or limits also needs a blind read that agrees with the spec:
a reason alone cannot settle it. `prepare` issues those crops again for another reader.

A born-digital page needs no blind read if its spec has exactly the Japanese of the PDF's embedded text and
OCR of the page confirms that text (`agreement` in its draft, ocr.py).
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from common import CJK_RE, CLEAN, ROOT, SPECS, ProjectError, image_sha, load_project, load_spec
from original import MIN_AGREEMENT, japanese_lines, page_kind, source_doc

REVIEW = ROOT / "review"
INSTRUCTIONS = Path(__file__).resolve().parent.parent / "references" / "blind-reader.md"
OUTLINE = (255, 120, 0)  # BGR
SHEET_W, SHEET_H = 1500, 1500
PAGE_FIELDS = ("contents_page", "printed_page", "outside_boxes")

DASHES = str.maketrans({c: "-" for c in "‐‑‒–—―−"} | {"〜": "~", "∼": "~"})
CRITICAL = re.compile(
    r"[A-Za-z0-9]+(?:[.,:/-][A-Za-z0-9]+)*|[-+±%°<>≤≥=×÷~]|[ァ-ヺー]+|[〇一二三四五六七八九十百千万億半]+"
    r"|禁止|厳禁|ない|なく|なかっ|なけれ|ません|ず|ぬ|不|未満|未|無|非|以上|以下|以内|以外|超|のみ|だけ|〓")


# a standalone dimension such as 60x90cm or 60cmx90cm; the lookarounds keep model names like AB-1X2 out
DIMENSION = re.compile(r"(?<![A-Za-z0-9.-])\d+(?:\.\d+)?(?:mm|cm|m)?(?:[xX×]\d+(?:\.\d+)?(?:mm|cm|m)?)+(?![A-Za-z0-9-])")


class ReviewError(Exception):
    pass


def norm_read(text):
    """Comparable form: width variants, dashes, whitespace and x for × in dimensions with a unit are no differences."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).translate(DASHES))
    return DIMENSION.sub(lambda d: re.sub("[xX]", "×", d[0]) if "m" in d[0] else d[0], text)


def critical(text):
    return CRITICAL.findall(norm_read(text))


def ja_blocks(n):
    return [b for b in load_spec(n)["blocks"] if "".join(b.get("ja", [])).strip()]


def from_embedded_text(proj, n):
    """True if the transcription is the born-digital page's own text and OCR of the page confirmed that text."""
    page = source_doc(proj)[n - 1]
    if page_kind(page) != "digital":
        return False
    if load_spec(n).get("blank"):  # verify.py checks that the page has no ink
        return not page.get_text().strip()
    draft = SPECS / f"draft/s{n:02d}.json"
    check = json.loads(draft.read_text()).get("embedded") if draft.exists() else None
    if not check or check["image"] != image_sha(n) or (check["agreement"] or 0) < MIN_AGREEMENT:
        return False
    text, lines = norm_read(page.get_text()), [norm_read(line) for line in japanese_lines(n)]
    return (all(line in text for line in lines)
            and Counter(CJK_RE.findall(text)) == Counter(CJK_RE.findall("".join(lines))))


def key(n, boxes):
    return hashlib.sha256(json.dumps([image_sha(n), boxes]).encode()).hexdigest()[:16]


def crop_key(n, blk):
    return key(n, blk["bbox"])


def page_key(n):
    return key(n, [b["bbox"] for b in ja_blocks(n)])


def packets(n):
    return sorted((REVIEW / f"s{n:02d}").glob("packet-*"), key=lambda p: int(p.name.split("-")[1]))


def load_reads(n):
    """({crop key: [(text, crop image)]}, {page key: page answers}, reader names) from all finished packets."""
    crops, pages, readers = {}, {}, []
    for packet in packets(n):
        f = packet / "read.json"
        if not f.exists():
            continue
        request = json.loads((packet / "request.json").read_text())
        try:
            read = json.loads(f.read_text())
            if not str(read["reader"]).strip():
                raise ValueError("'reader' is empty")
            for label, k in request["crops"].items():
                lines = read["crops"][label]
                if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
                    raise ValueError(f"crop {label} must be a list of strings")
                crops.setdefault(k, []).append(("".join(lines), packet / f"{label}.png"))
            if request["page"]:
                page = read["page"]
                if not (isinstance(page["contents_page"], bool) and isinstance(page["printed_page"], str)
                        and isinstance(page["outside_boxes"], list)):
                    raise ValueError("'page' answers have the wrong types")
                pages[request["page"]] = {field: page[field] for field in PAGE_FIELDS}
        except (ValueError, KeyError, TypeError) as e:
            raise ReviewError(f"{f.relative_to(ROOT)} is not a valid read: {type(e).__name__}: {e}") from e
        readers.append(str(read["reader"]))
    return crops, pages, readers


def load_resolutions(n):
    f = REVIEW / f"s{n:02d}" / "resolved.json"
    return json.loads(f.read_text()) if f.exists() else {}


def evaluate(proj, n):
    """(open issues, resolved items, reader names). An issue has item, state, message and what to resolve.

    States: unread, critical (needs another blind read or a corrected spec), unresolved.
    """
    if from_embedded_text(proj, n):
        return [], [], ["none needed: text of the born-digital page"]
    crops, pages, readers = load_reads(n)
    recorded = load_resolutions(n)
    issues, resolved = [], []

    def dispute(item, k, spec, reads, where):
        basis = {"key": k, "spec": spec, "reads": reads}
        r = recorded.get(item, {})
        if {f: r.get(f) for f in basis} == basis and r.get("reason", "").strip():
            resolved.append({"src": n, "item": item, **r})
        else:
            issues.append({"item": item, "state": "unresolved", "basis": basis,
                           "message": f"unresolved disagreement: spec {spec!r}, blind read {reads!r} ({where})"})

    for b in ja_blocks(n):
        spec, k = "".join(b["ja"]), crop_key(n, b)
        reads = crops.get(k, [])
        if not reads:
            issues.append({"item": b["id"], "state": "unread", "message": "no blind read of the current image and bbox"})
            continue
        dissent = [t for t, _ in reads if norm_read(t) != norm_read(spec)]
        if not dissent:
            continue
        where = reads[-1][1].relative_to(ROOT)
        if critical(spec) not in [critical(t) for t, _ in reads]:
            issues.append({"item": b["id"], "state": "critical",
                           "message": "disagreement in numbers, names or negations, and no blind read agrees with "
                                      f"the spec: spec {spec!r}, blind read {dissent!r} ({where})"})
        else:
            dispute(b["id"], k, spec, dissent, where)

    k = page_key(n)
    if k not in pages:
        issues.append({"item": "page", "state": "unread", "message": "no blind read of the whole page with its current boxes"})
    else:
        want = {"contents_page": n in contents_pages(proj), "printed_page": str(load_spec(n).get("printed_page") or ""),
                "outside_boxes": []}
        for field in PAGE_FIELDS:
            got = pages[k][field]
            same = norm_read(got) == norm_read(want[field]) if field == "printed_page" else got == want[field]
            if not same:
                dispute(f"page:{field}", k, want[field], got, "whole page")
    return issues, resolved, readers


# ---- packets --------------------------------------------------------------------------------------
def crop_image(img, bbox):
    """The block with some context, enlarged; the outline marks what to transcribe."""
    x0, y0, x1, y1 = (int(round(v)) for v in bbox)
    h, w = img.shape[:2]
    cx0, cy0, cx1, cy1 = max(0, x0 - 24), max(0, y0 - 24), min(w, x1 + 24), min(h, y1 + 24)
    crop = img[cy0:cy1, cx0:cx1]
    z = min(2.5, (SHEET_W - 20) / crop.shape[1], (SHEET_H - 60) / crop.shape[0])
    crop = cv2.resize(crop, None, fx=z, fy=z, interpolation=cv2.INTER_CUBIC if z > 1 else cv2.INTER_AREA)
    a, b = (int((x0 - 5 - cx0) * z), int((y0 - 5 - cy0) * z)), (int((x1 + 5 - cx0) * z), int((y1 + 5 - cy0) * z))
    cv2.rectangle(crop, a, b, OUTLINE, 2)
    return crop


def write_sheets(packet, crops):
    """Stack labelled crops so that one viewer image holds many of them at full size."""
    sheet, y, count = None, 0, 0

    def flush():
        nonlocal count
        if sheet is not None:
            count += 1
            cv2.imwrite(str(packet / f"sheet-{count}.png"), sheet[:y])

    for label, crop in crops:
        need = crop.shape[0] + 50
        if sheet is None or y + need > SHEET_H:
            flush()
            sheet, y = np.full((SHEET_H, SHEET_W, 3), 235, np.uint8), 0
        cv2.putText(sheet, label, (10, y + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 200), 2)
        sheet[y + 40:y + 40 + crop.shape[0], 10:10 + crop.shape[1]] = crop
        y += need
    flush()


def prepare(proj, n):
    if from_embedded_text(proj, n):
        return None
    crops, pages, _ = load_reads(n)
    todo = []
    for b in ja_blocks(n):
        reads = [t for t, _ in crops.get(crop_key(n, b), [])]
        if not reads or critical("".join(b["ja"])) not in [critical(t) for t in reads]:
            todo.append(b)
    ask_page = page_key(n) not in pages
    for packet in packets(n):
        if not (packet / "read.json").exists():
            shutil.rmtree(packet)
    if not todo and not ask_page:
        return None
    done = packets(n)
    packet = REVIEW / f"s{n:02d}" / f"packet-{int(done[-1].name.split('-')[1]) + 1 if done else 1}"
    packet.mkdir(parents=True)
    img = cv2.imread(str(CLEAN / f"s{n:02d}.png"))
    labelled = [(f"c{i:02d}", b) for i, b in enumerate(todo, 1)]
    images = [(label, crop_image(img, b["bbox"])) for label, b in labelled]
    for label, crop in images:
        cv2.imwrite(str(packet / f"{label}.png"), crop)
    write_sheets(packet, images)
    if ask_page:
        for b in ja_blocks(n):
            x0, y0, x1, y1 = (int(round(v)) for v in b["bbox"])
            cv2.rectangle(img, (x0 - 5, y0 - 5), (x1 + 5, y1 + 5), OUTLINE, 2)
        cv2.imwrite(str(packet / "page.png"), img)
    (packet / "request.json").write_text(json.dumps(
        {"crops": {label: crop_key(n, b) for label, b in labelled}, "page": page_key(n) if ask_page else None}, indent=1))
    shutil.copyfile(INSTRUCTIONS, packet / "INSTRUCTIONS.md")
    return packet


def contents_pages(proj):
    return proj["toc"]["pages"] if proj["toc"]["mode"] == "source" else []


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    for name in ("prepare", "compare"):
        sub.add_parser(name).add_argument("pages", nargs="*", type=int)
    p = sub.add_parser("resolve")
    p.add_argument("page", type=int)
    p.add_argument("item")
    p.add_argument("reason")
    a = ap.parse_args()
    try:
        proj = load_project()
        if a.action == "prepare":
            made = [d for n in a.pages or proj["order"] if (d := prepare(proj, n))]
            print("\n".join(str(d) for d in made) or "nothing left to read")
            return 0
        if a.action == "compare":
            count = 0
            for n in a.pages or proj["order"]:
                for issue in evaluate(proj, n)[0]:
                    count += 1
                    print(f"s{n:02d} {issue['item']} [{issue['state']}] {issue['message']}")
            print(f"{count} open item(s)" if count else "all pages agree with their blind reads")
            return 1 if count else 0
        issue = next((i for i in evaluate(proj, a.page)[0] if i["item"] == a.item), None)
        if issue is None:
            raise ReviewError(f"s{a.page:02d} {a.item}: no open disagreement")
        if issue["state"] != "unresolved":
            raise ReviewError(f"s{a.page:02d} {a.item} cannot be resolved with a reason: {issue['message']}")
        if not a.reason.strip():
            raise ReviewError("the reason is empty")
        done = load_resolutions(a.page)
        done[a.item] = {**issue["basis"], "reason": a.reason.strip()}
        (REVIEW / f"s{a.page:02d}" / "resolved.json").write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(f"resolved s{a.page:02d} {a.item}")
        return 0
    except (ProjectError, ReviewError) as e:
        print("REVIEW ERROR:", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
