"""Hard QA gate for the Japanese/English PDF pair. Every finding is a problem; any problem -> exit 1.

  verify.py [--dir DIR] [--report out/qa-report.json]      (default DIR = project publish_dir)

Checks (both files must exist; nothing is informational):
  specs      every page in order has a spec; text-bearing pages have blocks; blocks with Japanese have
             English unless "keep" gives a reason; 〓 (illegible) is carried into the English as
             "[illegible"; blank pages ("blank": true) contain no blocks and almost no ink
  review     every Japanese block and page has a blind second read of its current image and box, with no
             open disagreement; the reader finds printed contents exactly on the toc.pages (review.py)
  source     project source sha256 matches the input file and the PDFs built here carry
             source/sha256/revision in their metadata keywords
  original   a Japanese PDF that keeps every original page is byte-identical to the input. If only some
             pages are kept, those have the input's text and rendering, and all links, bookmarks and labels
             are the input's. The checks on structure, links and outline below then apply to the English PDF
             only. A delivered copy of the input is byte-identical to it.
  structure  page counts; page labels
  ja layer   extracted text of each rebuilt page == concatenated spec "ja" (whitespace-insensitive);
             generated navigation pages carry their "generated" label
  terms      every search_terms_ja / search_terms_en term is found in its PDF, except Japanese terms on
             pages that the user chose to keep despite bad embedded text
  en text    every block's English is present in the English page text; no kana/kanji in English text
  links      TOC/navigation links in both files == expected rect + destination; destination printed page
             == TOC number (printed TOC); text under each link is the row/entry title
  outline    bookmarks in both files == expected (level, title, page)
  OCR        tesseract jpn on (a) each cleaned page: confident Japanese words outside every spec block =
             uncovered text; (b) each rendered English page: confident Japanese words outside "keep"
             blocks = residual Japanese. Hits a human has reviewed go in project "ocr_reviewed".
             Any tesseract failure is a problem (never treated as clean).
"""
import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import pymupdf

import original
import review
from common import (CLEAN, CJK_RE, ROOT, Layout, OCRError, ProjectError, load_project, load_spec, norm,
                    norm_title, page_geom, plain, tesseract_words)

OCR_DPI = 200


def tesseract_ready():
    try:
        r = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"tesseract not runnable: {e}"
    langs = (r.stdout + r.stderr).split()
    if r.returncode != 0 or "jpn" not in langs:
        return f"tesseract has no 'jpn' language data (rc={r.returncode}); check TESSDATA_PREFIX"
    return None


def inside(cx, cy, b, pad):
    return b[0] - pad <= cx <= b[2] + pad and b[1] - pad <= cy <= b[3] + pad


