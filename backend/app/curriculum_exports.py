import html
import re
import textwrap
from datetime import date
from io import BytesIO

import pymupdf
from docx import Document
from docx.shared import Inches, Pt


def _curriculum_lines(content: dict) -> list[tuple[str, bool]]:
    lines: list[tuple[str, bool]] = []

    def heading(value: str) -> None:
        lines.append((value, True))
        lines.append(("", False))

    def paragraph(value: str) -> None:
        lines.append((value, False))

    heading("Programme overview")
    paragraph(str(content["programme_overview"]))

    heading("Programme educational objectives")
    for index, objective in enumerate(content["programme_educational_objectives"], start=1):
        paragraph(f"{index}. {objective}")

    for title, key in (
        ("Programme outcomes", "programme_outcomes"),
        ("Programme-specific outcomes", "programme_specific_outcomes"),
    ):
        heading(title)
        for outcome in content[key]:
            paragraph(f"{outcome['code']}: {outcome['statement']}")

    heading("Semester-wise curriculum")
    for semester in content["semesters"]:
        heading(f"Semester {semester['semester_number']}: {semester['title']}")
        for course in semester["courses"]:
            heading(f"{course['course_code']} — {course['title']} ({course['credits']} credits)")
            paragraph(f"Category: {course['category']}")
            ltp_hours = [
                str(course[key]) if course.get(key) is not None else "—"
                for key in ("lecture_hours", "tutorial_hours", "practical_hours")
            ]
            paragraph(f"L-T-P hours: {'-'.join(ltp_hours)}")
            paragraph(course["description"])
            for label, key in (
                ("Learning objectives", "learning_objectives"),
                ("Course outcomes", "course_outcomes"),
                ("Syllabus units", "units"),
                ("Teaching methods", "teaching_methods"),
                ("Assessment methods", "assessment_methods"),
                ("Learning resources", "learning_resources"),
            ):
                paragraph(f"{label}:")
                values = course[key]
                if key == "course_outcomes":
                    for item in values:
                        paragraph(f"  {item['code']}: {item['statement']}")
                elif key == "units":
                    for item in values:
                        paragraph(
                            f"  Unit {item['unit_number']}: {item['title']} — {', '.join(item['topics'])}"
                        )
                else:
                    for item in values:
                        paragraph(f"  • {item}")

    heading("Credit distribution")
    for allocation in content["credit_distribution"]:
        paragraph(f"Semester {allocation['semester_number']}: {allocation['credits']} credits")

    for title, key in (("CO–PO mapping", "co_po_mapping"), ("CO–PSO mapping", "co_pso_mapping")):
        heading(title)
        for mapping in content[key]:
            paragraph(
                f"{mapping['course_code']} {mapping['course_outcome_code']} → "
                f"{', '.join(mapping['programme_outcome_codes'])}"
            )

    return lines


def render_curriculum_docx(
    *,
    title: str,
    university: str,
    programme: str,
    academic_year: str,
    version_number: int,
    content: dict,
) -> bytes:
    document = Document()
    section = document.sections[0]
    section.top_margin = Inches(0.7)
    section.bottom_margin = Inches(0.7)
    document.add_heading(title, level=0)
    metadata = document.add_paragraph()
    metadata.add_run(f"{university} | {programme} | Academic year {academic_year} | Version {version_number}")
    document.add_paragraph("Admin-prepared curriculum document.")
    for text, is_heading in _curriculum_lines(content):
        if not text:
            continue
        if is_heading:
            document.add_heading(text, level=2)
        else:
            document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def render_curriculum_pdf(
    *,
    title: str,
    university: str,
    programme: str,
    academic_year: str,
    version_number: int,
    content: dict,
) -> bytes:
    document = pymupdf.open()
    page_width, page_height = 595, 842
    margin_x, margin_y = 50, 48
    font_size = 10
    line_height = 14
    page = document.new_page(width=page_width, height=page_height)
    y = margin_y

    def new_page() -> None:
        nonlocal page, y
        page = document.new_page(width=page_width, height=page_height)
        y = margin_y

    def write_line(value: str, is_heading: bool = False) -> None:
        nonlocal y
        if not value:
            y += line_height / 2
            return
        value = value.encode("ascii", "replace").decode("ascii")
        size = 14 if is_heading else font_size
        left = margin_x + (0 if is_heading else 4)
        available_chars = max(30, int((page_width - left - margin_x) / (size * 0.52)))
        wrapped = textwrap.wrap(value, width=available_chars, replace_whitespace=False) or [""]
        for part in wrapped:
            if y + line_height > page_height - margin_y:
                new_page()
            page.insert_text((left, y), part, fontsize=size, fontname="helv")
            y += line_height + (2 if is_heading else 0)

    write_line(title, True)
    write_line(f"{university} | {programme} | Academic year {academic_year} | Version {version_number}")
    write_line("Admin-prepared curriculum document.")
    write_line("")
    for value, is_heading in _curriculum_lines(content):
        write_line(value, is_heading)
    result = document.tobytes()
    document.close()
    return result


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
