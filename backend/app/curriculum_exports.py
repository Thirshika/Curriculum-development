import base64
import binascii
import html
import os
import re
from collections import Counter
from collections.abc import Callable
from datetime import date
from io import BytesIO
from pathlib import Path

import pymupdf
from docx import Document
from docx.shared import Inches, Pt
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor


def _normalized_heading(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _curriculum_section_key(value: str) -> str | None:
    heading = _normalized_heading(value)
    if heading in {"contents", "table of contents", "cover", "cover page", "title page"}:
        return "generated_front_matter"
    if "detailed syllab" in heading or "course syllab" in heading or heading in {"syllabus", "syllabi"}:
        return "detailed_syllabi"
    if "co pso" in heading or "course outcome programme specific" in heading:
        return "co_pso_mapping"
    if "co po" in heading or "course outcome programme outcome" in heading:
        return "co_po_mapping"
    if "specific outcome" in heading or "pso" in heading:
        return "programme_specific_outcomes"
    if "educational objective" in heading or re.search(r"\bpeo\b", heading):
        return "programme_educational_objectives"
    if "programme outcome" in heading or re.search(r"\bpo\b", heading):
        return "programme_outcomes"
    if "credit distribution" in heading or "credit summary" in heading:
        return "credit_distribution"
    if "curriculum structure" in heading or "course structure" in heading or any(
        phrase in heading
        for phrase in ("semester wise", "semester structure", "semester curriculum", "semester plan", "semester schedule")
    ):
        return "semesters"
    if "overview" in heading or "introduction" in heading:
        return "programme_overview"
    return None


def _course_section_key(value: str) -> str | None:
    heading = _normalized_heading(value)
    if "objective" in heading:
        return "learning_objectives"
    if "outcome" in heading or re.search(r"\bco\b", heading):
        return "course_outcomes"
    if "unit" in heading or "syllabus" in heading or "course content" in heading:
        return "units"
    if "teach" in heading or "pedagog" in heading or "methodology" in heading:
        return "teaching_methods"
    if "assess" in heading or "evaluation" in heading:
        return "assessment_methods"
    if "resource" in heading or "reference" in heading or "textbook" in heading:
        return "learning_resources"
    if "description" in heading or "course overview" in heading:
        return "description"
    return None


def _ordered_labels(
    defaults: list[tuple[str, str]],
    sample_labels: list[str],
    key_for_label: Callable[[str], str | None],
) -> list[tuple[str, str]]:
    default_by_key = {key: label for label, key in defaults}
    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label in sample_labels:
        key = key_for_label(label)
        if key in default_by_key and key not in seen:
            ordered.append((label, key))
            seen.add(key)
    ordered.extend((label, key) for label, key in defaults if key not in seen)
    return ordered


def _sample_ordered_labels(
    defaults: list[tuple[str, str]],
    sample_labels: list[str],
    key_for_label: Callable[[str], str | None],
) -> list[tuple[str, str]]:
    if not sample_labels:
        return defaults
    default_keys = {key for _label, key in defaults}
    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label in sample_labels:
        key = key_for_label(label)
        if key == "generated_front_matter":
            continue
        if key not in default_keys:
            key = f"custom:{label}"
        normalized = key.casefold()
        if normalized not in seen:
            ordered.append((label, key))
            seen.add(normalized)
    return ordered


def _find_custom_section(content: dict, key: str) -> dict | None:
    if not key.startswith("custom:"):
        return None
    normalized_title = _normalized_heading(key.partition(":")[2])
    return next(
        (
            section
            for section in content.get("document_sections", [])
            if _normalized_heading(section.get("title", "")) == normalized_title
        ),
        None,
    )


def _find_custom_syllabus_section(course: dict, key: str) -> dict | None:
    if not key.startswith("custom:"):
        return None
    normalized_title = _normalized_heading(key.partition(":")[2])
    return next(
        (
            section
            for section in course.get("syllabus_sections", [])
            if _normalized_heading(section.get("title", "")) == normalized_title
        ),
        None,
    )


def _curriculum_lines(
    content: dict,
    sample_structure: dict | None = None,
) -> list[tuple[str, bool]]:
    sections: dict[str, list[tuple[str, bool]]] = {}

    def make_section(title: str, paragraphs: list[str]) -> list[tuple[str, bool]]:
        return [(title, True), ("", False), *[(value, False) for value in paragraphs]]

    sections["programme_overview"] = make_section(
        "Programme overview",
        [str(content["programme_overview"])],
    )
    sections["programme_educational_objectives"] = make_section(
        "Programme educational objectives",
        [f"{index}. {objective}" for index, objective in enumerate(content["programme_educational_objectives"], start=1)],
    )
    for title, key in (
        ("Programme outcomes", "programme_outcomes"),
        ("Programme-specific outcomes", "programme_specific_outcomes"),
    ):
        sections[key] = make_section(
            title,
            [f"{outcome['code']}: {outcome['statement']}" for outcome in content[key]],
        )

    syllabus_labels = sample_structure.get("syllabus_sections", []) if sample_structure else []
    syllabus_order = _ordered_labels(
        [
            ("Learning objectives", "learning_objectives"),
            ("Course outcomes", "course_outcomes"),
            ("Syllabus units", "units"),
            ("Teaching methods", "teaching_methods"),
            ("Assessment methods", "assessment_methods"),
            ("Learning resources", "learning_resources"),
        ],
        syllabus_labels,
        _course_section_key,
    )
    semester_lines: list[tuple[str, bool]] = []
    for semester in content["semesters"]:
        semester_lines.extend([(f"Semester {semester['semester_number']}: {semester['title']}", True), ("", False)])
        for course in semester["courses"]:
            semester_lines.extend([
                (f"{course['course_code']} — {course['title']} ({course['credits']} credits)", True),
                ("", False),
                (f"Category: {course['category']}", False),
            ])
            ltp_hours = [
                str(course[key]) if course.get(key) is not None else "—"
                for key in ("lecture_hours", "tutorial_hours", "practical_hours")
            ]
            semester_lines.extend([
                (f"L-T-P hours: {'-'.join(ltp_hours)}", False),
                (course["description"], False),
            ])
            if course.get("origin") == "ai_generated":
                semester_lines.append(
                    ("AI-generated proposed course — verify details before use.", False)
                )
            for label, key in syllabus_order:
                values = course[key] if key != "description" else [course["description"]]
                if key == "course_outcomes":
                    details = [f"  {item['code']}: {item['statement']}" for item in values]
                elif key == "units":
                    details = [
                        f"  Unit {item['unit_number']}: {item['title']} — {', '.join(item['topics'])}"
                        for item in values
                    ]
                else:
                    details = [f"  • {item}" for item in values]
                if details:
                    semester_lines.append((f"{label}:", False))
                    semester_lines.extend((detail, False) for detail in details)
    sections["semesters"] = [("Semester-wise curriculum", True), ("", False), *semester_lines]

    sections["credit_distribution"] = make_section(
        "Credit distribution",
        [f"Semester {row['semester_number']}: {row['credits']} credits" for row in content["credit_distribution"]],
    )
    for title, key in (("CO–PO mapping", "co_po_mapping"), ("CO–PSO mapping", "co_pso_mapping")):
        sections[key] = make_section(
            title,
            [
                f"{mapping['course_code']} {mapping['course_outcome_code']} → "
                f"{', '.join(mapping['programme_outcome_codes'])}"
                for mapping in content[key]
            ],
        )

    section_defaults = [
        ("Programme overview", "programme_overview"),
        ("Programme educational objectives", "programme_educational_objectives"),
        ("Programme outcomes", "programme_outcomes"),
        ("Programme-specific outcomes", "programme_specific_outcomes"),
        ("Semester-wise curriculum", "semesters"),
        ("Credit distribution", "credit_distribution"),
        ("CO–PO mapping", "co_po_mapping"),
        ("CO–PSO mapping", "co_pso_mapping"),
    ]
    sample_order = sample_structure.get("section_order", []) if sample_structure else []
    order = _sample_ordered_labels(section_defaults, sample_order, _curriculum_section_key)
    for section in content.get("document_sections", []):
        sections[f"custom:{section['title']}"] = make_section(
            section["title"],
            [section.get("content", ""), *section.get("items", [])],
        )
    default_labels = {key: label for label, key in section_defaults}
    lines: list[tuple[str, bool]] = []
    for label, key in order:
        section_lines = sections.get(key)
        if section_lines is None:
            custom_section = _find_custom_section(content, key)
            if custom_section is None:
                continue
            section_lines = make_section(
                label,
                [custom_section.get("content", ""), *custom_section.get("items", [])],
            )
        if key == "semesters" and label != "Semester-wise curriculum":
            section_lines = [(label, True), *section_lines[1:]]
        elif section_lines and label != default_labels[key]:
            section_lines = [(label, True), *section_lines[1:]]
        lines.extend(section_lines)
        lines.append(("", False))
    return lines


DEFAULT_CURRICULUM_TEMPLATE_STYLE = {
    "page_width": 612.0,
    "page_height": 792.0,
    "body_font": "Times New Roman",
    "body_font_size": 12.0,
    "heading_color": "1f3864",
    "accent_color": "1f6b75",
    "table_header_color": "1f3864",
    "table_total_color": "c99500",
    "rule_color": "1f6b75",
}

CURRICULUM_TEMPLATE_STYLES = {
    "classic": dict(DEFAULT_CURRICULUM_TEMPLATE_STYLE),
    "modern": {
        "page_width": 595.0,
        "page_height": 842.0,
        "body_font": "Arial",
        "body_font_size": 10.5,
        "heading_color": "16324f",
        "accent_color": "147d92",
        "table_header_color": "147d92",
        "table_total_color": "986500",
        "rule_color": "147d92",
    },
    "minimal": {
        "page_width": 595.0,
        "page_height": 842.0,
        "body_font": "Arial",
        "body_font_size": 10.5,
        "heading_color": "222222",
        "accent_color": "4b5563",
        "table_header_color": "343a40",
        "table_total_color": "475569",
        "rule_color": "9ca3af",
    },
}


def _rgb_hex(color: tuple[float, float, float]) -> str:
    scale = 255 if max(color) <= 1 else 1
    return "".join(f"{round(channel * scale):02x}" for channel in color)


def extract_curriculum_template_style(sample_pdf: bytes) -> dict:
    document = pymupdf.open(stream=sample_pdf, filetype="pdf")
    try:
        if not document.page_count:
            raise ValueError("The sample curriculum PDF has no pages.")
        page_width = float(document[0].rect.width)
        page_height = float(document[0].rect.height)
        style_pages = [document[index] for index in sorted({min(2, document.page_count - 1), min(14, document.page_count - 1), min(30, document.page_count - 1)})]
        body_fonts: Counter[str] = Counter()
        body_sizes: Counter[float] = Counter()
        heading_colors: Counter[str] = Counter()
        header_colors: Counter[str] = Counter()
        table_fills: Counter[str] = Counter()

        for page in style_pages:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = span["text"].strip()
                        if not text:
                            continue
                        font = span["font"]
                        size = round(float(span["size"]), 1)
                        color = _rgb_hex(pymupdf.sRGB_to_rgb(span["color"]))
                        if span["bbox"][1] < 55:
                            header_colors[color] += len(text)
                        if 9 <= size <= 14 and not (span["flags"] & 16):
                            body_fonts[font.split(",")[0]] += len(text)
                            body_sizes[size] += len(text)
                        if size >= 11 and "bold" in font.casefold() and color != "000000":
                            heading_colors[color] += len(text)
            for drawing in page.get_drawings():
                fill = drawing.get("fill")
                rect = drawing["rect"]
                if fill and rect.width > 18 and 8 <= rect.height <= 50:
                    table_fills[_rgb_hex(fill)] += 1

        font_name = body_fonts.most_common(1)[0][0] if body_fonts else "Times New Roman"
        heading_color = heading_colors.most_common(1)[0][0] if heading_colors else DEFAULT_CURRICULUM_TEMPLATE_STYLE["heading_color"]
        accent_color = header_colors.most_common(1)[0][0] if header_colors else DEFAULT_CURRICULUM_TEMPLATE_STYLE["accent_color"]
        table_header_color = next(
            (color for color, _count in table_fills.most_common() if color not in {"ffffff", "000000"}),
            DEFAULT_CURRICULUM_TEMPLATE_STYLE["table_header_color"],
        )
        total_color = next(
            (
                color for color, _count in table_fills.most_common()
                if int(color[:2], 16) > 160 and 70 < int(color[2:4], 16) < 210 and int(color[4:6], 16) < 80
            ),
            DEFAULT_CURRICULUM_TEMPLATE_STYLE["table_total_color"],
        )
        return {
            "page_width": page_width if 400 <= page_width <= 1000 else DEFAULT_CURRICULUM_TEMPLATE_STYLE["page_width"],
            "page_height": page_height if 500 <= page_height <= 1200 else DEFAULT_CURRICULUM_TEMPLATE_STYLE["page_height"],
            "body_font": "Times New Roman" if "times" in font_name.casefold() else "Arial",
            "body_font_size": body_sizes.most_common(1)[0][0] if body_sizes else DEFAULT_CURRICULUM_TEMPLATE_STYLE["body_font_size"],
            "heading_color": heading_color,
            "accent_color": accent_color,
            "table_header_color": table_header_color,
            "table_total_color": total_color,
            "rule_color": accent_color,
        }
    finally:
        document.close()


def _template_style(style: dict | None) -> dict:
    return {**DEFAULT_CURRICULUM_TEMPLATE_STYLE, **(style or {})}


def _decoded_curriculum_illustrations(content: dict) -> list[dict]:
    stored = content.get("_generated_illustrations", [])
    if not isinstance(stored, list):
        raise ValueError("Stored curriculum illustrations are invalid.")
    illustrations = []
    for illustration in stored:
        if not isinstance(illustration, dict):
            raise ValueError("Stored curriculum illustration metadata is invalid.")
        data = illustration.get("data")
        mime_type = illustration.get("mime_type")
        if not isinstance(data, str) or mime_type not in {"image/jpeg", "image/png"}:
            raise ValueError("Stored curriculum illustration data is invalid.")
        try:
            image_bytes = base64.b64decode(data, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Stored curriculum illustration data is malformed.") from exc
        if not image_bytes:
            raise ValueError("Stored curriculum illustration is empty.")
        illustrations.append({**illustration, "image_bytes": image_bytes})
    return illustrations


def _add_docx_illustration(
    document: Document,
    illustration: dict,
    *,
    width: float,
    caption: bool = True,
) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.keep_together = True
    paragraph.paragraph_format.space_before = Pt(3)
    paragraph.paragraph_format.space_after = Pt(5)
    paragraph.add_run().add_picture(BytesIO(illustration["image_bytes"]), width=Inches(width))
    if caption and illustration.get("caption"):
        caption_paragraph = document.add_paragraph()
        caption_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption_paragraph.paragraph_format.space_after = Pt(6)
        _docx_run(
            caption_paragraph.add_run(illustration["caption"]),
            size=8,
            color="555555",
            font="Arial",
        )


def _docx_add_section_illustrations(
    document: Document,
    illustrations: list[dict],
    section_key: str,
) -> None:
    for illustration in illustrations:
        if illustration.get("placement") == "section" and illustration.get("section_key") == section_key:
            _add_docx_illustration(document, illustration, width=2.2)


def _document_sections(sample_structure: dict | None) -> list[tuple[str, str]]:
    defaults = [
        ("Programme overview", "programme_overview"),
        ("Programme educational objectives", "programme_educational_objectives"),
        ("Programme outcomes", "programme_outcomes"),
        ("Programme-specific outcomes", "programme_specific_outcomes"),
        ("Course structure", "semesters"),
        ("Detailed syllabi", "detailed_syllabi"),
        ("Credit distribution", "credit_distribution"),
        ("CO–PO mapping", "co_po_mapping"),
        ("CO–PSO mapping", "co_pso_mapping"),
    ]
    sample_order = sample_structure.get("section_order", []) if sample_structure else []
    if sample_order:
        ordered = _sample_ordered_labels(defaults, sample_order, _curriculum_section_key)
        if sample_structure.get("syllabus_sections") and not any(
            key == "detailed_syllabi" for _label, key in ordered
        ):
            syllabus_index = next(
                (index for index, (_label, key) in enumerate(ordered) if key == "semesters"),
                len(ordered) - 1,
            )
            ordered.insert(syllabus_index + 1, ("Detailed syllabi", "detailed_syllabi"))
        return ordered
    ordered = _ordered_labels(defaults, sample_order, _curriculum_section_key)
    if not any(key == "detailed_syllabi" for _, key in ordered):
        insert_after = next(index for index, (_, key) in enumerate(ordered) if key == "semesters")
        ordered.insert(insert_after + 1, ("Detailed syllabi", "detailed_syllabi"))
    return ordered


def _semester_table_headers(sample_structure: dict | None) -> list[str]:
    sample_columns = sample_structure.get("semester_table_columns", []) if sample_structure else []
    return sample_columns or [
        "S.No.", "Course code", "Course title", "Category", "Credits", "L", "T", "P", "Hours",
    ]


def _semester_table_value(course: dict, column: str, index: int) -> str:
    heading = _normalized_heading(column)
    if "serial" in heading or heading in {"s no", "no", "number"}:
        return str(index)
    if "code" in heading:
        return str(course["course_code"])
    if any(term in heading for term in ("title", "name", "subject", "paper")):
        return str(course["title"])
    if "category" in heading or "type" in heading:
        return str(course["category"])
    if "credit" in heading:
        return str(course["credits"])
    if "lecture" in heading or heading == "l":
        return str(course.get("lecture_hours") if course.get("lecture_hours") is not None else "-")
    if "tutorial" in heading or heading == "t":
        return str(course.get("tutorial_hours") if course.get("tutorial_hours") is not None else "-")
    if "practical" in heading or "laboratory" in heading or heading in {"lab", "p"}:
        return str(course.get("practical_hours") if course.get("practical_hours") is not None else "-")
    if "ltp" in heading:
        return "-".join(
            str(course[key]) if course.get(key) is not None else "-"
            for key in ("lecture_hours", "tutorial_hours", "practical_hours")
        )
    if "hour" in heading or "weekly" in heading or "contact" in heading:
        weekly_hours = sum(
            (float(course.get(key) or 0) for key in (
                "lecture_hours", "tutorial_hours", "practical_hours"
            ))
        )
        return str(int(weekly_hours)) if weekly_hours.is_integer() else f"{weekly_hours:g}"
    return ""


def _semester_table_rows(
    semester: dict,
    sample_structure: dict | None = None,
) -> list[list[str]]:
    headers = _semester_table_headers(sample_structure)
    rows = []
    for index, course in enumerate(semester["courses"], start=1):
        rows.append([_semester_table_value(course, header, index) for header in headers])
    return rows


def _docx_run(run, *, size: float, color: str = "000000", bold: bool = False, font: str = "Times New Roman") -> None:
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color.upper())


def _docx_cell_fill(cell, color: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), color.upper())
    cell._tc.get_or_add_tcPr().append(shading)