def check_specs(proj, lay, P, info):
    ink_max = proj.get("blank_ink_max", 0.0004)
    for n in proj["order"]:
        try:
            spec = load_spec(n)
        except ProjectError as e:
            P.append(str(e))
            continue
        blocks = spec["blocks"]
        if spec.get("blank"):
            if not spec.get("note"):
                P.append(f"s{n:02d}: blank page needs a 'note' (e.g. 'intentionally blank, verified visually')")
            if any(b.get("ja") for b in blocks):
                P.append(f"s{n:02d}: marked blank but has Japanese blocks")
            g = cv2.imread(str(CLEAN / f"s{n:02d}.png"), cv2.IMREAD_GRAYSCALE)
            h, w = g.shape
            core = g[int(h * .04):int(h * .96), int(w * .04):int(w * .96)]
            ink = cv2.morphologyEx((core < 128).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
            frac = float(ink.mean())  # dark pixels after removing 1-px speckle
            info["blank_pages"].append({"src": n, "ink_fraction": round(frac, 5), "note": spec.get("note")})
            if frac > ink_max:
                P.append(f"s{n:02d}: marked blank but page has ink (fraction {frac:.4f} > {ink_max})")
            continue
        if not any(b.get("ja") for b in blocks):
            P.append(f"s{n:02d}: no Japanese blocks on a page not marked blank")
        for b in blocks:
            bid = f"s{n:02d}:{b.get('id')}"
            if not (isinstance(b.get("bbox"), list) and len(b["bbox"]) == 4):
                P.append(f"{bid}: bad bbox")
                continue
            ja = "".join(b.get("ja", []))
            keep = b.get("keep")
            if keep is not None and not (isinstance(keep, str) and keep.strip()):
                P.append(f"{bid}: 'keep' must be a non-empty reason")
            if ja.strip() and "en" not in b and not keep:
                P.append(f"{bid}: Japanese without English and without a justified 'keep'")
            if b.get("erase") is False and ja.strip() and not keep:
                P.append(f"{bid}: Japanese left visible (erase:false) without a justified 'keep'")
            if "〓" in ja:
                en = b.get("en", "")
                if "[illegible" not in en.lower() and "illegible" not in (keep or "").lower():
                    P.append(f"{bid}: 〓 in Japanese but English lacks '[illegible in source]'")
                info["illegible"].append({"src": n, "block": b.get("id"), "ja": ja, "en": plain(b.get("en", "")),
                                          "note": b.get("note", "")})
            if keep:
                info["kept"].append({"src": n, "block": b.get("id"), "ja": ja, "reason": keep})


def check_review(proj, P, info):
    for n in proj["order"]:
        try:
            issues, resolved, readers = review.evaluate(proj, n)
        except review.ReviewError as e:
            P.append(f"review: {e}")
            continue
        P += [f"review s{n:02d} {i['item']}: {i['message']}" for i in issues]
        info["blind_reads"].append({"src": n, "readers": readers})
        info["resolved_disagreements"] += resolved


def check_pdf_basics(proj, lay, docs, P):
    src = proj["source"]
    want_kw = [f"sha256={src['sha256']}", f"revision={src['revision']}"]
    for lang, d in docs.items():
        if len(d) != lay.total_pages:
            P.append(f"{lang}: {len(d)} pages, expected {lay.total_pages}")
        kw = d.metadata.get("keywords", "")
        for k in want_kw:
            if k not in kw:
                P.append(f"{lang}: metadata keywords lack '{k}'")
        labels = [d[i].get_label() for i in range(len(d))]
        if labels != lay.labels_list():
            P.append(f"{lang}: page labels {labels} != expected {lay.labels_list()}")


def same_links(a, b):
    def key(page):
        return [(ln["kind"], tuple(round(v, 1) for v in ln["from"]), ln.get("page"), ln.get("uri"), ln.get("name"))
                for ln in page.get_links()]
    return key(a) == key(b)


def check_original(proj, plan, pdf_dir, ja, P, info):
    """Kept original pages and delivered copies of the input must be what the input has."""
    src = original.source_doc(proj)
    info["original"] = {"rebuilt_pages": plan.rebuild, "bad_embedded_text": plan.bad, "copy_delivered": plan.copy,
                        "japanese_pdf": "rebuilt" if plan.full else "pages replaced" if plan.rebuild else "input file"}
    want = proj["source"]["sha256"]
    if plan.copy:
        f = Path(pdf_dir) / proj["out_original"]
        if not f.exists() or original.sha256(f) != want:
            P.append(f"copy of the original missing or changed: {f.name}")
    if plan.full:
        return
    if not plan.rebuild:
        if original.sha256(Path(pdf_dir) / proj["out_ja"]) != want:
            P.append("ja: not identical to the input file, although every original page is kept")
        return
    if len(ja) != len(src):
        P.append(f"ja: {len(ja)} pages, the input has {len(src)}")
        return
    if ja.get_toc() != src.get_toc():
        P.append("ja: bookmarks differ from the input")
    for i, (got, orig) in enumerate(zip(ja, src)):
        if not same_links(got, orig) or got.get_label() != orig.get_label():
            P.append(f"ja p{i+1}: links or page label differ from the input")
        if i + 1 in plan.rebuild:
            check_layer(got, i + 1, P)
        elif got.get_text() != orig.get_text() or got.get_pixmap(dpi=100).samples != orig.get_pixmap(dpi=100).samples:
            P.append(f"ja p{i+1}: kept page differs from the input")


def check_layer(page, src, P):
    want, got = norm("".join(original.japanese_lines(src))), norm(page.get_text())
    if got != want:
        P.append(f"ja p{page.number+1} (s{src:02d}): text layer != spec transcription ({len(got)} vs {len(want)} chars)")


def check_text(proj, lay, plan, docs, built, P, info):
    ja, en = docs["ja"], docs["en"]
    items = lay.page_sources()
    for i, it in enumerate(items):
        if isinstance(it, tuple):
            for lang, d in built.items():
                if norm(lay.labels["nav"][lang]) not in norm(d[i].get_text()):
                    P.append(f"{lang} p{i+1}: generated navigation page lacks its 'generated' label")
            continue
        spec = load_spec(it)
        if plan.full:
            check_layer(ja[i], it, P)
        etext = norm(en[i].get_text())
        for c in sorted(set(CJK_RE.findall(en[i].get_text()))):
            P.append(f"en p{i+1} (s{it:02d}): Japanese character {c!r} in English text layer")
            break
        for b in spec["blocks"]:
            if b.get("en"):
                if norm(plain(b["en"])) not in etext:
                    P.append(f"en p{i+1} (s{it:02d}): English of block {b['id']} missing from page text")
    unsearchable = "\n".join(norm("".join(original.japanese_lines(n))) for n in plan.bad if n not in plan.rebuild)
    for key, d, lang in (("search_terms_ja", ja, "ja"), ("search_terms_en", en, "en")):
        terms = proj.get(key, [])
        if lang == "ja" and not terms:
            P.append("project search_terms_ja is empty (configure key terms to prove searchability)")
        for t in terms:
            hits = [i + 1 for i in range(len(d)) if d[i].search_for(t)]
            info["search"][f"{lang}:{t}"] = hits
            if not hits and not (lang == "ja" and norm(t) in unsearchable):
                P.append(f"{lang}: search term {t!r} not found")


def check_nav(proj, lay, docs, P, info):
    exp = lay.expected_links()
    labels = lay.labels_list()
    for lang, d in docs.items():
        actual = {}
        for pidx in {e[0] for e in exp}:
            actual[pidx] = [l for l in d[pidx].get_links() if l.get("kind") == pymupdf.LINK_GOTO]
        n_act = sum(len(v) for v in actual.values())
        if n_act != len(exp):
            P.append(f"{lang}: {n_act} navigation links, expected {len(exp)}")
        for pidx, rect, dest, y, e in exp:
            match = [l for l in actual.get(pidx, []) if abs(l["from"].x0 - rect.x0) < 1.5 and abs(l["from"].y0 - rect.y0) < 1.5
                     and abs(l["from"].x1 - rect.x1) < 1.5 and abs(l["from"].y1 - rect.y1) < 1.5]
            if not match:
                P.append(f"{lang}: link for {e[lang]!r} missing on p{pidx+1}")
                continue
            if match[0]["page"] != dest:
                P.append(f"{lang}: link {e[lang]!r} -> p{match[0]['page']+1}, expected p{dest+1}")
            if lay.mode == "source" and e["printed"] is not None and labels[match[0]["page"]] != str(e["printed"]):
                P.append(f"{lang}: link {e[lang]!r} lands on printed page {labels[match[0]['page']]}, TOC says {e['printed']}")
            under = norm_title(d[pidx].get_textbox(rect))
            want = norm_title(e[lang])[:8]
            if want not in under:
                P.append(f"{lang}: text under link rect {under[:30]!r} does not contain title {e[lang]!r}")
        info["links"][lang] = n_act
        got = [[l, t, p] for l, t, p in d.get_toc(simple=True)]
        want = [[l, t, p] for l, t, p, _ in lay.expected_outline(lang)]
        info["outline"][lang] = len(got)
        if got != want:
            diff = [(a, b) for a, b in zip(got + [None] * len(want), want + [None] * len(got)) if a != b][:3]
            P.append(f"{lang}: outline differs from expected ({len(got)} vs {len(want)} entries), first diffs {diff}")


def check_ocr(proj, lay, docs, P, info, workers=4):
    err = tesseract_ready()
    if err:
        P.append("OCR failed: " + err)
        return
    minc = proj.get("ocr_min_conf", 80)
    reviewed = {(r["check"], int(r["src"]), r["text"]) for r in proj.get("ocr_reviewed", [])}
    items = lay.page_sources()
    tmp = Path(tempfile.mkdtemp(prefix="jdmt-ocr-"))
    jobs = []
    for i, it in enumerate(items):
        if isinstance(it, tuple):
            continue
        jobs.append(("ja_coverage", i, it, CLEAN / f"s{it:02d}.png"))
        png = tmp / f"en_{i:03d}.png"
        docs["en"][i].get_pixmap(dpi=OCR_DPI).save(str(png))
        jobs.append(("en_residual", i, it, png))

    def run(job):
        try:
            return job, tesseract_words(job[3], 11), None
        except OCRError as e:
            return job, None, str(e)

    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(run, jobs))
    for (check, i, src, png), words, error in results:
        if error:
            P.append(f"OCR failed ({check}, s{src:02d}): {error}")
            continue
        blocks = load_spec(src)["blocks"]
        s, ox, oy = page_geom(src)
        for word in words:
            text, conf = word["text"], word["conf"]
            if conf < minc or len(CJK_RE.findall(text)) < 2:
                continue
            cx, cy = word["left"] + word["width"] / 2, word["top"] + word["height"] / 2
            if check == "en_residual":  # rendered-page px -> source px
                cx = (cx * 72 / OCR_DPI - ox) / s
                cy = (cy * 72 / OCR_DPI - oy) / s
                ok = any(inside(cx, cy, b["bbox"], 10) for b in blocks if b.get("keep"))
            else:
                ok = any(inside(cx, cy, b["bbox"], 10) for b in blocks)
            hit = {"check": check, "src": src, "text": text, "conf": round(conf), "at_px": [round(cx), round(cy)]}
            if ok:
                continue
            if (check, src, text) in reviewed:
                info["ocr_reviewed_hits"].append(hit)
                continue
            info["ocr_unreviewed_hits"].append(hit)
            what = "uncovered Japanese text (no spec block)" if check == "ja_coverage" else "residual Japanese in English page"
            P.append(f"{what}: s{src:02d} {text!r} conf {conf:.0f} at px {hit['at_px']}")
    for f in tmp.iterdir():
        f.unlink()
    tmp.rmdir()


