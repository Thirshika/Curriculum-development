import asyncio
import base64
from io import BytesIO

import pymupdf
from docx import Document
from fastapi import HTTPException

from app import curriculum_generation
from app.curriculum_exports import (
    CURRICULUM_TEMPLATE_STYLES,
    DEFAULT_CURRICULUM_TEMPLATE_STYLE,
    _CurriculumPdfWriter,
    _curriculum_lines,
    _document_sections,
    extract_curriculum_template_style,
    render_curriculum_docx,
    render_curriculum_pdf,
)
from app.curriculum_generation import validate_sample_document_structure
from app.schemas import GeneratedCurriculumContent


def _curriculum_content() -> dict:
    return {
        "programme_overview": "A complete programme overview for the curriculum.",
        "programme_educational_objectives": ["Prepare learners for advanced study."],
        "programme_outcomes": [{"code": "PO1", "statement": "Apply foundational academic knowledge."}],
        "programme_specific_outcomes": [{"code": "PSO1", "statement": "Apply subject-specific methods."}],
        "semesters": [{
            "semester_number": 1,
            "title": "Foundations",
            "courses": [{
                "course_code": "ABC101",
                "title": "Academic Foundations",
                "credits": 3,
                "category": "Core",
                "lecture_hours": 3,
                "tutorial_hours": 0,
                "practical_hours": 0,
                "description": "A foundation course.",
                "learning_objectives": ["Understand foundational concepts."],
                "course_outcomes": [{"code": "CO1", "statement": "Explain foundational concepts."}],
                "units": [{"unit_number": 1, "title": "Foundations", "topics": ["Core concepts"]}],
                "teaching_methods": ["Seminar"],
                "assessment_methods": ["Written examination"],
                "learning_resources": ["Verified course text"],
            }],
        }],
        "credit_distribution": [{"semester_number": 1, "credits": 3}],
        "co_po_mapping": [{"course_code": "ABC101", "course_outcome_code": "CO1", "programme_outcome_codes": ["PO1"]}],
        "co_pso_mapping": [{"course_code": "ABC101", "course_outcome_code": "CO1", "programme_outcome_codes": ["PSO1"]}],
    }


def test_sample_order_and_syllabus_headings_are_used_without_omitting_sections():
    sample_structure = {
        "section_order": [
            "Programme Outcomes",
            "Programme Educational Objectives",
            "Semester-wise Course Structure",
            "Programme Overview",
            "Programme Specific Outcomes",
            "Credit Distribution",
            "CO-PO Mapping",
            "CO-PSO Mapping",
        ],
        "syllabus_sections": [
            "Evaluation Rubrics",
            "Course Outcomes",
            "Detailed Syllabus Units",
            "Learning Objectives",
            "Teaching Methodology",
            "Textbook References",
        ],
    }

    lines = _curriculum_lines(_curriculum_content(), sample_structure)
    headings = [text for text, is_heading in lines if is_heading]
    programme_headings = [
        title for title in headings
        if title in {
            "Programme Outcomes",
            "Programme Educational Objectives",
            "Semester-wise Course Structure",
            "Programme Overview",
            "Programme Specific Outcomes",
            "Credit Distribution",
            "CO-PO Mapping",
            "CO-PSO Mapping",
        }
    ]

    assert programme_headings == sample_structure["section_order"]
    assert "Detailed Syllabus Units:" in [text for text, _ in lines]
    assert "Evaluation Rubrics:" in [text for text, _ in lines]
    assert "Textbook References:" in [text for text, _ in lines]


def test_ai_generated_courses_are_marked_in_exports():
    content = _curriculum_content()
    content["semesters"][0]["courses"][0]["origin"] = "ai_generated"

    lines = _curriculum_lines(content)

    assert ("AI-generated proposed course — verify details before use.", False) in lines