def _docx_cell_borders(cell, color: str = "B7C0C9") -> None:
    properties = cell._tc.get_or_add_tcPr()
    borders = properties.first_child_found_in("w:tcBorders")
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        properties.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = borders.find(qn(f"w:{edge}"))
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:color"), color.upper())


def _docx_add_table(
    document: Document,
    headers: list[str],
    rows: list[list[str]],
    *,
    style: dict,
    widths: list[float],
    total: tuple[str, str] | None = None,
):
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    table.style = "Table Grid"
    for index, value in enumerate(headers):
        cell = table.rows[0].cells[index]
        cell.width = Inches(widths[index])
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        _docx_cell_fill(cell, style["table_header_color"])
        paragraph = cell.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(0)
        run = paragraph.add_run(value)
        _docx_run(run, size=8.5, color="FFFFFF", bold=True)
        _docx_cell_borders(cell)
    header_properties = table.rows[0]._tr.get_or_add_trPr()
    header_repeats = OxmlElement("w:tblHeader")
    header_repeats.set(qn("w:val"), "true")
    header_properties.append(header_repeats)

    for values in rows:
        cells = table.add_row().cells
        for index, value in enumerate(values):
            cells[index].width = Inches(widths[index])
            cells[index].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            paragraph = cells[index].paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.line_spacing = 1.0
            run = paragraph.add_run(str(value))
            _docx_run(run, size=8.5)
            _docx_cell_borders(cells[index])
        row_properties = table.rows[-1]._tr.get_or_add_trPr()
        row_properties.append(OxmlElement("w:cantSplit"))

    if total:
        cells = table.add_row().cells
        left = cells[0].merge(cells[len(headers) - 2])
        left.width = Inches(sum(widths[:-1]))
        _docx_cell_fill(left, "D9E1EB")
        paragraph = left.paragraphs[0]
        paragraph.paragraph_format.space_after = Pt(0)
        run = paragraph.add_run(total[0])
        _docx_run(run, size=8.5, color=style["heading_color"], bold=True)
        _docx_cell_borders(left)
        right = cells[-1]
        right.width = Inches(widths[-1])
        right.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        _docx_cell_fill(right, style["table_total_color"])
        paragraph = right.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(0)
        run = paragraph.add_run(total[1])
        _docx_run(run, size=8.5, color="FFFFFF", bold=True)
        _docx_cell_borders(right)
    document.add_paragraph().paragraph_format.space_after = Pt(1)
    return table


def _docx_add_page_border(section, color: str) -> None:
    borders = OxmlElement("w:pgBorders")
    borders.set(qn("w:offsetFrom"), "page")
    borders.set(qn("w:display"), "allPages")
    for edge in ("top", "left", "bottom", "right"):
        border = OxmlElement(f"w:{edge}")
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "4")
        border.set(qn("w:space"), "18")
        border.set(qn("w:color"), color.upper())
        borders.append(border)
    section._sectPr.append(borders)


def _docx_add_line_border(paragraph, edge: str, color: str) -> None:
    properties = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    border = OxmlElement(f"w:{edge}")
    border.set(qn("w:val"), "single")
    border.set(qn("w:sz"), "4")
    border.set(qn("w:space"), "5")
    border.set(qn("w:color"), color.upper())
    borders.append(border)
    properties.append(borders)


def _docx_add_page_field(paragraph) -> None:
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = " PAGE "
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instruction)
    run._r.append(end)
    _docx_run(run, size=8, color="000000", font="Arial")


def _docx_add_body_paragraph(document: Document, text: str, *, style: dict) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    paragraph.paragraph_format.space_after = Pt(6)
    paragraph.paragraph_format.line_spacing = 1.08
    run = paragraph.add_run(text)
    _docx_run(run, size=style["body_font_size"], font=style["body_font"])


def _docx_add_heading(document: Document, title: str, *, style: dict, level: int = 1) -> None:
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_before = Pt(12 if level == 1 else 8)
    paragraph.paragraph_format.space_after = Pt(5)
    run = paragraph.add_run(title)
    _docx_run(
        run,
        size=14 if level == 1 else 12,
        color=style["heading_color"] if level == 1 else style["accent_color"],
        bold=True,
        font=style["body_font"],
    )


def _docx_add_list(document: Document, values: list[str], *, style: dict) -> None:
    for index, value in enumerate(values, start=1):
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.left_indent = Inches(0.25)
        paragraph.paragraph_format.first_line_indent = Inches(-0.2)
        paragraph.paragraph_format.space_after = Pt(3)
        run = paragraph.add_run(f"{index}. {value}")
        _docx_run(run, size=style["body_font_size"], font=style["body_font"])


