#!/usr/bin/env python3
"""Markdown → PDF（reportlab Platypus；繁中用內建 CID 字型 MSung-Light）。"""

from __future__ import annotations

import re
import sys
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

FONT = "CJK"
pdfmetrics.registerFont(TTFont(FONT, "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"))
# 讓 <b>/<i> 安全回退到同一字型（CID 無粗斜體變體）
pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=FONT, italic=FONT, boldItalic=FONT)

S_TITLE = ParagraphStyle("t", fontName=FONT, fontSize=16, leading=22, spaceAfter=10,
                         textColor=colors.HexColor("#1a1a2e"))
S_H1 = ParagraphStyle("h1", fontName=FONT, fontSize=13, leading=18, spaceBefore=14,
                      spaceAfter=6, textColor=colors.HexColor("#8B6914"))
S_H2 = ParagraphStyle("h2", fontName=FONT, fontSize=11.5, leading=16, spaceBefore=10, spaceAfter=4)
S_BODY = ParagraphStyle("b", fontName=FONT, fontSize=10, leading=16, spaceAfter=6)
S_QUOTE = ParagraphStyle("q", fontName=FONT, fontSize=9.5, leading=14.5, leftIndent=10,
                         spaceAfter=6, textColor=colors.HexColor("#444444"))
S_CELL = ParagraphStyle("c", fontName=FONT, fontSize=8.5, leading=12.5)
S_CELL_H = ParagraphStyle("ch", fontName=FONT, fontSize=8.5, leading=12.5,
                          textColor=colors.HexColor("#1a1a2e"))


def _fmt(text: str) -> str:
    """escape 後把 **粗體** 轉 <b>，並以色彩補強（CID 無真粗體）。"""
    text = escape(text.replace("`", ""))
    return re.sub(r"\*\*(.+?)\*\*", r'<b><font color="#7a3b06">\1</font></b>', text)


def _table(rows: list[list[str]], avail: float) -> Table:
    if len(rows) >= 2 and re.match(r"^:?-+:?$", rows[1][0].replace(" ", "") or "-"):
        rows = [rows[0]] + rows[2:]
    ncols = len(rows[0])
    data = []
    for i, row in enumerate(rows):
        style = S_CELL_H if i == 0 else S_CELL
        data.append([Paragraph(_fmt(c.strip()), style) for c in (row + [""] * ncols)[:ncols]])
    t = Table(data, colWidths=[avail / ncols] * ncols, repeatRows=1)
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0ede4")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return t


def convert(src: str, dst: str) -> None:
    doc = SimpleDocTemplate(dst, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm, title="台積電法說會專題報告")
    avail = A4[0] - 36 * mm
    story = []
    tbl: list[list[str]] = []
    with open(src, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    for raw in lines:
        s = raw.strip()
        if s.startswith("|"):
            tbl.append(s.strip("|").split("|"))
            continue
        if tbl:
            story.append(_table(tbl, avail))
            story.append(Spacer(1, 6))
            tbl = []
        if not s:
            continue
        if s == "---":
            story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cccccc"),
                                    spaceBefore=4, spaceAfter=8))
        elif s.startswith("# "):
            story.append(Paragraph(_fmt(s[2:]), S_TITLE))
        elif s.startswith("## "):
            story.append(Paragraph(_fmt(s[3:]), S_H1))
        elif s.startswith("### "):
            story.append(Paragraph(_fmt(s[4:]), S_H2))
        elif s.startswith("> "):
            story.append(Paragraph(_fmt(s[2:]), S_QUOTE))
        else:
            story.append(Paragraph(_fmt(s), S_BODY))
    if tbl:
        story.append(_table(tbl, avail))

    def _footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(colors.HexColor("#888888"))
        canvas.drawCentredString(A4[0] / 2, 9 * mm,
                                 f"內部參閱｜限定讀者 · 第 {canvas.getPageNumber()} 頁")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    print(f"OK: {dst}")


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2])
