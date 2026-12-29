"""Navigation + metadata for one built document, then save. Called by render.py full builds only.

- source TOC mode: link every printed TOC row (row_px from toc_build.py) to its destination heading.
- mode none (short documents): no navigation page, links or bookmarks.
- generated mode (no printed TOC, more than 5 pages): insert clearly labelled navigation page(s) listing the visually
  verified headings (spec blocks with "heading": level), each line a link. Nothing is added to the
  scanned pages themselves.
- outline bookmarks, page labels (from spec "label"/"printed_page"), /Lang, metadata with source file,
  SHA-256 and revision.
"""
import pymupdf

from common import Layout, NAV_PER_PAGE, font_archive

ARCH = font_archive()
CSS = """
@font-face {font-family: NS; src: url(NotoSans-Regular.ttf);}
@font-face {font-family: NS; src: url(NotoSans-Bold.ttf); font-weight: bold;}
@font-face {font-family: CJ; src: url(cjk.ttf);}
* {margin: 0; padding: 0;}
"""


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def add_nav_pages(doc, lay, lang):
    fam = "CJ" if lang == "ja" else "NS"
    L = lay.labels
    labels = lay.labels_list()
    for k in range(lay.n_nav):
        page = doc.new_page(pno=lay.nav_index(k), width=595.28, height=841.89)
        page.insert_htmlbox(pymupdf.Rect(48, 40, 548, 100),
                            f'<div style="font-family:{fam};font-size:14pt;font-weight:bold">{_esc(L["nav"][lang])}</div>'
                            f'<div style="font-family:{fam};font-size:9pt;color:#444">{_esc(L["nav_note"][lang])}</div>',
                            css=CSS, archive=ARCH)
        for jj, e in enumerate(lay.entries[k * NAV_PER_PAGE:(k + 1) * NAV_PER_PAGE]):
            r = lay.nav_line_rect(jj)
            indent = 18 * (e["level"] - 1)
            label = labels[lay.out_index(e["src"])]
            page.insert_htmlbox(pymupdf.Rect(r.x0 + indent, r.y0 + 2, r.x1 - 50, r.y1),
                                f'<div style="font-family:{fam};font-size:10.5pt">{_esc(e[lang])}</div>',
                                css=CSS, archive=ARCH)
            page.insert_htmlbox(pymupdf.Rect(r.x1 - 48, r.y0 + 2, r.x1, r.y1),
                                f'<div style="font-family:NS;font-size:10.5pt;text-align:right">{_esc(label)}</div>',
                                css=CSS, archive=ARCH)


def finish(doc, lang, out_path, proj):
    lay = Layout(proj)
    if lay.n_nav:
        add_nav_pages(doc, lay, lang)
    assert len(doc) == lay.total_pages, (len(doc), lay.total_pages)
    for pidx, rect, dest, y, e in lay.expected_links():
        doc[pidx].insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": dest,
                               "to": pymupdf.Point(0, y), "zoom": 0})
    outline = lay.expected_outline(lang)
    doc.set_toc([[lvl, title, page, {"kind": pymupdf.LINK_GOTO, "page": page - 1, "to": pymupdf.Point(0, y), "zoom": 0}]
                 for lvl, title, page, y in outline])
    doc.set_page_labels([{"startpage": i, "prefix": lab, "style": "", "firstpagenum": 1}
                         for i, lab in enumerate(lay.labels_list())])
    src = proj["source"]
    doc.set_metadata({
        "title": proj["title_ja"] if lang == "ja" else proj["title_en"],
        "subject": ("Cleaned and deskewed scan with searchable Japanese text layer" if lang == "ja" else
                    "English translation set in place of the Japanese text of the scanned document"),
        "author": proj.get("author", ""),
        "keywords": f"source={src['file']}; sha256={src['sha256']}; revision={src['revision']}",
        "creator": "document-translation", "producer": "PyMuPDF"})
    doc.xref_set_key(doc.pdf_catalog(), "Lang", pymupdf.get_pdf_str("ja-JP" if lang == "ja" else "en-US"))
    if outline:
        doc.xref_set_key(doc.pdf_catalog(), "PageMode", "/UseOutlines")
    doc.subset_fonts()
    doc.save(str(out_path), garbage=4, deflate=True)
    for e in lay.entries:
        if not e["y_found"]:
            print(lang, "note: TOC row heading not matched on target page, link goes to page top:", e["ja"])
