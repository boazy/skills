"""Pipeline tests on synthetic fixtures: positive pair builds (printed TOC and no printed TOC) and
negative cases that must fail the gate without publishing. Exit 0 only if every case behaves.

  doctrans.py test [--keep DIR]

doctrans.py provides the packages, tesseract and the language data. The tests themselves use no network.
"""
import argparse
import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture import ROT_DEG, SCRIPTS, make_project  # noqa: E402

sys.path.insert(0, str(SCRIPTS))
import models  # noqa: E402
import review  # noqa: E402

RESULTS = []


def py(root, stage, *args, env=None):
    r = subprocess.run([sys.executable, str(SCRIPTS / stage), *args], cwd=root, capture_output=True, text=True,
                       env={**os.environ, **(env or {})}, timeout=900)
    return r.returncode, r.stdout + r.stderr


def case(name):
    def deco(fn):
        @functools.wraps(fn)
        def wrapped(*a):
            t = time.time()
            try:
                fn(*a)
                RESULTS.append((name, "PASS", f"{time.time()-t:.1f}s", ""))
            except AssertionError as e:
                RESULTS.append((name, "FAIL", f"{time.time()-t:.1f}s", str(e)[:1500]))
        return wrapped
    return deco


def published(root):
    proj = json.loads((root / "specs/project.json").read_text())
    d = root / proj.get("publish_dir", "out/final")
    return [d / proj["out_ja"], d / proj["out_en"]]


def edit_json(path, fn):
    d = json.loads(path.read_text())
    fn(d)
    path.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def expect_fail(rc, out, code, needle):
    assert rc == code, f"expected exit {code}, got {rc}:\n{out[-1500:]}"
    assert needle in out, f"expected message containing {needle!r}:\n{out[-1500:]}"


# ------------------------------------------------------------------------------------------------
@case("P1 printed-TOC pair: build, verify, publish both; separate cover and TOC; deskew")
def p_source(root):
    rc, out = py(root, "render.py")
    assert rc == 0, out[-2000:]
    ja, en = published(root)
    assert ja.exists() and en.exists(), "pair not published"
    rc, out = py(root, "verify.py")
    assert rc == 0, out[-2000:]
    for f in (ja, en):
        d = pymupdf.open(str(f))
        assert len(d) == 5
        assert len(d[1].get_links()) == 3, "3 TOC rows must be links on the TOC page (output p2)"
        assert [d[i].get_label() for i in range(5)] == ["Cover", "Contents", "1", "2", "Blank"]
        toc = d.get_toc()
        assert toc[0][1] in ("表紙", "Front Cover") and toc[1][1] in ("もくじ", "Contents"), toc
    assert "警告" in pymupdf.open(str(ja))[2].get_text()
    assert "WARNING" in pymupdf.open(str(en))[2].get_text()
    meta = json.loads((root / "clean/meta.json").read_text())
    assert abs(abs(meta["2"]["angle"]) - ROT_DEG) < 0.15, f"deskew angle {meta['2']['angle']}"
    # TOC title boxes must cover whole titles (multi-fragment kanji such as 警告), else Japanese survives
    toc_spec = json.loads((root / "specs/s05.json").read_text())
    for b in toc_spec["blocks"]:
        if b["id"].startswith("toc") and not b["id"].startswith("tocn"):
            ja = b["ja"][0]
            want = pymupdf.Font("cjk").text_length(ja, 14) * 150 / 72
            got = b["bbox"][2] - b["bbox"][0]
            assert got >= 0.92 * want, f"TOC title box for {ja} is {got}px wide, text is {want:.0f}px"