def run(pdf_dir, report_path=None):
    """Return list of problems (empty = pass). Writes a JSON QA report if report_path is given."""
    P = []
    info = {"illegible": [], "kept": [], "blank_pages": [], "search": {}, "links": {}, "outline": {},
            "ocr_reviewed_hits": [], "ocr_unreviewed_hits": [], "blind_reads": [], "resolved_disagreements": []}
    try:
        proj = load_project()
        lay = Layout(proj)
    except (ProjectError, FileNotFoundError, KeyError) as e:
        P.append(f"project error: {e}")
        proj = lay = None
    docs = {}
    if proj:
        for lang in ("ja", "en"):
            f = Path(pdf_dir) / proj[f"out_{lang}"]
            if not f.exists():
                P.append(f"{lang} PDF missing: {f.name}")
            else:
                docs[lang] = pymupdf.open(str(f))
        check_specs(proj, lay, P, info)
    specs_ok = proj and not any("spec for source page" in p for p in P)
    if specs_ok:
        try:
            plan = original.plan(proj)
        except ProjectError as e:
            P.append(f"project error: {e}")
            specs_ok = False
    if specs_ok:
        check_review(proj, P, info)
    if specs_ok and len(docs) == 2:
        built = docs if plan.full else {"en": docs["en"]}  # PDFs with our own pages, links and bookmarks
        check_original(proj, plan, pdf_dir, docs["ja"], P, info)
        check_pdf_basics(proj, lay, built, P)
        if not any("pages, expected" in p for p in P):
            check_text(proj, lay, plan, docs, built, P, info)
            check_nav(proj, lay, built, P, info)
            check_ocr(proj, lay, docs, P, info)
    if report_path:
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        Path(report_path).write_text(json.dumps({"pass": not P, "problems": P, **info}, ensure_ascii=False, indent=1))
    return P


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir")
    ap.add_argument("--report", default=str(ROOT / "out" / "qa-report.json"))
    a = ap.parse_args()
    try:
        d = a.dir or str(ROOT / load_project().get("publish_dir", "out/final"))
    except ProjectError as e:
        print("FAIL: project error:", e)
        sys.exit(1)
    P = run(d, a.report)
    if P:
        print(f"FAIL: {len(P)} problem(s)")
        for p in P:
            print("  -", p)
        sys.exit(1)
    print("PASS: both PDFs verified; report", a.report)


if __name__ == "__main__":
    main()
