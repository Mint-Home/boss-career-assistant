#!/usr/bin/env python3
"""Render the fixed five-section resume as a one-page A4 PDF and PNG."""
from __future__ import annotations

import argparse
import html
import json
import os
from pathlib import Path
import re
import sys

import pypdfium2 as pdfium
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = HexColor("#14141c")
SUB = HexColor("#4a4a56")
FAINT = HexColor("#8a8a96")
ACCENT = HexColor("#00a8b5")
ACCENT_DARK = HexColor("#0a7d88")
LINE = HexColor("#d6dae0")
CHIP = HexColor("#eef4f5")
CHIP_LINE = HexColor("#cfe3e6")
PAGE_WIDTH, PAGE_HEIGHT = A4
LEFT = RIGHT = 13 * mm
TOP, BOTTOM = 11 * mm, 10 * mm
CONTENT_WIDTH = PAGE_WIDTH - LEFT - RIGHT
FONT = "DaimonCJK"
FONT_BOLD = "DaimonCJK-Bold"
MONO = "DaimonCJK"


def register_fonts():
    global MONO
    regular = os.environ.get("DAIMON_CJK_FONT_REGULAR")
    bold = os.environ.get("DAIMON_CJK_FONT_BOLD")
    if not regular or not bold:
        raise RuntimeError("Daimon managed CJK fonts are unavailable; run kimi-daimon runtime repair")
    pdfmetrics.registerFont(TTFont(FONT, regular))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, bold))
    pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=FONT_BOLD, italic=FONT, boldItalic=FONT_BOLD)
    mono = Path("C:/Windows/Fonts/consola.ttf")
    if mono.is_file():
        pdfmetrics.registerFont(TTFont("ResumeMono", str(mono)))
        MONO = "ResumeMono"


def style(name, size, leading=None, color=SUB, bold=False, alignment=TA_LEFT, **kwargs):
    return ParagraphStyle(
        name,
        fontName=FONT_BOLD if bold else FONT,
        fontSize=size,
        leading=leading or size * 1.4,
        textColor=color,
        alignment=alignment,
        spaceBefore=0,
        spaceAfter=0,
        allowWidows=0,
        allowOrphans=0,
        **kwargs,
    )