@case("P2 no printed TOC: generated, labelled navigation page + bookmarks in both PDFs")
def p_generated(root):
    rc, out = py(root, "render.py")
    assert rc == 0, out[-2000:]
    ja, en = published(root)
    dj, de = pymupdf.open(str(ja)), pymupdf.open(str(en))
    assert len(dj) == len(de) == 7, "6 scanned pages + 1 generated navigation page"
    assert "generated" in de[1].get_text() and "生成" in dj[1].get_text(), "nav page must say it is generated"
    assert len(de[1].get_links()) == 5 and len(dj[1].get_links()) == 5
    assert [x[1] for x in de.get_toc()] == ["Front Cover",
                                            "Navigation (generated for this PDF; not part of the original document)",
                                            "Introduction", "WARNING", "Care", "Storage", "Disposal"], de.get_toc()
    assert de[1].get_label() == "Nav"


@case("P5 short document without printed TOC: no navigation page, links or bookmarks")
def p_none(root):
    rc, out = py(root, "render.py")
    assert rc == 0, out[-2000:]
    for f in published(root):
        d = pymupdf.open(str(f))
        assert len(d) == 4 and not d.get_toc() and not any(p.get_links() for p in d)
    assert "警告" in pymupdf.open(str(published(root)[0]))[1].get_text(), "the original must stay searchable"
    edit_json(root / "specs/project.json", lambda d: d.update(toc={"mode": "generated"}))
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 2, "needs 6 pages or more")


@case("P6 printed TOC over two pages: every row is a link in both PDFs, also one without a number")
def p_two_pages(root):
    rc, out = py(root, "render.py")
    assert rc == 0, out[-2000:]
    for f in published(root):
        d = pymupdf.open(str(f))
        assert [[ln["page"] for ln in d[i].get_links()] for i in (1, 2)] == [[3, 3], [4]]
        assert len(d) == 6 and len(d.get_toc()) == 5, d.get_toc()


# ---- what the Japanese PDF keeps of the input
def report(root):
    return json.loads((root / "out/qa-report.json").read_text())


def choose(root, **choice):
    edit_json(root / "specs/project.json", lambda d: d.update(original=choice))


def build_ok(root):
    rc, out = py(root, "render.py")
    assert rc == 0, out[-2000:]
    return published(root)


def gray(page, size=(300, 420)):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(size[0] / page.rect.width, size[1] / page.rect.height), colorspace="gray")
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:size[1] - 2, :size[0] - 2].astype(int)


@case("O1 born-digital input: Japanese PDF is the input file, no blind read or cleanup, English is complete")
def o_digital(root):
    ja, en = build_ok(root)
    assert ja.read_bytes() == (root / "source-scan.pdf").read_bytes()
    assert not (root / "review").exists(), "text confirmed by OCR needs no blind read"
    for i in range(4):
        assert (root / f"src/p-{i:03d}.png").read_bytes() == (root / f"clean/s{i + 1:02d}.png").read_bytes()
    d = pymupdf.open(str(en))
    assert len(d) == 4 and "WARNING" in d[1].get_text()
    draft = json.loads((root / "specs/draft/s01.json").read_text())["embedded"]
    line = next(ln for ln in draft["lines"] if ln["text"] == "警告")
    box = next(b["bbox"] for b in json.loads((root / "specs/s01.json").read_text())["blocks"] if b["id"] == "h2")
    assert max(abs(a - b) for a, b in zip(line["bbox"], box)) < 40, (line, box)
    assert report(root)["original"]["japanese_pdf"] == "input file"


@case("O2 a wrong transcription of a born-digital page needs a blind read")
def o_digital_wrong(root):
    for ja in ("水洗いをしないでください。", "洗いはしないでください。"):  # changed, shortened
        edit_json(root / "specs/s02.json", lambda d: d["blocks"][1].update(ja=[ja]))
        rc, out = py(root, "review.py", "compare", "2")
        expect_fail(rc, out, 1, "s02 p3 [unread]")


@case("O3 a changed Japanese PDF fails verification when the original is kept")
def o_changed(root):
    ja = build_ok(root)[0]
    with open(ja, "ab") as f:
        f.write(b"\n")
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "not identical to the input file")


@case("O4 scan with good OCR: input file kept, blind read still required")
def o_ocr(root):
    ja = build_ok(root)[0]
    assert ja.read_bytes() == (root / "source-scan.pdf").read_bytes()
    shutil.rmtree(root / "review")
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "review s01 h1: no blind read")


def bad_text(root, japanese_after_rebuild):
    """The three answers the user can give about bad embedded text."""
    source = (root / "source-scan.pdf").read_bytes()
    draft = json.loads((root / "specs/draft/s01.json").read_text())["embedded"]
    assert draft["agreement"] < 0.5, draft
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 2, "Ask the user")
    copy = root / "out/final/Fixture - Japanese (original file).pdf"

    choose(root, rebuild="no_text")
    ja = build_ok(root)[0]
    assert ja.read_bytes() == source and not copy.exists()
    assert "1" in report(root)["original"]["bad_embedded_text"]

    choose(root, rebuild="bad_text", copy=True)
    ja = build_ok(root)[0]
    assert copy.read_bytes() == source and ja.read_bytes() != source
    assert report(root)["original"]["japanese_pdf"] == japanese_after_rebuild
    d = pymupdf.open(str(ja))
    assert any("使用前に説明書をよく読んでください。" in p.get_text() for p in d)
    copy.write_bytes(source + b"\n")
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "copy of the original missing or changed")

    choose(root, rebuild="bad_text")
    build_ok(root)
    assert not copy.exists(), "a copy from an earlier build must not stay"


@case("O5 bad OCR on one page: ask; keep, rebuild that page, or rebuild and add the original")
def o_bad_ocr(root):
    bad_text(root, "pages replaced")
    ja, src = pymupdf.open(str(published(root)[0])), pymupdf.open(str(root / "source-scan.pdf"))
    assert report(root)["original"]["rebuilt_pages"] == [1]
    assert ja.get_toc() == src.get_toc() and len(ja[0].get_links()) == 2


@case("O6 born-digital with a broken font mapping: ask; same three answers; blind read required")
def o_bad_digital(root):
    assert (root / "review/s01/packet-1/read.json").exists()
    bad_text(root, "rebuilt")


@case("O7 rebuild all: a good original is rebuilt only on request")
def o_all(root):
    choose(root, rebuild="all")
    ja = build_ok(root)[0]
    assert report(root)["original"]["japanese_pdf"] == "rebuilt"
    assert [p.get_label() for p in pymupdf.open(str(ja))] == ["Cover", "1", "2", "Blank"]
    choose(root, rebuild="everything")
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 2, "original must be")


@case("O8 mixed input: only scans without text are replaced; kept pages, links and bookmarks survive; rotated page")
def o_mixed(root):
    ja = build_ok(root)[0]
    assert report(root)["original"]["rebuilt_pages"] == [4]
    got, src = pymupdf.open(str(ja)), pymupdf.open(str(root / "source-scan.pdf"))
    assert got.get_toc() == src.get_toc() == [[1, "表紙", 4]]
    assert [ln.get("page", ln.get("uri")) for ln in got[0].get_links()] == [3, "https://example.com/"]
    assert got[0].get_fonts() and not got[0].get_images(), "born-digital page must stay vector"
    assert "取扱説明書" in got[3].get_text() and not src[3].get_text().strip()
    assert got[3].rect == src[3].rect and got[3].rotation == 90
    assert np.abs(gray(got[3]) - gray(src[3])).mean() < 4, "replaced page must look like the scan, same way up"
    d = pymupdf.open(str(ja))
    d[0].delete_link(d[0].get_links()[0])
    d.saveIncr()
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "links or page label differ")


@case("O9 an output name that would overwrite the input is refused")
def o_overwrite(root):
    edit_json(root / "specs/project.json", lambda d: d.update(publish_dir=".", out_ja="source-scan.pdf"))
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 2, "would overwrite the source file")
    assert (root / "source-scan.pdf").exists()


@case("O10 an input in a directory that the pipeline clears is refused and survives")
def o_scratch(root):
    source = (root / "source-scan.pdf").read_bytes()
    for d in ("out/staging", "out/failed-unverified/deeper"):
        f = root / d / "in.pdf"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(source)
        for path in (f"{d}/in.pdf", str(f)):
            edit_json(root / "specs/project.json", lambda p: p["source"].update(file=path))
            rc, out = py(root, "render.py")
            expect_fail(rc, out, 2, "which a build deletes")
            assert f.read_bytes() == source
    page = root / "src/p-000.png"
    before = page.read_bytes()
    rc, out = py(root, "extract.py", "src/p-000.png")
    expect_fail(rc, out, 2, "move it elsewhere")
    assert page.read_bytes() == before


@case("P3 extract: native pixels for plain scans, rendering for rotated or annotated pages")
def p_extract(root):
    scan = pymupdf.open()
    for i in range(3):
        page = scan.new_page()
        page.insert_image(page.rect, filename=str(root / "src/p-000.png"), keep_proportion=False)
        if i == 1:
            page.set_rotation(90)
        elif i == 2:
            page.insert_text((60, 400), "typed over the scan")
    work = root.parent / "extract"
    work.mkdir(exist_ok=True)
    scan.save(str(work / "scan.pdf"))
    rc, out = py(work, "extract.py", "scan.pdf")
    assert rc == 0, out[-2000:]
    want = pymupdf.Pixmap(str(root / "src/p-000.png"))
    got = [pymupdf.Pixmap(str(work / f"src/p-{i:03d}.png")) for i in range(3)]
    assert got[0].samples == want.samples, "plain scan page must keep its exact pixels"
    assert got[1].width > got[1].height, "page rotation must be applied"
    assert "page 2" in out and out.count("rendered at 300 dpi") == 2, out


@case("P4 ocr: drafts locate the printed Japanese")
def p_ocr(root):
    rc, out = py(root, "ocr.py", "1")
    assert rc == 0, out[-2000:]
    d = json.loads((root / "specs/draft/s01.json").read_text())
    spec = json.loads((root / "specs/s01.json").read_text())
    box = next(b["bbox"] for b in spec["blocks"] if b["id"] == "p2")
    hits = [ln for ln in d["sparse_psm11"] if "説明書" in ln["text"]]
    assert hits, d["sparse_psm11"]
    x0, y0, x1, y1 = hits[0]["bbox"]
    # the spec box is wider than the ink: it includes the blank half of the final 。
    assert box[0] - 10 <= x0 and box[1] - 10 <= y0 and x1 <= box[2] + 10 and y1 <= box[3] + 10, (hits, box)
    assert x1 - x0 >= 0.9 * (box[2] - box[0]), (hits, box)
    assert any("説明書" in ln for b in d["blocks"] for ln in b["ocr"]), d["blocks"]


# ---- blind second read, on copies of the passing printed-TOC project
def edit_read(root, n, fn, packet=1):
    edit_json(root / f"review/s{n:02d}/packet-{packet}/read.json", fn)


@case("R1 packets hold no spec text; a page without a blind read is not published")
def r_unread(root):
    shutil.rmtree(root / "review")
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 1, "no blind read of the current image")
    assert not any(p.exists() for p in published(root))
    rc, out = py(root, "review.py", "prepare")
    assert rc == 0, out
    files = [f for f in (root / "review").rglob("*") if f.is_file() and f.suffix != ".png"]
    assert {f.name for f in files} == {"request.json", "INSTRUCTIONS.md"}, files
    text = "".join(f.read_text() for f in files)
    assert "はじめに" not in text and "お手入れ" not in text and "Care" not in text
    packet = root / "review/s01/packet-1"
    assert all((packet / f).exists() for f in ("c01.png", "c04.png", "sheet-1.png", "page.png"))