def test_template_style_is_extracted_from_pdf_geometry_fonts_and_colors():
    sample = pymupdf.open()
    page = sample.new_page(width=612, height=792)
    page.insert_text((60, 42), "Running header", fontsize=8, fontname="tiro", color=(0.12, 0.42, 0.46))
    page.insert_text((60, 100), "Body text", fontsize=12, fontname="tiro", color=(0, 0, 0))
    page.insert_text((60, 140), "Section heading", fontsize=16, fontname="tibo", color=(0.12, 0.22, 0.38))
    page.draw_rect(pymupdf.Rect(60, 200, 200, 225), color=(0.12, 0.22, 0.38), fill=(0.12, 0.22, 0.38))
    page.draw_rect(pymupdf.Rect(60, 230, 200, 255), color=(0.75, 0.56, 0), fill=(0.75, 0.56, 0))

    style = extract_curriculum_template_style(sample.tobytes())

    assert style["page_width"] == 612
    assert style["page_height"] == 792
    assert style["body_font"] == "Times New Roman"
    assert style["body_font_size"] == 12
    assert style["heading_color"] == "1f3861"
    assert style["accent_color"] == "1f6b75"
    assert style["table_header_color"] == "1f3861"
    assert style["table_total_color"] == "bf8f00"
    sample.close()


def test_pdf_and_docx_exports_use_structured_sample_style():
    style = {
        "page_width": 612,
        "page_height": 792,
        "body_font": "Times New Roman",
        "body_font_size": 12,
        "heading_color": "1f3864",
        "accent_color": "1f6b75",
        "table_header_color": "1f3864",
        "table_total_color": "c99500",
        "rule_color": "1f6b75",
    }
    arguments = {
        "title": "Test Curriculum",
        "university": "Test University",
        "programme": "Test Programme",
        "academic_year": "2025-2026",
        "version_number": 1,
        "content": _curriculum_content(),
        "template_style": style,
    }

    pdf = pymupdf.open(stream=render_curriculum_pdf(**arguments), filetype="pdf")
    page_text = [page.get_text() for page in pdf]
    all_text = "\n".join(page_text).replace("\xa0", " ").replace("\xad", "-")
    first_page = page_text[0].replace("\xa0", " ").replace("\xad", "-")
    assert pdf[0].rect.width == 612
    assert pdf[0].rect.height == 792
    assert "Test University" in first_page
    assert "CONTENTS" in page_text[1]
    assert "ABC101" in all_text
    assert "Semester total" in all_text
    assert "CO–PO MAPPING" in all_text
    assert pdf[0].get_drawings()
    pdf.close()

    word = Document(BytesIO(render_curriculum_docx(**arguments)))
    assert word.sections[0].page_width.inches == 8.5
    assert word.sections[0].page_height.inches == 11
    assert "Test Programme" in word.sections[0].header.paragraphs[0].text
    assert "ABC101" in "\n".join(
        cell.text
        for table in word.tables
        for row in table.rows
        for cell in row.cells
    )
    assert "w:pgBorders" in word.sections[0]._sectPr.xml
    assert " PAGE " in word.sections[0].footer._element.xml
    assert len(word.element.body.xpath('.//w:br[@w:type="page"]')) == 2