class SectionTitle(Flowable):
    def __init__(self, index, title):
        super().__init__()
        self.index = index
        self.title = title
        self.height = 15

    def wrap(self, available_width, available_height):
        self.width = available_width
        return available_width, self.height

    def draw(self):
        canvas = self.canv
        canvas.saveState()
        canvas.setFillColor(INK)
        canvas.rect(0, 4, 21, 10, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont(MONO, 8)
        canvas.drawCentredString(10.5, 6.2, f"{self.index:02d}")
        canvas.setFillColor(INK)
        canvas.setFont(FONT_BOLD, 10.5)
        canvas.drawString(28, 5.2, self.title)
        title_width = pdfmetrics.stringWidth(self.title, FONT_BOLD, 10.5)
        line_start = 28 + title_width + 6
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(line_start, 8, self.width, 8)
        canvas.setFillColor(ACCENT)
        canvas.rect(self.width - 3, 6.5, 3, 3, stroke=0, fill=1)
        canvas.restoreState()


class HeaderRule(Flowable):
    def wrap(self, available_width, available_height):
        self.width = available_width
        return available_width, 8

    def draw(self):
        self.canv.saveState()
        self.canv.setStrokeColor(INK)
        self.canv.setLineWidth(1.6)
        self.canv.line(0, 6, self.width, 6)
        self.canv.setStrokeColor(ACCENT)
        self.canv.line(0, 6, 52, 6)
        self.canv.restoreState()


class Chips(Flowable):
    def __init__(self, tags, dark_text=False, font_size=6.4):
        super().__init__()
        self.tags = [str(tag) for tag in tags]
        self.dark_text = dark_text
        self.font_size = font_size

    @staticmethod
    def font_for(tag):
        # Consolas has no CJK glyphs; Chinese role/soft-skill tags must use the CJK font.
        return MONO if tag.isascii() else FONT

    def wrap(self, available_width, available_height):
        self.width = available_width
        self.rows = []
        row = []
        used = 0
        for tag in self.tags:
            width = pdfmetrics.stringWidth(tag, self.font_for(tag), self.font_size) + 9
            if row and used + width > available_width:
                self.rows.append(row)
                row, used = [], 0
            row.append((tag, width))
            used += width + 3
        if row:
            self.rows.append(row)
        self.height = max(1, len(self.rows)) * 10
        return available_width, self.height

    def draw(self):
        canvas = self.canv
        canvas.saveState()
        for row_index, row in enumerate(self.rows):
            x = 0
            y = self.height - (row_index + 1) * 10 + 1
            for tag, width in row:
                canvas.setFillColor(CHIP)
                canvas.setStrokeColor(CHIP_LINE)
                canvas.setLineWidth(0.5)
                canvas.rect(x, y, width - 3, 8, stroke=1, fill=1)
                canvas.setFillColor(INK if self.dark_text else ACCENT_DARK)
                canvas.setFont(self.font_for(tag), self.font_size)
                canvas.drawString(x + 4, y + 2, tag)
                x += width
        canvas.restoreState()


def paragraph(text, paragraph_style):
    return Paragraph(str(text), paragraph_style)


def bullet(text, size=8.1):
    bullet_style = style(
        "bullet", size, size * 1.4, SUB, leftIndent=8, firstLineIndent=-8,
    )
    # Noto Sans SC does not contain U+25B8; use a filled bullet to avoid tofu boxes.
    return paragraph(f'<font color="#00a8b5">•</font> {text}', bullet_style)


def ruled_block(rows, row_kinds=None, muted=False):
    table = Table([[row] for row in rows], colWidths=[CONTENT_WIDTH], hAlign="LEFT")
    commands = [
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBEFORE", (0, 0), (0, -1), 1.5, LINE if muted else INK),
    ]
    if not muted:
        commands.append(("LINEBEFORE", (0, 0), (0, 0), 1.5, ACCENT))
    table.setStyle(TableStyle(commands))
    return table


def project_block(project):
    head_style = style("project-name", 8.8, 10.6, INK, bold=True)
    date_style = style("project-date", 7, 8.6, FAINT)
    date_style.fontName = MONO
    date_style.alignment = TA_RIGHT
    inner_width = CONTENT_WIDTH - 8
    heading = Table(
        [[paragraph(project["name"], head_style), paragraph(project["date"], date_style)]],
        colWidths=[inner_width - 76, 76],
    )
    heading.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
    ]))
    rows = [heading]
    if project.get("tags"):
        rows.append(Chips(project["tags"]))
    rows.extend(bullet(item) for item in project["items"])
    return ruled_block(rows)


def other_projects_block(projects):
    title = paragraph("<b>其他项目</b>", style("other-title", 7.8, 11.3, SUB))
    entries = [f'<b>{html.escape(project["name"])}</b>（{html.escape(project["meta"])}）：{project["description"]}' for project in projects]
    body = paragraph('<font color="#8a8a96">　｜　</font>'.join(entries), style("other-projects", 7.7, 11.165, SUB))
    return ruled_block([title, body], muted=True)