@case("R2 disagreement in wording blocks until it is resolved with a reason")
def r_wording(root):
    edit_read(root, 1, lambda d: d["crops"].update(c04=["使用前に説朋書をよく読んでください。"]))
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "review s01 p2: unresolved disagreement")
    rc, out = py(root, "review.py", "resolve", "1", "p2", "the crop shows 明 with the 日 radical")
    assert rc == 0, out
    rc, out = py(root, "verify.py")
    assert rc == 0, out[-1500:]
    # a resolution covers only the text it was made for
    edit_json(root / "specs/s01.json", lambda d: d["blocks"][3].update(ja=["使用前に説明書を良く読んでください。"]))
    rc, out = py(root, "review.py", "compare", "1")
    expect_fail(rc, out, 1, "s01 p2 [unresolved]")


@case("R3 disagreement in a negation needs a second blind read that agrees, not only a reason")
def r_critical(root):
    edit_read(root, 2, lambda d: d["crops"].update(c02=["水洗いはしてください。"]))
    rc, out = py(root, "review.py", "resolve", "2", "p3", "I am sure")
    expect_fail(rc, out, 2, "cannot be resolved with a reason")
    rc, out = py(root, "review.py", "prepare")
    assert rc == 0 and out.split() == [str((root / "review/s02/packet-2").resolve())], out
    request = json.loads((root / "review/s02/packet-2/request.json").read_text())
    assert list(request["crops"]) == ["c01"] and request["page"] is None, request
    (root / "review/s02/packet-2/read.json").write_text(json.dumps(
        {"reader": "second", "crops": {"c01": ["水洗いはしないで", "ください。"]}}))
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "review s02 p3: unresolved disagreement")
    rc, out = py(root, "review.py", "resolve", "2", "p3", "しないで is clearly printed")
    assert rc == 0, out
    rc, out = py(root, "verify.py")
    assert rc == 0, out[-1500:]


@case("R4 a moved box or a changed page image voids the blind read")
def r_stale(root):
    spec = (root / "specs/s02.json").read_text()
    edit_json(root / "specs/s02.json", lambda d: d["blocks"][1]["bbox"].__setitem__(2, d["blocks"][1]["bbox"][2] + 4))
    rc, out = py(root, "review.py", "compare", "2")
    expect_fail(rc, out, 1, "s02 p3 [unread]")
    assert "s02 h3" not in out, "blocks that did not move keep their read"
    (root / "specs/s02.json").write_text(spec)
    im = pymupdf.Pixmap(str(root / "clean/s02.png"))
    im.set_pixel(5, 5, (0, 0, 0))
    im.save(str(root / "clean/s02.png"))
    rc, out = py(root, "review.py", "compare", "2")
    expect_fail(rc, out, 1, "s02 h3 [unread]")


@case("R5 the reader's page answers are checked: contents page, page number, text outside boxes")
def r_page(root):
    edit_read(root, 1, lambda d: d["page"].update(contents_page=True, printed_page="7", outside_boxes=["注意"]))
    rc, out = py(root, "verify.py")
    for field in ("contents_page", "printed_page", "outside_boxes"):
        expect_fail(rc, out, 1, f"review s01 page:{field}")


@case("R6 malformed read is a failure, not a pass")
def r_malformed(root):
    edit_read(root, 1, lambda d: d["crops"].pop("c01"))
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "is not a valid read")


@case("R7 comparison rules: what is equal, what a reason can settle, what needs another read")
def r_rules():
    for a, b in (("サイズ60×90cm", "サイズ６０x９０ｃｍ"), ("60cm×90cm", "60㎝x90㎝"), ("1 ～ 3 か月", "1〜3か月"), ("（注）", "(注)")):
        assert review.norm_read(a) == review.norm_read(b), (a, b)
    for a, b in (("説明書", "説朋書"), ("良く読む", "よく読む")):
        assert review.norm_read(a) != review.norm_read(b) and review.critical(a) == review.critical(b), (a, b)
    for a, b in (("15kg以下", "16kg以下"), ("15kg以下", "15kg以上"), ("1.5m", "15m"), ("AB-12", "AB-1Z"),
                 ("使用しないこと", "使用すること"), ("ココネル", "コネル"), ("三か月", "二か月"), ("-5℃", "5℃"),
                 ("AB-1X2", "AB-1×2"), ("AB-1X2", "AB-1x2"), ("AB1X2m", "AB1×2m"), ("1X2", "1×2"),
                 ("60x90cm", "60x80cm")):
        assert review.critical(a) != review.critical(b), (a, b)


@case("M1 model check: newer version, higher line, missing model, role alias; older and text-only ignored")
def m_models():
    agent = '---\nname: r\nmodel:\n  - "openai-codex/gpt-6.3-astra:high"\n  - "anthropic/claude-opus-5-6:high"\ntools: [read]\n---\n'
    pins = models.pinned(agent)
    assert pins == ["openai-codex/gpt-6.3-astra", "anthropic/claude-opus-5-6"], pins
    assert models.pinned('---\nmodel: "@TopSOTA"\n---\n') == ["@TopSOTA"]

    def catalog(*ids, inputs=("text", "image")):
        return [{"provider": i.split("/")[0], "id": i.split("/")[1], "input": inputs} for i in ids]
    now = catalog(*pins, "openai-codex/gpt-6.2-sol", "openai-codex/gpt-6-astra", "anthropic/claude-opus-4-5-20251101",
                  "anthropic/claude-mythos-5-2")
    assert models.warnings(pins, now) == []
    assert models.warnings(pins, now + catalog("anthropic/claude-opus-7", inputs=("text",))) == []
    out = models.warnings(pins, now + catalog("anthropic/claude-opus-5-10", "anthropic/claude-opus-5-7"))
    assert len(out) == 1 and out[0].endswith("newer version is available: anthropic/claude-opus-5-10"), out
    out = models.warnings(pins, now + catalog("openai-codex/gpt-7-sol"))
    assert len(out) == 1 and "higher version" in out[0] and "gpt-7-sol" in out[0], out
    assert "not among" in models.warnings(pins[:1], now[1:])[0]
    assert "cannot be checked" in models.warnings(["@TopSOTA"], now)[0]


@case("M2 a broken agent file or model list skips the check; review prepare still succeeds")
def m_broken(root):
    home, bindir = root / "agent-home", root / "fakeomp"
    agent = home / "agents/blind-reader.md"
    agent.parent.mkdir(parents=True)
    bindir.mkdir()
    omp = bindir / "omp"
    env = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "PI_CODING_AGENT_DIR": str(home)}
    good_agent = b'---\nmodel: "anthropic/claude-opus-5-5:high"\n---\n'
    good_list = '{"models": [{"provider": "anthropic", "id": "claude-opus-5-6", "input": ["image"]}]}'

    def prepare(content, listing):
        omp.write_text(f"#!/bin/sh\ncat <<'E'\n{listing}\nE\n")
        omp.chmod(0o755)
        if content is None:
            agent.unlink()
            agent.mkdir()  # exists but cannot be read as a file
        else:
            agent.write_bytes(content)
        rc, out = py(root, "doctrans.py", "review", "prepare", env=env)
        assert rc == 0 and "Traceback" not in out, out[-1500:]
        return out
    assert "MODEL WARNING" in prepare(good_agent, good_list)
    for content, listing in ((b"no frontmatter", good_list), (b"", good_list), (b"---\nname: x\n---\n", good_list),
                             (b"\xff\xfe", good_list), (good_agent, "not json"), (good_agent, '{"models": [{}]}'),
                             (good_agent, "[]"), (None, good_list)):
        assert "MODEL CHECK SKIPPED" in prepare(content, listing), (content, listing)


# ---- negative cases on copies of the passing printed-TOC project (which already has a published pair)
@case("N1 NO FIT block -> build exit 2, stale published pair removed, nothing published")
def n_nofit(root):
    edit_json(root / "specs/s01.json", lambda d: d["blocks"][1].update(
        en="This product is a test item for household use. " * 20, place=d["blocks"][1]["bbox"]))
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 2, "NO FIT")
    assert not any(p.exists() for p in published(root)), "published pair must not survive a failed build"


@case("N2 Japanese block without English (no keep) -> QA exit 1, not published")
def n_missing_en(root):
    edit_json(root / "specs/s01.json", lambda d: d["blocks"][1].pop("en"))
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 1, "Japanese without English")
    assert not any(p.exists() for p in published(root))
    assert (root / "out/failed-unverified").exists()


@case("N3 text on page with no spec block -> uncovered Japanese (OCR coverage) + residual Japanese")
def n_uncovered(root):
    edit_json(root / "specs/s01.json", lambda d: d["blocks"].pop(3))
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 1, "uncovered Japanese text")
    assert "residual Japanese in English page" in out, out[-1500:]


@case("N4 Japanese text layer differs from verified transcription -> verify exit 1")
def n_ja_mismatch(root):
    edit_json(root / "specs/s02.json", lambda d: d["blocks"][1].update(ja=["水洗いをしてください。"]))
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "text layer != spec transcription")


@case("N5 configured search term absent -> verify exit 1")
def n_term(root):
    edit_json(root / "specs/project.json", lambda d: d["search_terms_ja"].append("存在しない語"))
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "search term '存在しない語' not found")


def fake_tesseract(root, body):
    d = root / "fakebin"
    d.mkdir(exist_ok=True)
    f = d / "tesseract"
    f.write_text("#!/bin/sh\n" + body + "\n")
    f.chmod(0o755)
    return {"PATH": f"{d}{os.pathsep}{os.environ['PATH']}"}


@case("N6a OCR language data without jpn -> verify exit 1")
def n_ocr_nolang(root):
    empty = root / "empty-tessdata"
    empty.mkdir()
    # tesseract ignores a non-existent TESSDATA_PREFIX and silently falls back; an existing dir is honoured
    rc, out = py(root, "verify.py", env={"TESSDATA_PREFIX": str(empty)})
    expect_fail(rc, out, 1, "OCR failed")


@case("N6b tesseract crashes during OCR -> verify exit 1 (not treated as clean)")
def n_ocr_crash(root):
    env = fake_tesseract(root, 'case "$1" in --list-langs) echo jpn; exit 0;; *) echo boom >&2; exit 3;; esac')
    rc, out = py(root, "verify.py", env=env)
    expect_fail(rc, out, 1, "OCR failed (")


@case("N6c tesseract exits 0 with empty output -> verify exit 1 (not treated as clean)")
def n_ocr_empty(root):
    env = fake_tesseract(root, 'case "$1" in --list-langs) echo jpn; exit 0;; *) exit 0;; esac')
    rc, out = py(root, "verify.py", env=env)
    expect_fail(rc, out, 1, "OCR failed (")


@case("N7 page marked blank but has content -> verify exit 1")
def n_blank(root):
    edit_json(root / "specs/s02.json", lambda d: d.update(blank=True, note="claimed blank", blocks=[]))
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "marked blank but page has ink")


@case("N8 illegible 〓 not carried into English -> verify exit 1")
def n_illegible(root):
    edit_json(root / "specs/s02.json", lambda d: d["blocks"][1].update(ja=["水洗いは〓〓〓でください。"]))
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "lacks '[illegible in source]'")


@case("N9 English bookmark removed -> verify exit 1")
def n_outline(root):
    en = published(root)[1]
    d = pymupdf.open(str(en))
    d.set_toc(d.get_toc()[:-1])
    d.saveIncr()
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "en: outline differs")


@case("N10 TOC link removed from Japanese PDF -> verify exit 1")
def n_link(root):
    ja = published(root)[0]
    d = pymupdf.open(str(ja))
    d[1].delete_link(d[1].get_links()[0])
    d.saveIncr()
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "navigation links, expected 3")