def _docx_add_course_syllabi(
    document: Document,
    content: dict,
    sample_structure: dict | None,
    style: dict,
    illustrations: list[dict],
) -> None:
    syllabus_sections = _sample_ordered_labels(
        [
            ("Learning objectives", "learning_objectives"),
            ("Course outcomes", "course_outcomes"),
            ("Syllabus units", "units"),
            ("Teaching methods", "teaching_methods"),
            ("Assessment methods", "assessment_methods"),
            ("Learning resources", "learning_resources"),
            ("Course description", "description"),
        ],
        sample_structure.get("syllabus_sections", []) if sample_structure else [],
        _course_section_key,
    )
    for semester in content["semesters"]:
        for course in semester["courses"]:
            _docx_add_heading(
                document,
                f"SEMESTER {semester['semester_number']} — {semester['title']}",
                style=style,
            )
            weekly_hours = sum(
                float(course.get(key) or 0)
                for key in ("lecture_hours", "tutorial_hours", "practical_hours")
            )
            ltp = "-".join(
                str(course[key]) if course.get(key) is not None else "-"
                for key in ("lecture_hours", "tutorial_hours", "practical_hours")
            )
            weekly = str(int(weekly_hours)) if weekly_hours.is_integer() else f"{weekly_hours:g}"
            _docx_add_table(
                document,
                ["Course code", "Course title", "Category", "Credits", "L-T-P", "Hours/week"],
                [[
                    course["course_code"], course["title"], course["category"],
                    str(course["credits"]), ltp, weekly,
                ]],
                style=style,
                widths=[0.78, 2.3, 0.92, 0.58, 0.88, 0.82],
            )
            for illustration in illustrations:
                if (
                    illustration.get("placement") == "course"
                    and illustration.get("course_code") == course["course_code"]
                ):
                    _add_docx_illustration(document, illustration, width=2.2)
            if course.get("origin") == "ai_generated":
                paragraph = document.add_paragraph()
                run = paragraph.add_run("AI-generated proposed course — verify details before use.")
                _docx_run(run, size=9, color=style["accent_color"], bold=True)
            description_rendered = False
            for label, key in syllabus_sections:
                if key.startswith("custom:"):
                    custom_section = _find_custom_syllabus_section(course, key)
                    if custom_section:
                        _docx_add_document_block(
                            document,
                            custom_section,
                            style=style,
                            include_heading=True,
                        )
                    continue
                if key == "description":
                    if course.get("description"):
                        _docx_add_heading(document, label, style=style, level=2)
                        _docx_add_body_paragraph(document, course["description"], style=style)
                        description_rendered = True
                    continue
                values = course.get(key, [])
                if key == "course_outcomes":
                    rows = [[item["code"], item["statement"]] for item in values]
                    if rows:
                        _docx_add_heading(document, label, style=style, level=2)
                        _docx_add_table(
                            document, ["Code", "Course outcome"], rows,
                            style=style, widths=[0.85, 5.43],
                        )
                elif key == "units":
                    rows = [
                        [
                            str(item["unit_number"]),
                            item["title"],
                            "; ".join(item["topics"]),
                        ]
                        for item in values
                    ]
                    if rows:
                        _docx_add_heading(document, label, style=style, level=2)
                        _docx_add_table(
                            document, ["Unit", "Title", "Topics"], rows,
                            style=style, widths=[0.55, 1.55, 4.18],
                        )
                elif values:
                    _docx_add_heading(document, label, style=style, level=2)
                    _docx_add_list(document, [str(value) for value in values], style=style)
            if (
                course.get("description")
                and not description_rendered
                and not (sample_structure and sample_structure.get("syllabus_sections"))
            ):
                _docx_add_heading(document, "Course description", style=style, level=2)
                _docx_add_body_paragraph(document, course["description"], style=style)


def _docx_add_document_block(
    document: Document,
    block: dict,
    *,
    style: dict,
    include_heading: bool = False,
    level: int = 2,
) -> None:
    if include_heading:
        _docx_add_heading(document, block["title"], style=style, level=level)
    if block.get("content"):
        _docx_add_body_paragraph(document, block["content"], style=style)
    if block.get("items"):
        _docx_add_list(document, block["items"], style=style)
    headers = block.get("table_headers", [])
    rows = block.get("table_rows", [])
    if headers:
        _docx_add_table(
            document,
            headers,
            rows,
            style=style,
            widths=[1.0] * len(headers),
        )
    for subsection in block.get("subsections", []):
        _docx_add_document_block(
            document,
            subsection,
            style=style,
            include_heading=True,
            level=min(level + 1, 3),
        )


def render_curriculum_docx(
    *,
    title: str,
    university: str,
    programme: str,
    academic_year: str,
    version_number: int,
    content: dict,
    sample_structure: dict | None = None,
    template_style: dict | None = None,
) -> bytes:
    style = _template_style(template_style)
    illustrations = _decoded_curriculum_illustrations(content)
    document = Document()
    section = document.sections[0]
    section.page_width = Inches(style["page_width"] / 72)
    section.page_height = Inches(style["page_height"] / 72)
    section.left_margin = Inches(60 / 72)
    section.right_margin = Inches(50 / 72)
    section.top_margin = Inches(62 / 72)
    section.bottom_margin = Inches(62 / 72)
    section.header_distance = Inches(25 / 72)
    section.footer_distance = Inches(25 / 72)
    _docx_add_page_border(section, style["rule_color"])

    normal = document.styles["Normal"]
    normal.font.name = style["body_font"]
    normal.font.size = Pt(style["body_font_size"])
    normal.paragraph_format.space_after = Pt(5)

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    header_run = header.add_run(f"{programme}  |  {university}")
    _docx_run(header_run, size=8, color=style["accent_color"], font="Arial")
    header_illustration = next(
        (item for item in illustrations if item.get("placement") == "header_footer"),
        None,
    )
    if header_illustration:
        header.add_run().add_picture(BytesIO(header_illustration["image_bytes"]), width=Inches(0.24))
    _docx_add_line_border(header, "bottom", style["rule_color"])
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer_run = footer.add_run(f"Academic year {academic_year}  |  Version {version_number}  |  Page ")
    _docx_run(footer_run, size=8, color="555555", font="Arial")
    _docx_add_page_field(footer)
    if header_illustration:
        footer.add_run().add_picture(BytesIO(header_illustration["image_bytes"]), width=Inches(0.18))
    _docx_add_line_border(footer, "top", style["rule_color"])

    cover = document.add_paragraph()
    cover.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cover.paragraph_format.space_before = Pt(85)
    cover.paragraph_format.space_after = Pt(24)
    run = cover.add_run(university)
    _docx_run(run, size=22, color=style["heading_color"], bold=True, font=style["body_font"])
    for value, size, color, bold in (
        ("CURRICULUM", 12, style["accent_color"], True),
        (title, 24, style["heading_color"], True),
        (programme, 17, style["accent_color"], False),
        (f"Academic Year {academic_year}", 13, "333333", False),
        (f"Version {version_number}", 11, "555555", False),
    ):
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(16)
        run = paragraph.add_run(value)
        _docx_run(run, size=size, color=color, bold=bold, font=style["body_font"])
    cover_illustration = next(
        (item for item in illustrations if item.get("placement") == "cover"),
        None,
    )
    if cover_illustration:
        _add_docx_illustration(document, cover_illustration, width=4.8, caption=False)
    document.add_page_break()

    section_order = _document_sections(sample_structure)
    _docx_add_heading(document, "CONTENTS", style=style)
    _docx_add_table(
        document,
        ["No.", "Section"],
        [[str(index), label] for index, (label, _key) in enumerate(section_order, start=1)],
        style=style,
        widths=[0.65, 5.8],
    )
    document.add_page_break()

    for label, key in section_order:
        if key == "detailed_syllabi":
            _docx_add_course_syllabi(document, content, sample_structure, style, illustrations)
            continue
        if key.startswith("custom:"):
            custom_section = _find_custom_section(content, key)
            if custom_section:
                _docx_add_heading(document, label.upper(), style=style)
                _docx_add_section_illustrations(document, illustrations, key)
                _docx_add_document_block(
                    document,
                    custom_section,
                    style=style,
                    include_heading=False,
                )
            continue
        _docx_add_heading(document, label.upper(), style=style)
        _docx_add_section_illustrations(document, illustrations, key)
        if key == "programme_overview":
            _docx_add_body_paragraph(document, content[key], style=style)
        elif key == "programme_educational_objectives":
            _docx_add_list(document, content[key], style=style)
        elif key in {"programme_outcomes", "programme_specific_outcomes"}:
            _docx_add_table(
                document, ["Code", "Statement"],
                [[item["code"], item["statement"]] for item in content[key]],
                style=style, widths=[0.85, 5.6],
            )
        elif key == "semesters":
            for semester in content["semesters"]:
                _docx_add_heading(
                    document,
                    f"SEMESTER {semester['semester_number']} — {semester['title']}",
                    style=style,
                    level=2,
                )
                semester_headers = _semester_table_headers(sample_structure)
                rows = _semester_table_rows(semester, sample_structure)
                credits = sum((float(course["credits"]) for course in semester["courses"]), 0.0)
                _docx_add_table(
                    document,
                    semester_headers,
                    rows,
                    style=style,
                    widths=(
                        [0.36, 0.68, 1.95, 0.84, 0.48, 0.38, 0.38, 0.38, 0.48]
                        if semester_headers == _semester_table_headers(None)
                        else [1.0] * len(semester_headers)
                    ),
                    total=("Semester total", f"{credits:g}")
                    if any("credit" in _normalized_heading(header) for header in semester_headers)
                    else None,
                )
        elif key == "credit_distribution":
            rows = [
                [str(row["semester_number"]), str(row["credits"])]
                for row in content[key]
            ]
            total = sum((float(row["credits"]) for row in content[key]), 0.0)
            _docx_add_table(
                document, ["Semester", "Credits"], rows, style=style,
                widths=[3.2, 3.2], total=("Programme total", f"{total:g}"),
            )
        elif key in {"co_po_mapping", "co_pso_mapping"}:
            mapping_title = "Programme outcomes" if key == "co_po_mapping" else "Programme-specific outcomes"
            _docx_add_table(
                document,
                ["Course", "Course outcome", mapping_title],
                [
                    [item["course_code"], item["course_outcome_code"], ", ".join(item["programme_outcome_codes"])]
                    for item in content[key]
                ],
                style=style,
                widths=[1.2, 1.4, 3.8],
            )

    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _pdf_color(value: str) -> tuple[float, float, float]:
    return tuple(int(value[index:index + 2], 16) / 255 for index in (0, 2, 4))


def _pdf_font_paths(font_name: str) -> tuple[Path | None, Path | None]:
    is_arial = "arial" in font_name.casefold()
    windows_font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    if is_arial:
        filenames = [
            ("arial.ttf", "arialbd.ttf"),
            ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
            ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
        ]
    else:
        filenames = [
            ("times.ttf", "timesbd.ttf"),
            ("LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf"),
            ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf"),
        ]
    directories = [
        windows_font_dir,
        Path("/usr/share/fonts/truetype/msttcorefonts"),
        Path("/usr/share/fonts/truetype/liberation2"),
        Path("/usr/share/fonts/truetype/liberation"),
        Path("/usr/share/fonts/truetype/dejavu"),
    ]
    for regular_name, bold_name in filenames:
        for directory in directories:
            regular = directory / regular_name
            bold = directory / bold_name
            if regular.is_file() and bold.is_file():
                return regular, bold
    return None, None


class _CurriculumPdfWriter:
    def __init__(
        self,
        *,
        style: dict,
        programme: str,
        university: str,
        academic_year: str,
        version_number: int,
        illustrations: list[dict] | None = None,
    ) -> None:
        self.document = pymupdf.open()
        self.width = float(style["page_width"])
        self.height = float(style["page_height"])
        self.left = 60.0
        self.right = self.width - 50.0
        self.top = 68.0
        self.bottom = self.height - 55.0
        self.style = style
        self.programme = programme
        self.university = university
        self.academic_year = academic_year
        self.version_number = version_number
        self.illustrations = illustrations or []
        self.body_font_file, self.bold_font_file = _pdf_font_paths(style["body_font"])
        if self.body_font_file and self.bold_font_file:
            self.body_font = pymupdf.Font(fontfile=str(self.body_font_file))
            self.bold_font = pymupdf.Font(fontfile=str(self.bold_font_file))
            self.body_font_name = "curriculum-body"
            self.bold_font_name = "curriculum-bold"
        else:
            self.body_font = pymupdf.Font("tiro")
            self.bold_font = pymupdf.Font("tibo")
            self.body_font_name = "tiro"
            self.bold_font_name = "tibo"
        self.page = None
        self.y = self.top

    def _pdf_text(self, value: str) -> str:
        value = str(value)
        if self.body_font_file:
            return value
        return (
            value.replace("–", "-")
            .replace("—", "-")
            .replace("→", "->")
            .replace("•", "*")
            .replace("’", "'")
            .replace("‘", "'")
            .replace("“", '"')
            .replace("”", '"')
            .replace("…", "...")
        )

    def new_page(self) -> None:
        self.page = self.document.new_page(width=self.width, height=self.height)
        self.page.draw_rect(
            pymupdf.Rect(24, 24, self.width - 24, self.height - 24),
            color=_pdf_color(self.style["rule_color"]),
            width=0.65,
        )
        self.page.draw_line(
            (self.left, 51), (self.right, 51),
            color=_pdf_color(self.style["rule_color"]), width=0.8,
        )
        self.page.insert_text(
            (self.left, 42),
            self._pdf_text(f"{self.programme}  |  {self.university}"),
            fontsize=8,
            fontname=self.body_font_name,
            fontfile=str(self.body_font_file) if self.body_font_file else None,
            color=_pdf_color(self.style["accent_color"]),
        )
        header_illustration = next(
            (item for item in self.illustrations if item.get("placement") == "header_footer"),
            None,
        )
        if header_illustration:
            self.page.insert_image(
                pymupdf.Rect(28, 22, 50, 44),
                stream=header_illustration["image_bytes"],
                keep_proportion=True,
            )
        self.page.draw_line(
            (self.left, self.height - 44), (self.right, self.height - 44),
            color=_pdf_color(self.style["rule_color"]), width=0.8,
        )
        self.page.insert_text(
            (self.left, self.height - 29),
            self._pdf_text(f"Academic year {self.academic_year}  |  Version {self.version_number}"),
            fontsize=8,
            fontname=self.body_font_name,
            fontfile=str(self.body_font_file) if self.body_font_file else None,
            color=(0.32, 0.32, 0.32),
        )
        self.page.insert_text(
            (self.right - 58, self.height - 29),
            f"Page {self.document.page_count}",
            fontsize=8,
            fontname=self.body_font_name,
            fontfile=str(self.body_font_file) if self.body_font_file else None,
            color=(0.32, 0.32, 0.32),
        )
        if header_illustration:
            self.page.insert_image(
                pymupdf.Rect(self.right - 82, self.height - 40, self.right - 64, self.height - 22),
                stream=header_illustration["image_bytes"],
                keep_proportion=True,
            )
        self.y = self.top

    def page_break(self) -> None:
        self.new_page()

    def _wrap(self, value: str, width: float, size: float, *, bold: bool = False) -> list[str]:
        font = self.bold_font if bold else self.body_font
        lines: list[str] = []
        for paragraph in self._pdf_text(value).splitlines() or [""]:
            words = paragraph.split()
            if not words:
                lines.append("")
                continue
            current = words[0]
            for word in words[1:]:
                candidate = f"{current} {word}"
                if font.text_length(candidate, fontsize=size) <= width:
                    current = candidate
                else:
                    lines.append(current)
                    current = word
            lines.append(current)
        return lines

    def paragraph(
        self,
        value: str,
        *,
        size: float | None = None,
        color: str = "000000",
        bold: bool = False,
        align: str = "left",
        after: float = 6,
        indent: float = 0,
    ) -> None:
        font_size = size or float(self.style["body_font_size"])
        line_height = font_size * 1.28
        available = self.right - self.left - indent
        lines = self._wrap(value, available, font_size, bold=bold)
        font_name = self.bold_font_name if bold else self.body_font_name
        font_file = self.bold_font_file if bold else self.body_font_file
        font = self.bold_font if bold else self.body_font
        for line in lines:
            if self.y + line_height > self.bottom:
                self.new_page()
            width = font.text_length(line, fontsize=font_size)
            if align == "center":
                x = self.left + max(0, (self.right - self.left - width) / 2)
            elif align == "right":
                x = self.right - width
            else:
                x = self.left + indent
            self.page.insert_text(
                (x, self.y + font_size),
                line,
                fontsize=font_size,
                fontname=font_name,
                fontfile=str(font_file) if font_file else None,
                color=_pdf_color(color),
            )
            self.y += line_height
        self.y += after

    def heading(self, value: str, *, level: int = 1) -> None:
        size = 14.0 if level == 1 else 11.5
        color = self.style["heading_color"] if level == 1 else self.style["accent_color"]
        self.paragraph(value.upper() if level == 1 else value, size=size, color=color, bold=True, after=5)

    def illustration(
        self,
        illustration: dict,
        *,
        max_width: float,
        max_height: float,
        caption: bool = True,
    ) -> None:
        image_bytes = illustration["image_bytes"]
        pixmap = pymupdf.Pixmap(image_bytes)
        if pixmap.width <= 0 or pixmap.height <= 0:
            raise ValueError("Stored curriculum illustration has invalid dimensions.")
        scale = min(max_width / pixmap.width, max_height / pixmap.height)
        width = pixmap.width * scale
        height = pixmap.height * scale
        if self.y + height > self.bottom:
            self.new_page()
        x = self.left + (self.right - self.left - width) / 2
        rect = pymupdf.Rect(x, self.y, x + width, self.y + height)
        self.page.insert_image(rect, stream=image_bytes, keep_proportion=True)
        self.y += height + 4
        if caption and illustration.get("caption"):
            self.paragraph(
                illustration["caption"],
                size=8,
                color="555555",
                align="center",
                after=6,
            )

    def list_items(self, values: list[str]) -> None:
        for index, value in enumerate(values, start=1):
            self.paragraph(f"{index}. {value}", indent=15, after=3)

    def table(
        self,
        headers: list[str],
        rows: list[list[str]],
        *,
        widths: list[float],
        total: tuple[str, str] | None = None,
    ) -> None:
        table_width = self.right - self.left
        column_widths = [table_width * weight / sum(widths) for weight in widths]
        def draw_row(values: list[str], *, fill: str, text_color: str, bold: bool = False) -> None:
            wrapped = [
                self._wrap(value, width - 8, 8.0, bold=bold)
                for value, width in zip(values, column_widths)
            ]
            line_height = 9.5
            maximum_lines = max((len(lines) for lines in wrapped), default=1)
            row_height = max(22.0, maximum_lines * line_height + 8)
            if self.y + row_height > self.bottom:
                self.new_page()
                if values != headers:
                    draw_row(headers, fill=self.style["table_header_color"], text_color="FFFFFF", bold=True)
            x = self.left
            for column, width in enumerate(column_widths):
                self.page.draw_rect(
                    pymupdf.Rect(x, self.y, x + width, self.y + row_height),
                    color=_pdf_color("B7C0C9"),
                    fill=_pdf_color(fill),
                    width=0.45,
                )
                lines = wrapped[column] if column < len(wrapped) else [""]
                for line_number, line in enumerate(lines):
                    font_name = self.bold_font_name if bold else self.body_font_name
                    font_file = self.bold_font_file if bold else self.body_font_file
                    self.page.insert_text(
                        (x + 4, self.y + 12 + line_number * line_height),
                        line,
                        fontsize=8.0,
                        fontname=font_name,
                        fontfile=str(font_file) if font_file else None,
                        color=_pdf_color(text_color),
                    )
                x += width
            self.y += row_height

        draw_row(headers, fill=self.style["table_header_color"], text_color="FFFFFF", bold=True)
        for values in rows:
            draw_row([str(value) for value in values], fill="FFFFFF", text_color="000000")
        if total:
            row_height = 23.0
            if self.y + row_height > self.bottom:
                self.new_page()
                draw_row(headers, fill=self.style["table_header_color"], text_color="FFFFFF", bold=True)
            label_width = sum(column_widths[:-1])
            self.page.draw_rect(
                pymupdf.Rect(self.left, self.y, self.left + label_width, self.y + row_height),
                color=_pdf_color("B7C0C9"),
                fill=_pdf_color("D9E1EB"),
                width=0.45,
            )
            self.page.insert_text(
                (self.left + 5, self.y + 15),
                self._pdf_text(total[0]),
                fontsize=8,
                fontname=self.bold_font_name,
                fontfile=str(self.bold_font_file) if self.bold_font_file else None,
                color=_pdf_color(self.style["heading_color"]),
            )
            self.page.draw_rect(
                pymupdf.Rect(self.left + label_width, self.y, self.right, self.y + row_height),
                color=_pdf_color("B7C0C9"),
                fill=_pdf_color(self.style["table_total_color"]),
                width=0.45,
            )
            total_width = self.bold_font.text_length(total[1], fontsize=8)
            self.page.insert_text(
                (self.right - total_width - 5, self.y + 15),
                total[1],
                fontsize=8,
                fontname=self.bold_font_name,
                fontfile=str(self.bold_font_file) if self.bold_font_file else None,
                color=(1, 1, 1),
            )
            self.y += row_height
        self.y += 8

    def cover(self, title: str) -> None:
        self.new_page()
        self.y = 185
        for value, size, color, bold, after in (
            (self.university, 22, self.style["heading_color"], True, 28),
            ("CURRICULUM", 12, self.style["accent_color"], True, 18),
            (title, 25, self.style["heading_color"], True, 22),
            (self.programme, 17, self.style["accent_color"], False, 26),
            (f"Academic Year {self.academic_year}", 13, "333333", False, 14),
            (f"Version {self.version_number}", 11, "555555", False, 0),
        ):
            self.paragraph(value, size=size, color=color, bold=bold, align="center", after=after)
        cover_illustration = next(
            (item for item in self.illustrations if item.get("placement") == "cover"),
            None,
        )
        if cover_illustration:
            image_bytes = cover_illustration["image_bytes"]
            pixmap = pymupdf.Pixmap(image_bytes)
            max_width = min(420.0, self.right - self.left - 40)
            max_height = min(210.0, self.bottom - self.y - 20)
            scale = min(max_width / pixmap.width, max_height / pixmap.height)
            width = pixmap.width * scale
            height = pixmap.height * scale
            x = self.left + (self.right - self.left - width) / 2
            y = max(self.y + 15, self.height - height - 90)
            self.page.insert_image(
                pymupdf.Rect(x, y, x + width, y + height),
                stream=image_bytes,
                keep_proportion=True,
            )

    def close(self) -> bytes:
        result = self.document.tobytes()
        self.document.close()
        return result