def education_block(entries):
    gap = 14
    column_width = (CONTENT_WIDTH - gap) / 2
    cells = []
    for entry in entries:
        school = style("school", 8.2, 10.2, INK, bold=True)
        date = style("education-date", 6.8, 9, FAINT, alignment=TA_RIGHT)
        date.fontName = MONO
        head = Table(
            [[paragraph(entry["school"], school), paragraph(entry["date"], date)]],
            colWidths=[column_width * 0.68, column_width * 0.32],
        )
        head.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ]))
        cells.append([head, paragraph(entry["details"], style("education-detail", 7.9, 11.06, SUB))])
    table = Table([[cells[0], "", cells[1]]], colWidths=[column_width, gap, column_width], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return table


def columns_block(columns):
    gap = 14
    column_width = (CONTENT_WIDTH - gap) / 2
    cells = []
    for column in columns:
        flowables = [paragraph(column["title"], style("column-title", 8.2, 10.4, INK, bold=True))]
        flowables.extend(bullet(item, 7.9) for item in column["items"])
        cells.append(flowables)
    table = Table([[cells[0], "", cells[1]]], colWidths=[column_width, gap, column_width], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return table


def header_block(data):
    name = paragraph(data["name"], style("name", 21, 24, INK, bold=True))
    contacts = [paragraph(line, style("contact", 7.2, 11.88, SUB, alignment=TA_RIGHT)) for line in data["contact_lines"]]
    table = Table([[name, contacts]], colWidths=[CONTENT_WIDTH * 0.43, CONTENT_WIDTH * 0.57], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
    ]))
    return [table, HeaderRule(), Spacer(1, 7)]


def skills_block(section):
    flowables = []
    for group in section["groups"]:
        flowables.append(paragraph(group["label"], style("skill-label", 7.8, 9.5, INK, bold=True)))
        flowables.append(Chips(group["tags"], dark_text=True, font_size=6.6))
        flowables.append(Spacer(1, 4))
    if section.get("certificates"):
        certificates = re.sub(r"^证书与奖项：", "<b>证书与奖项：</b>", section["certificates"])
        flowables.append(paragraph(certificates, style("certificates", 7.8, 10.92, SUB)))
    return flowables


def build_story(data):
    story = header_block(data)
    for index, section in enumerate(data["sections"], 1):
        story.append(SectionTitle(index, section["title"]))
        story.append(Spacer(1, 5))
        kind = section["type"]
        if kind == "education":
            story.append(education_block(section["education"]))
        elif kind == "projects":
            other_projects = section.get("otherProjects") or []
            for project_index, project in enumerate(section["projects"]):
                story.append(project_block(project))
                if project_index < len(section["projects"]) - 1 or other_projects:
                    story.append(Spacer(1, 6))
            if other_projects:
                story.append(other_projects_block(other_projects))
        elif kind == "columns":
            story.append(columns_block(section["columns"]))
        elif kind == "highlights":
            story.append(ruled_block([bullet(item) for item in section["items"]]))
        elif kind == "skills":
            story.extend(skills_block(section))
        else:
            raise ValueError(f"Unsupported section type: {kind}")
        if index < len(data["sections"]):
            story.append(Spacer(1, 8))
    return story


def render_resume_pdf(data: dict, pdf_target: Path, png_target: Path | None = None):
    register_fonts()
    pdf_target = Path(pdf_target)
    pdf_target.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(pdf_target), pagesize=A4,
        leftMargin=LEFT, rightMargin=RIGHT, topMargin=TOP, bottomMargin=BOTTOM,
        title=f"{data['name']}｜{data['intent']}｜定向简历",
        author=data["name"], subject="用户固定五段式模板的单页定向简历",
        pageCompression=1,
    )
    doc.build(build_story(data))
    reader = PdfReader(str(pdf_target))
    if len(reader.pages) != 1:
        raise ValueError(f"Resume must fit one A4 page; generated {len(reader.pages)} pages")
    result = {"pdf": str(pdf_target), "pages": 1, "pdfBytes": pdf_target.stat().st_size}
    if png_target is not None:
        png_target = Path(png_target)
        png_target.parent.mkdir(parents=True, exist_ok=True)
        document = pdfium.PdfDocument(str(pdf_target))
        try:
            image = document[0].render(scale=2.2).to_pil()
            image.save(png_target, format="PNG", optimize=True)
            result.update({"png": str(png_target), "pngWidth": image.width, "pngHeight": image.height, "pngBytes": png_target.stat().st_size})
        finally:
            document.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--png", type=Path)
    args = parser.parse_args()
    data = json.loads(args.data.read_text(encoding="utf-8-sig"))
    result = render_resume_pdf(data, args.output, args.png)
    print(json.dumps({"status": "ok", **result, "next": "Run pdf.py inspect and review the rendered page"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise
