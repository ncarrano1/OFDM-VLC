#!/usr/bin/env python3
"""Build docs/user_guide.pdf from the Markdown chapters in docs/user_guide/.

  python3 docs/user_guide/build_guide.py            # -> docs/user_guide.pdf (needs Google Chrome)
  python3 docs/user_guide/build_guide.py --html     # only write docs/user_guide/guide.html

Pipeline: chapters/*.md (in name order) -> python-markdown (tables, fenced code, attr lists, raw HTML/SVG)
-> one HTML file with a cover and a table of contents -> headless Chrome "print to PDF".
Figures come from make_figures.py, tools/fec_explorer.py and GUI screenshots (see README in this folder).
"""
from __future__ import annotations

import argparse
import datetime
import html
import re
import subprocess
import sys
from pathlib import Path

import markdown

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT_PDF = ROOT / "docs" / "user_guide.pdf"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def build_html() -> Path:
    chapters = sorted((HERE / "chapters").glob("*.md"))
    md = markdown.Markdown(extensions=["tables", "fenced_code", "attr_list", "md_in_html", "sane_lists"])
    body_parts = []
    toc = []
    for ch in chapters:
        text = ch.read_text()
        part = md.reset().convert(text)
        # give every h1/h2 an id and collect the table of contents
        def anchor(m):
            level, inner = m.group(1), m.group(2)
            plain = re.sub(r"<[^>]+>", "", inner)
            sid = slug(plain)
            if level == "1":
                toc.append((plain, sid, []))
            elif level == "2" and toc:
                toc[-1][2].append((plain, sid))
            return f'<h{level} id="{sid}">{inner}</h{level}>'
        part = re.sub(r"<h([12])>(.*?)</h\1>", anchor, part)
        body_parts.append(part)

    toc_html = ['<section class="toc"><h1 style="border:none">Contents</h1><ul>']
    for title, sid, subs in toc:
        toc_html.append(f'<li><a href="#{sid}">{html.escape(title)}</a>')
        if subs:
            toc_html.append("<ul>" + "".join(f'<li><a href="#{s}">{html.escape(t)}</a></li>' for t, s in subs) + "</ul>")
        toc_html.append("</li>")
    toc_html.append("</ul></section>")

    today = datetime.date.today().strftime("%d %B %Y").lstrip("0")
    cover = f"""
<section class="cover">
  <div>
    <div class="kicker">ofdm_vlc rev A &middot; user guide</div>
    <h1 class="title">OFDM-VLC</h1>
    <div class="subtitle">A USB 2.0 light SDR: video, audio, photos and text over red LEDs, with live BER,
    constellations and a lab for error-correcting codes</div>
  </div>
  <img src="../layout/board_3d.png" alt="ofdm_vlc board render">
  <div class="meta">Firmware 1.0 &middot; host software 1.0 &middot; built {today}<br>
  Hardware, firmware and software: github.com/ncarrano1/OFDM-VLC</div>
</section>"""
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>OFDM-VLC user guide</title>
<link rel="stylesheet" href="style.css"></head>
<body>{cover}{''.join(toc_html)}{''.join(body_parts)}</body></html>"""
    out = HERE / "guide.html"
    out.write_text(doc)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", action="store_true", help="write guide.html only")
    args = ap.parse_args()
    page = build_html()
    print("wrote", page)
    if args.html:
        return 0
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--generate-pdf-document-outline",
           "--virtual-time-budget=5000", f"--print-to-pdf={OUT_PDF}", page.as_uri()]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("wrote", OUT_PDF, f"({OUT_PDF.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