def _pdf_add_course_syllabi(
    writer: _CurriculumPdfWriter,
    content: dict,
    sample_structure: dict | None,
) -> None:
    syllabus_sections = _sample_ordered_labels(
        [
            ("Learning objectives", "learning_objectives"),
            ("Course outcomes", "course_outcomes"),
            ("Syllabus units", "units"),
            ("Teaching methods", "teaching_methods"),
            ("Assessment methods", "assessment_methods"),
            ("Learning resources", "learning_resources"),
            ("Course description", "description"),
        ],
        sample_structure.get("syllabus_sections", []) if sample_structure else [],
        _course_section_key,
    )
    for semester in content["semesters"]:
        for course in semester["courses"]:
            writer.heading(f"SEMESTER {semester['semester_number']} — {semester['title']}")
            weekly_hours = sum(
                float(course.get(key) or 0)
                for key in ("lecture_hours", "tutorial_hours", "practical_hours")
            )
            ltp = "-".join(
                str(course[key]) if course.get(key) is not None else "-"
                for key in ("lecture_hours", "tutorial_hours", "practical_hours")
            )
            weekly = str(int(weekly_hours)) if weekly_hours.is_integer() else f"{weekly_hours:g}"
            writer.table(
                ["Course code", "Course title", "Category", "Credits", "L-T-P", "Hours/week"],
                [[
                    course["course_code"], course["title"], course["category"],
                    str(course["credits"]), ltp, weekly,
                ]],
                widths=[1.0, 2.8, 1.1, 0.7, 1.0, 1.0],
            )
            for illustration in writer.illustrations:
                if (
                    illustration.get("placement") == "course"
                    and illustration.get("course_code") == course["course_code"]
                ):
                    writer.illustration(illustration, max_width=170, max_height=105)
            if course.get("origin") == "ai_generated":
                writer.paragraph(
                    "AI-generated proposed course — verify details before use.",
                    size=9, color=writer.style["accent_color"], bold=True,
                )
            description_rendered = False
            for label, key in syllabus_sections:
                if key.startswith("custom:"):
                    custom_section = _find_custom_syllabus_section(course, key)
                    if custom_section:
                        _pdf_add_document_block(
                            writer,
                            custom_section,
                            include_heading=True,
                        )
                    continue
                if key == "description":
                    if course.get("description"):
                        writer.heading(label, level=2)
                        writer.paragraph(course["description"])
                        description_rendered = True
                    continue
                values = course.get(key, [])
                if key == "course_outcomes" and values:
                    writer.heading(label, level=2)
                    writer.table(
                        ["Code", "Course outcome"],
                        [[item["code"], item["statement"]] for item in values],
                        widths=[1.0, 6.0],
                    )
                elif key == "units" and values:
                    writer.heading(label, level=2)
                    writer.table(
                        ["Unit", "Title", "Topics"],
                        [
                            [str(item["unit_number"]), item["title"], "; ".join(item["topics"])]
                            for item in values
                        ],
                        widths=[0.7, 1.8, 4.5],
                    )
                elif values:
                    writer.heading(label, level=2)
                    writer.list_items([str(value) for value in values])
            if (
                course.get("description")
                and not description_rendered
                and not (sample_structure and sample_structure.get("syllabus_sections"))
            ):
                writer.heading("Course description", level=2)
                writer.paragraph(course["description"])