def test_custom_sample_sections_and_tables_render_in_sample_order():
    content = _curriculum_content()
    content["document_sections"] = [
        {
            "title": "Admission requirements",
            "content": "Applicants must meet the programme entry criteria.",
            "items": ["Provide prior academic records."],
            "table_headers": ["Requirement", "Evidence"],
            "table_rows": [["Prior study", "Official transcript"]],
            "subsections": [{
                "title": "International applicants",
                "content": "International records are reviewed for equivalence.",
                "items": [],
                "table_headers": [],
                "table_rows": [],
            }],
        },
        {
            "title": "Assessment framework",
            "content": "Assessment combines formative and summative methods.",
            "items": [],
            "table_headers": [],
            "table_rows": [],
            "subsections": [],
        },
    ]
    content["semesters"][0]["courses"][0]["syllabus_sections"] = [{
        "title": "Performance Criteria",
        "content": "Course performance is evaluated against explicit criteria.",
        "items": [],
        "table_headers": ["Criterion", "Standard"],
        "table_rows": [["Analysis", "Evidence-based reasoning"]],
    }]
    sample_structure = {
        "section_order": [
            "Admission requirements",
            "Programme Overview",
            "Course Structure",
            "Detailed Syllabi",
            "Assessment framework",
        ],
        "syllabus_sections": ["Performance Criteria", "Learning Objectives"],
        "semester_table_columns": ["Paper Title", "Course Code", "Credits", "L-T-P"],
    }

    section_order = _document_sections(sample_structure)
    assert [label for label, _key in section_order] == sample_structure["section_order"]
    assert [key for _label, key in section_order] == [
        "custom:Admission requirements",
        "programme_overview",
        "semesters",
        "detailed_syllabi",
        "custom:Assessment framework",
    ]

    arguments = {
        "title": "Test Curriculum",
        "university": "Test University",
        "programme": "Test Programme",
        "academic_year": "2025-2026",
        "version_number": 1,
        "content": content,
        "sample_structure": sample_structure,
    }
    pdf = pymupdf.open(stream=render_curriculum_pdf(**arguments), filetype="pdf")
    pdf_text = "\n".join(page.get_text() for page in pdf).replace("\xa0", " ").replace("\xad", "-")
    for expected in (
        "Applicants must meet the programme entry criteria.",
        "International applicants",
        "Official transcript",
        "Course performance is evaluated against explicit criteria.",
        "Evidence-based reasoning",
    ):
        assert expected in pdf_text
    pdf.close()

    word = Document(BytesIO(render_curriculum_docx(**arguments)))
    docx_text = "\n".join(
        [paragraph.text for paragraph in word.paragraphs]
        + [cell.text for table in word.tables for row in table.rows for cell in row.cells]
    )
    for expected in (
        "Applicants must meet the programme entry criteria.",
        "International applicants",
        "Official transcript",
        "Course performance is evaluated against explicit criteria.",
        "Evidence-based reasoning",
    ):
        assert expected in docx_text


def test_sample_structure_validation_rejects_missing_custom_root_and_syllabus_sections():
    content = _curriculum_content()
    content.pop("credit_distribution")
    curriculum = GeneratedCurriculumContent.model_validate(content)
    sample_structure = {
        "section_order": ["Programme Overview", "Admission requirements"],
        "syllabus_sections": ["Performance Criteria"],
    }

    try:
        validate_sample_document_structure(curriculum, sample_structure)
    except HTTPException as exc:
        assert "Admission requirements" in str(exc.detail)
        assert "Performance Criteria (course ABC101)" in str(exc.detail)
    else:
        raise AssertionError("Expected missing sample sections to fail validation.")


def test_builtin_layout_templates_change_pdf_and_docx_formatting():
    for template_style in CURRICULUM_TEMPLATE_STYLES.values():
        arguments = {
            "title": "Test Curriculum",
            "university": "Test University",
            "programme": "Test Programme",
            "academic_year": "2025-2026",
            "version_number": 1,
            "content": _curriculum_content(),
            "template_style": template_style,
        }
        pdf = pymupdf.open(stream=render_curriculum_pdf(**arguments), filetype="pdf")
        assert round(pdf[0].rect.width) == round(template_style["page_width"])
        assert round(pdf[0].rect.height) == round(template_style["page_height"])
        pdf.close()

        word = Document(BytesIO(render_curriculum_docx(**arguments)))
        assert round(word.sections[0].page_width.inches * 72) == round(template_style["page_width"])
        assert round(word.sections[0].page_height.inches * 72) == round(template_style["page_height"])
        assert word.styles["Normal"].font.name == template_style["body_font"]


def test_pdf_paragraph_uses_remaining_page_space_before_breaking():
    writer = _CurriculumPdfWriter(
        style=DEFAULT_CURRICULUM_TEMPLATE_STYLE,
        programme="Test Programme",
        university="Test University",
        academic_year="2025-2026",
        version_number=1,
    )
    writer.new_page()
    writer.y = writer.bottom - 20
    writer.paragraph("First line.\nSecond line.", after=0)

    pdf = pymupdf.open(stream=writer.close(), filetype="pdf")
    page_text = [page.get_text().replace("\xa0", " ") for page in pdf]
    assert "First line." in page_text[0]
    assert "Second line." in page_text[1]
    pdf.close()


