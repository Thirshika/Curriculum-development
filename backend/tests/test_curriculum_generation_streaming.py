import asyncio
import json

import pytest
from pydantic import BaseModel

from app.curriculum_generation import _generate_structured_response
from app.routers.ai_generation import apply_curriculum_edit_operations


def test_structured_generation_consumes_gemini_stream_chunks(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "gemini_api_key", "test-api-key")

    class Output(BaseModel):
        name: str

    class StreamResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            chunks = [
                {"candidates": [{"content": {"parts": [{"text": '{"name":"Found'}]}}]},
                {"candidates": [{
                    "content": {"parts": [{"text": 'ations"}'}]},
                    "finishReason": "STOP",
                }]},
            ]
            for chunk in chunks:
                yield f"data: {json.dumps(chunk)}"

    class StreamContext:
        async def __aenter__(self):
            return StreamResponse()

        async def __aexit__(self, *_args):
            return None

    class FakeAsyncClient:
        def __init__(self, timeout):
            assert timeout == 300

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def stream(self, method, url, *, params, headers, json):
            assert method == "POST"
            assert url.endswith(":streamGenerateContent")
            assert params == {"alt": "sse"}
            assert headers == {"x-goog-api-key": "test-api-key"}
            assert json["generationConfig"]["responseMimeType"] == "application/json"
            return StreamContext()

    monkeypatch.setattr("app.curriculum_generation.httpx.AsyncClient", FakeAsyncClient)
    streamed_deltas = []
    result = asyncio.run(_generate_structured_response(
        model="gemini-test",
        system_prompt="Generate structured curriculum output.",
        user_prompt="Create one object.",
        response_model=Output,
        max_output_tokens=100,
        on_text_delta=streamed_deltas.append,
    ))

    assert result.name == "Foundations"
    assert streamed_deltas == ['{"name":"Found', 'ations"}']


def test_curriculum_edits_preserve_unmodified_fields_and_reject_private_paths():
    original = {
        "programme_overview": "Keep this unchanged.",
        "semesters": [{
            "semester_number": 1,
            "title": "Foundations",
            "courses": [{
                "course_code": "BUS101",
                "title": "Business Basics",
                "credits": "3",
            }],
        }],
    }

    updated = apply_curriculum_edit_operations(original, [
        {"op": "replace", "path": "/semesters/0/courses/0/credits", "value": "4"},
    ])

    assert updated["programme_overview"] == original["programme_overview"]
    assert updated["semesters"][0]["courses"][0]["title"] == "Business Basics"
    assert updated["semesters"][0]["courses"][0]["credits"] == "4"
    assert original["semesters"][0]["courses"][0]["credits"] == "3"

    with pytest.raises(ValueError, match="protected"):
        apply_curriculum_edit_operations(original, [
            {"op": "replace", "path": "/_generated_illustrations", "value": []},
        ])