def _pdf_add_document_block(
    writer: _CurriculumPdfWriter,
    block: dict,
    *,
    include_heading: bool = False,
    level: int = 2,
) -> None:
    if include_heading:
        writer.heading(block["title"], level=level)
    if block.get("content"):
        writer.paragraph(block["content"])
    if block.get("items"):
        writer.list_items(block["items"])
    headers = block.get("table_headers", [])
    if headers:
        writer.table(
            headers,
            block.get("table_rows", []),
            widths=[1.0] * len(headers),
        )
    for subsection in block.get("subsections", []):
        _pdf_add_document_block(
            writer,
            subsection,
            include_heading=True,
            level=min(level + 1, 3),
        )


def render_curriculum_pdf(
    *,
    title: str,
    university: str,
    programme: str,
    academic_year: str,
    version_number: int,
    content: dict,
    sample_structure: dict | None = None,
    template_style: dict | None = None,
) -> bytes:
    style = _template_style(template_style)
    illustrations = _decoded_curriculum_illustrations(content)
    writer = _CurriculumPdfWriter(
        style=style,
        programme=programme,
        university=university,
        academic_year=academic_year,
        version_number=version_number,
        illustrations=illustrations,
    )
    writer.cover(title)
    writer.page_break()
    sections = _document_sections(sample_structure)
    writer.heading("CONTENTS")
    writer.table(
        ["No.", "Section"],
        [[str(index), label] for index, (label, _key) in enumerate(sections, start=1)],
        widths=[0.7, 6.3],
    )
    writer.page_break()

    for label, key in sections:
        if key == "detailed_syllabi":
            _pdf_add_course_syllabi(writer, content, sample_structure)
            continue
        if key.startswith("custom:"):
            custom_section = _find_custom_section(content, key)
            if custom_section:
                writer.heading(label)
                for illustration in illustrations:
                    if illustration.get("placement") == "section" and illustration.get("section_key") == key:
                        writer.illustration(illustration, max_width=170, max_height=110)
                _pdf_add_document_block(writer, custom_section)
            continue
        writer.heading(label)
        for illustration in illustrations:
            if illustration.get("placement") == "section" and illustration.get("section_key") == key:
                writer.illustration(illustration, max_width=170, max_height=110)
        if key == "programme_overview":
            writer.paragraph(content[key])
        elif key == "programme_educational_objectives":
            writer.list_items(content[key])
        elif key in {"programme_outcomes", "programme_specific_outcomes"}:
            writer.table(
                ["Code", "Statement"],
                [[item["code"], item["statement"]] for item in content[key]],
                widths=[1.0, 6.0],
            )
        elif key == "semesters":
            for semester in content["semesters"]:
                writer.heading(f"SEMESTER {semester['semester_number']} — {semester['title']}", level=2)
                credits = sum((float(course["credits"]) for course in semester["courses"]), 0.0)
                semester_headers = _semester_table_headers(sample_structure)
                writer.table(
                    semester_headers,
                    _semester_table_rows(semester, sample_structure),
                    widths=(
                        [0.45, 0.9, 2.3, 1.0, 0.6, 0.4, 0.4, 0.4, 0.55]
                        if semester_headers == _semester_table_headers(None)
                        else [1.0] * len(semester_headers)
                    ),
                    total=("Semester total", f"{credits:g}")
                    if any("credit" in _normalized_heading(header) for header in semester_headers)
                    else None,
                )
        elif key == "credit_distribution":
            rows = [[str(row["semester_number"]), str(row["credits"])] for row in content[key]]
            total = sum((float(row["credits"]) for row in content[key]), 0.0)
            writer.table(
                ["Semester", "Credits"], rows, widths=[3.5, 3.5],
                total=("Programme total", f"{total:g}"),
            )
        elif key in {"co_po_mapping", "co_pso_mapping"}:
            mapping_title = "Programme outcomes" if key == "co_po_mapping" else "Programme-specific outcomes"
            writer.table(
                ["Course", "Course outcome", mapping_title],
                [
                    [item["course_code"], item["course_outcome_code"], ", ".join(item["programme_outcome_codes"])]
                    for item in content[key]
                ],
                widths=[1.2, 1.5, 4.3],
            )
    return writer.close()


def render_ai_reply_docx(content: str) -> bytes:
    document = Document()
    document.add_heading("Curriculum AI Assistant Reply", level=0)
    for paragraph in content.splitlines():
        document.add_paragraph(paragraph)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _inline_markdown(value: str) -> str:
    value = html.escape(value, quote=False)
    value = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", value)
    value = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+|mailto:[^\s)]+)\)",
        r'<a href="\2">\1</a>',
        value,
    )
    value = re.sub(r"`([^`]+)`", r"<code>\1</code>", value)
    value = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda match: f"<strong>{match.group(1) or match.group(2)}</strong>", value)
    value = re.sub(r"~~(.+?)~~", r"<del>\1</del>", value)
    value = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)|(?<!_)_([^_\n]+)_(?!_)", lambda match: f"<em>{match.group(1) or match.group(2)}</em>", value)
    return value