@case("N11 source file changed (sha256 mismatch) -> verify exit 1")
def n_hash(root):
    with open(root / "source-scan.pdf", "ab") as f:
        f.write(b"\n%tampered\n")
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "source sha256 mismatch")


@case("N12 one output missing -> verify exit 1")
def n_missing_pdf(root):
    published(root)[0].unlink()
    rc, out = py(root, "verify.py")
    expect_fail(rc, out, 1, "ja PDF missing")


@case("N13a Japanese left visible (erase:false) without 'keep' reason -> QA exit 1, not published")
def n_visible(root):
    edit_json(root / "specs/s02.json", lambda d: d["blocks"][1].update(erase=False))
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 1, "Japanese left visible (erase:false)")
    assert not any(p.exists() for p in published(root))


@case("N13b wrong erase rect leaves Japanese in the English page -> OCR residual check, not published")
def n_residual(root):
    def f(d):
        b = d["blocks"][1]
        b["erase"] = [[5, 5, 15, 15]]                       # erases nothing useful
        b["place"] = [b["place"][0], b["place"][1] + 120, b["place"][2], b["place"][3] + 120]
    edit_json(root / "specs/s02.json", f)
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 1, "residual Japanese in English page")
    assert not any(p.exists() for p in published(root))


@case("N15 6 pages and no contents: mode 'none' needs a reason")
def n_long_none(root):
    edit_json(root / "specs/project.json", lambda d: d.update(toc={"mode": "none"}))
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 2, "needs a toc.reason")


@case("N14 missing page spec -> build exit 2")
def n_missing_spec(root):
    (root / "specs/s02.json").unlink()
    rc, out = py(root, "render.py")
    expect_fail(rc, out, 2, "spec for source page 2 missing")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep")
    a = ap.parse_args()
    base = Path(a.keep) if a.keep else Path(tempfile.mkdtemp(prefix="doctrans-tests-"))
    base.mkdir(parents=True, exist_ok=True)
    src = make_project(base / "source", "source")
    p_source(src)
    gen = make_project(base / "generated", "generated")
    p_generated(gen)
    p_extract(src)
    p_ocr(gen)
    p_none(make_project(base / "none", "none"))
    p_two_pages(make_project(base / "source2", "source2"))
    digital = make_project(base / "digital", "none", "digital")
    for fn in (o_digital_wrong, o_changed, o_all, o_overwrite, o_scratch):
        root = base / fn.__name__
        shutil.rmtree(root, ignore_errors=True)
        shutil.copytree(digital, root)
        fn(root)
    o_digital(digital)
    o_ocr(make_project(base / "ocr", "none", "ocr"))
    o_bad_ocr(make_project(base / "bad_ocr", "none", "bad_ocr"))
    o_bad_digital(make_project(base / "bad_digital", "none", "bad_digital"))
    o_mixed(make_project(base / "mixed", "none", "mixed"))
    n_long_none(gen)
    r_rules()
    m_models()
    if RESULTS[0][1] == "PASS":
        for fn in (n_nofit, n_missing_en, n_uncovered, n_ja_mismatch, n_term, n_ocr_nolang, n_ocr_crash,
                   n_ocr_empty, n_blank, n_illegible, n_outline, n_link, n_hash, n_missing_pdf, n_visible, n_residual,
                   n_missing_spec, r_unread, r_wording, r_critical, r_stale, r_page, r_malformed, m_broken):
            root = base / fn.__name__
            shutil.rmtree(root, ignore_errors=True)
            shutil.copytree(src, root, symlinks=True)
            fn(root)
    else:
        RESULTS.append(("negative cases", "SKIP", "", "P1 failed"))
    width = max(len(r[0]) for r in RESULTS)
    for name, st, t, msg in RESULTS:
        print(f"{st:4}  {name:<{width}}  {t}")
        if msg:
            print("      " + msg.replace("\n", "\n      "))
    bad = [r for r in RESULTS if r[1] != "PASS"]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} passed")
    if not a.keep:
        shutil.rmtree(base, ignore_errors=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