def test_curriculum_generation_creates_ten_illustrations_and_reports_progress(monkeypatch):
    requests = []

    async def fake_generate_illustration(*, model, prompt, aspect_ratio):
        requests.append((model, prompt, aspect_ratio))
        return {
            "mime_type": "image/jpeg",
            "data": base64.b64encode(b"image-bytes").decode("ascii"),
        }

    monkeypatch.setattr(
        curriculum_generation,
        "_generate_curriculum_illustration",
        fake_generate_illustration,
    )
    progress = []

    illustrations = asyncio.run(
        curriculum_generation.generate_curriculum_illustrations(
            model="test-image-model",
            programme={"programme_name": "Test Programme"},
            content=_curriculum_content(),
            on_progress=lambda completed, total: progress.append((completed, total)),
        )
    )

    assert len(illustrations) == 10
    assert [item["placement"] for item in illustrations].count("cover") == 1
    assert [item["placement"] for item in illustrations].count("header_footer") == 1
    assert [item["placement"] for item in illustrations].count("course") == 1
    assert len([item for item in illustrations if item["placement"] == "section"]) == 7
    assert all(request[0] == "test-image-model" for request in requests)
    assert progress == [(index, 10) for index in range(1, 11)]


def test_gemini_illustration_request_extracts_and_validates_image_payload(monkeypatch):
    image_data = base64.b64encode(b"generated-image").decode("ascii")
    requests = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "output_image": {
                    "mime_type": "image/jpeg",
                    "data": image_data,
                }
            }

    class FakeAsyncClient:
        def __init__(self, *, timeout):
            assert timeout == 180

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, headers, json):
            requests.append((url, headers, json))
            return FakeResponse()

    monkeypatch.setattr(curriculum_generation.settings, "gemini_api_key", "test-api-key")
    monkeypatch.setattr(curriculum_generation.httpx, "AsyncClient", FakeAsyncClient)

    image = asyncio.run(
        curriculum_generation._generate_curriculum_illustration(
            model="test-image-model",
            prompt="Create an academic illustration.",
            aspect_ratio="16:9",
        )
    )

    assert len(requests) == 1
    url, headers, payload = requests[0]
    assert url.endswith("/v1beta/interactions")
    assert headers["x-goog-api-key"] == "test-api-key"
    assert payload["model"] == "test-image-model"
    assert payload["response_format"]["aspect_ratio"] == "16:9"
    assert payload["response_format"]["mime_type"] == "image/jpeg"
    assert payload["store"] is False
    assert base64.b64decode(image["data"]) == b"generated-image"


def test_pdf_and_docx_embed_generated_curriculum_illustrations():
    image_document = pymupdf.open()
    image_page = image_document.new_page(width=64, height=48)
    image_page.draw_rect(pymupdf.Rect(0, 0, 64, 48), color=(0.1, 0.3, 0.5), fill=(0.1, 0.3, 0.5))
    encoded_image = base64.b64encode(image_page.get_pixmap().tobytes("png")).decode("ascii")
    image_document.close()

    content = _curriculum_content()
    content["_generated_illustrations"] = [
        {
            "placement": placement,
            "section_key": section_key,
            "course_code": course_code,
            "caption": caption,
            "mime_type": "image/png",
            "data": encoded_image,
        }
        for placement, section_key, course_code, caption in (
            ("cover", None, None, None),
            ("header_footer", None, None, None),
            ("section", "programme_overview", None, "Programme overview"),
            ("course", None, "ABC101", "Academic Foundations"),
        )
    ]
    arguments = {
        "title": "Test Curriculum",
        "university": "Test University",
        "programme": "Test Programme",
        "academic_year": "2025-2026",
        "version_number": 1,
        "content": content,
    }

    pdf = pymupdf.open(stream=render_curriculum_pdf(**arguments), filetype="pdf")
    assert sum(len(page.get_images()) for page in pdf) >= 4
    pdf.close()

    word = Document(BytesIO(render_curriculum_docx(**arguments)))
    assert len(word.inline_shapes) == 3
    assert word.sections[0].header._element.xpath(".//w:drawing")
    assert word.sections[0].footer._element.xpath(".//w:drawing")