def _markdown_reply_html(content: str) -> str:
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[str] = []
    paragraph: list[str] = []
    list_tag: str | None = None
    code_lines: list[str] | None = None

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append(f"<p>{_inline_markdown(' '.join(paragraph))}</p>")
            paragraph.clear()

    def close_list() -> None:
        nonlocal list_tag
        if list_tag:
            blocks.append(f"</{list_tag}>")
            list_tag = None

    def table_cells(line: str) -> list[str]:
        return [cell.strip() for cell in line.strip().strip("|").split("|")]

    def is_table_separator(line: str) -> bool:
        cells = table_cells(line)
        return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)

    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if code_lines is not None:
            if stripped.startswith("```"):
                blocks.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
                code_lines = None
            else:
                code_lines.append(line)
            index += 1
            continue
        if stripped.startswith("```"):
            flush_paragraph()
            close_list()
            code_lines = []
            index += 1
            continue
        if not stripped:
            flush_paragraph()
            close_list()
            index += 1
            continue
        if "|" in line and index + 1 < len(lines) and is_table_separator(lines[index + 1]):
            flush_paragraph()
            close_list()
            headers = table_cells(line)
            index += 2
            rows = []
            while index < len(lines) and "|" in lines[index]:
                rows.append(table_cells(lines[index]))
                index += 1
            head = "".join(f"<th>{_inline_markdown(cell)}</th>" for cell in headers)
            body = "".join(
                "<tr>" + "".join(
                    f"<td>{_inline_markdown(row[column]) if column < len(row) else ''}</td>"
                    for column in range(len(headers))
                ) + "</tr>"
                for row in rows
            )
            blocks.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
            continue
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
        if heading:
            flush_paragraph()
            close_list()
            level = len(heading.group(1))
            blocks.append(f"<h{level}>{_inline_markdown(heading.group(2))}</h{level}>")
            index += 1
            continue
        if re.fullmatch(r"([-*_])\1{2,}\s*", stripped):
            flush_paragraph()
            close_list()
            blocks.append("<hr>")
            index += 1
            continue
        unordered = re.match(r"^[-*+]\s+(.+)$", stripped)
        ordered = re.match(r"^\d+[.)]\s+(.+)$", stripped)
        if unordered or ordered:
            flush_paragraph()
            wanted_list = "ul" if unordered else "ol"
            if list_tag != wanted_list:
                close_list()
                list_tag = wanted_list
                blocks.append(f"<{list_tag}>")
            item = (unordered or ordered).group(1)
            blocks.append(f"<li>{_inline_markdown(item)}</li>")
            index += 1
            continue
        if stripped.startswith(">"):
            flush_paragraph()
            close_list()
            blocks.append(f"<blockquote>{_inline_markdown(stripped[1:].lstrip())}</blockquote>")
            index += 1
            continue
        close_list()
        paragraph.append(stripped)
        index += 1

    flush_paragraph()
    close_list()
    if code_lines is not None:
        blocks.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
    return "".join(blocks)


def _draw_ai_reply_cover(document: pymupdf.Document, title: str) -> None:
    page = document.new_page(width=595, height=842)
    page.draw_rect(page.rect, color=(0.96, 0.97, 0.99), fill=(0.96, 0.97, 0.99))
    page.draw_rect(pymupdf.Rect(0, 0, 595, 14), color=(0.09, 0.23, 0.43), fill=(0.09, 0.23, 0.43))
    page.draw_rect(
        pymupdf.Rect(56, 122, 539, 716),
        color=(0.88, 0.91, 0.95),
        fill=(1, 1, 1),
        width=1,
    )
    page.insert_text((82, 178), "CURRICULUM HUB", fontsize=12, fontname="hebo", color=(0.09, 0.23, 0.43))
    page.insert_text((82, 248), "CURRICULUM AI ASSISTANT", fontsize=9, fontname="hebo", color=(0.39, 0.46, 0.56))
    page.insert_htmlbox(
        pymupdf.Rect(82, 276, 513, 448),
        f"<div>{html.escape(title)}</div>",
        css="div { font-family: sans-serif; font-size: 28pt; font-weight: bold; color: #173b73; line-height: 1.2; }",
        scale_low=0.7,
    )
    page.draw_line((82, 482), (513, 482), color=(0.18, 0.36, 0.60), width=2)
    page.insert_text((82, 520), "Curriculum and programme response", fontsize=12, color=(0.33, 0.40, 0.50))
    page.draw_rect(
        pymupdf.Rect(82, 570, 513, 670),
        color=(0.92, 0.95, 0.98),
        fill=(0.95, 0.97, 0.99),
    )
    page.insert_text((102, 603), "PREPARED BY", fontsize=8, fontname="hebo", color=(0.39, 0.46, 0.56))
    page.insert_text((102, 625), "Curriculum Hub AI Assistant", fontsize=11, color=(0.14, 0.20, 0.30))
    page.insert_text((102, 653), f"Generated {date.today().strftime('%B %d, %Y')}", fontsize=9, color=(0.39, 0.46, 0.56))


def render_ai_reply_pdf(content: str) -> bytes:
    lines = content.splitlines()
    cover_title = None
    title_line_index = None
    for index, line in enumerate(lines[:12]):
        heading = re.match(r"^\s*#{1,2}\s+(.+?)\s*#*\s*$", line)
        if heading:
            cover_title = re.sub(r"[*_`~]", "", heading.group(1)).strip()
            title_line_index = index
            break
    use_cover = len(content) >= 1200 and cover_title is not None
    if use_cover and title_line_index is not None:
        del lines[title_line_index]
    reply_html = _markdown_reply_html("\n".join(lines))
    if not use_cover:
        reply_html = f"<h1>Curriculum AI Assistant Reply</h1>{reply_html}"

    css = """
        body { font-family: sans-serif; font-size: 10.5pt; color: #334155; line-height: 1.45; }
        h1 { color: #173b73; font-size: 24pt; margin: 0 0 18pt 0; padding-bottom: 8pt; border-bottom: 2px solid #d9e2ef; }
        h2 { color: #173b73; font-size: 17pt; margin: 20pt 0 9pt 0; padding-bottom: 5pt; border-bottom: 1px solid #d9e2ef; }
        h3 { color: #244b7d; font-size: 13pt; margin: 16pt 0 7pt 0; }
        h4, h5, h6 { color: #244b7d; font-size: 11pt; margin: 13pt 0 6pt 0; }
        p { margin: 0 0 10pt 0; }
        ul, ol { margin: 3pt 0 12pt 0; padding-left: 22pt; }
        li { margin-bottom: 4pt; }
        blockquote { margin: 9pt 0; padding: 8pt 12pt; background-color: #f1f5f9; color: #475569; }
        table { border-collapse: collapse; width: 100%; margin: 9pt 0 15pt 0; }
        th { background-color: #edf2f8; color: #173b73; font-weight: bold; }
        th, td { border: 1px solid #d5deea; padding: 6pt; }
        code, pre { font-family: monospace; background-color: #f1f5f9; }
        pre { padding: 9pt; border: 1px solid #d5deea; }
        hr { border: 0; border-top: 1px solid #d5deea; margin: 14pt 0; }
        a { color: #245c98; text-decoration: underline; }
    """
    output = BytesIO()
    writer = pymupdf.DocumentWriter(output)
    story = pymupdf.Story(html=f"<html><body>{reply_html}</body></html>", user_css=css)
    mediabox = pymupdf.Rect(0, 0, 595, 842)
    content_rect = pymupdf.Rect(52, 68, 543, 786)
    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(content_rect)
        story.draw(device)
        writer.end_page()
    writer.close()

    body_document = pymupdf.open(stream=output.getvalue(), filetype="pdf")
    if use_cover and cover_title:
        document = pymupdf.open()
        _draw_ai_reply_cover(document, cover_title)
        document.insert_pdf(body_document)
        body_document.close()
        first_body_page = 1
    else:
        document = body_document
        first_body_page = 0

    for index in range(first_body_page, document.page_count):
        page = document[index]
        page.draw_line((52, 52), (543, 52), color=(0.84, 0.88, 0.93), width=0.7)
        page.insert_text((52, 42), "CURRICULUM HUB  |  AI ASSISTANT", fontsize=8, fontname="hebo", color=(0.35, 0.42, 0.52))
        page.draw_line((52, 798), (543, 798), color=(0.84, 0.88, 0.93), width=0.7)
        page.insert_text((52, 817), "Curriculum AI Assistant Reply", fontsize=8, color=(0.39, 0.46, 0.56))
        page.insert_text((475, 817), f"Page {index + 1} of {document.page_count}", fontsize=8, color=(0.39, 0.46, 0.56))

    result = document.tobytes()
    document.close()
    return result
