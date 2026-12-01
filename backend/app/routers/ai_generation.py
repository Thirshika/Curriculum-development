import logging
import re
import uuid
import asyncio
import json
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import and_, cast, or_
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.types import String as SqlString
from starlette.responses import StreamingResponse

from app.config import settings
from app.curriculum_exports import (
    render_ai_reply_docx,
    render_ai_reply_pdf,
    render_curriculum_docx,
    render_curriculum_pdf,
)
from app.curriculum_generation import (
    build_credit_distribution,
    chat_with_ai,
    generate_curriculum_with_gemini,
    stream_chat_with_ai,
    validate_curriculum,
)
from app.dependencies import DbSession, require_role
from app.models import (
    AIChatSession,
    CurriculumGenerationJob,
    Programme,
    RegulatoryDocument,
    RegulatoryDocumentStatus,
    RegulatoryRule,
    RuleVerificationStatus,
    User,
    UserRole,
    utc_now,
)
from app.regulatory import extract_pdf_pages
from app.routers.courses import programme_courses
from app.routers.credit_table import get_programme_credit_table
from app.schemas import (
    CurriculumChatRequest,
    CurriculumChatResponse,
    AIChatTitleUpdate,
    AIChatDetail,
    CurriculumChatExportRequest,
    AIChatSummary,
    CurriculumDraftContent,
    CurriculumGenerationResponse,
    CurriculumGenerationProgress,
    GeneratedCurriculumContent,
)

router = APIRouter(prefix="/api/ai-generation", tags=["ai-generation"])
AdminUser = Annotated[User, Depends(require_role(UserRole.ADMIN))]
MAX_SAMPLE_TEXT_CHARS = 1_000_000
logger = logging.getLogger(__name__)


def programme_chat_context(db: DbSession, programme_id: uuid.UUID | None) -> dict | None:
    if programme_id is None:
        return None
    programme = programme_query(db, programme_id)
    if programme is None:
        raise HTTPException(status_code=404, detail="Programme not found")
    courses = [
        course
        for course in programme_courses(db, programme)
        if course.status in {"active", "draft"}
    ]
    credit_table = get_programme_credit_table(db, programme)
    regulatory_rules = (
        db.query(RegulatoryRule)
        .join(RegulatoryDocument)
        .filter(
            RegulatoryDocument.status == RegulatoryDocumentStatus.READY,
            RegulatoryRule.verification_status != RuleVerificationStatus.REJECTED,
            or_(
                RegulatoryDocument.programme_level == programme.level.value,
                and_(
                    RegulatoryDocument.programme_level.is_(None),
                    RegulatoryDocument.applicability.ilike("all applicable programmes"),
                ),
            ),
            or_(
                RegulatoryDocument.university_id.is_(None),
                RegulatoryDocument.university_id == programme.university_id,
            ),
        )
        .order_by(RegulatoryRule.created_at.desc())
        .limit(20)
        .all()
    )
    return {
        "institution": {
            "university": programme.university.name,
            "programme_name": programme.name,
            "degree_type": programme.degree_type,
            "specialization": programme.specialization,
            "academic_year": programme.academic_year,
            "level": programme.level.value,
            "duration_years": str(programme.duration_years),
            "semester_count": programme.semester_count,
            "qualification_level": programme.qualification_level,
        },
        "courses_by_semester": [
            {
                "semester": course.semester,
                "course_code": course.course_code,
                "subject": course.name,
                "category": course.category,
                "credits": str(course.credits),
            }
            for course in courses
        ],
        "credit_requirements": (
            credit_table.model_dump(mode="json") if credit_table is not None else None
        ),
        "regulatory_guidelines": [
            {
                "document": rule.document.title,
                "issuing_authority": rule.document.issuing_authority,
                "year": rule.document.year,
                "clause": rule.clause,
                "page": rule.page_number,
                "rule_type": rule.rule_type,
                "verification_status": rule.verification_status.value,
                "text": rule.text[:1200],
            }
            for rule in regulatory_rules
        ],
        "programme_summary": {
            "core_courses": sum(1 for course in courses if course.category.lower() == "core"),
            "elective_courses": sum(1 for course in courses if course.category.lower() == "elective"),
            "total_courses": len(courses),
        },
        "application_data_source": [
            "programme record",
            "course library",
            "credit table",
            "regulatory rules",
            "conversation history",
        ],
    }


@router.post("/chat", response_model=CurriculumChatResponse)
async def curriculum_chat(
    payload: CurriculumChatRequest,
    db: DbSession,
    admin: AdminUser,
) -> CurriculumChatResponse:
    chat_session = None
    if payload.chat_id is not None:
        chat_session = (
            db.query(AIChatSession)
            .filter(AIChatSession.id == payload.chat_id, AIChatSession.user_id == admin.id)
            .first()
        )
        if chat_session is None:
            raise HTTPException(status_code=404, detail="Chat not found.")

    programme_context = programme_chat_context(db, payload.programme_id)

    reply = await chat_with_ai(
        messages=[{"role": message.role, "content": message.content} for message in payload.messages],
        programme_context=programme_context,
        attachments=[attachment.model_dump() for attachment in payload.attachments],
    )
    if chat_session is None:
        first_user_message = next(message.content.strip() for message in payload.messages if message.role == "user")
        chat_session = AIChatSession(
            user_id=admin.id,
            title=first_user_message[:120] or "New chat",
            programme_id=payload.programme_id,
        )
    chat_session.messages = [
        message.model_dump(mode="json") for message in payload.messages[-39:]
    ] + [{"role": "assistant", "content": reply, "attachments": []}]
    chat_session.programme_id = payload.programme_id
    chat_session.updated_at = utc_now()
    db.add(chat_session)
    db.commit()
    db.refresh(chat_session)
    return CurriculumChatResponse(reply=reply, chat_id=chat_session.id)


@router.post("/chat/stream")
async def curriculum_chat_stream(
    payload: CurriculumChatRequest,
    db: DbSession,
    admin: AdminUser,
) -> StreamingResponse:
    if not settings.gemini_api_key:
        raise HTTPException(status_code=503, detail="GEMINI_API_KEY is not configured on the backend.")

    chat_session = None
    if payload.chat_id is not None:
        chat_session = (
            db.query(AIChatSession)
            .filter(AIChatSession.id == payload.chat_id, AIChatSession.user_id == admin.id)
            .first()
        )
        if chat_session is None:
            raise HTTPException(status_code=404, detail="Chat not found.")

    programme_context = programme_chat_context(db, payload.programme_id)
    if chat_session is None:
        first_user_message = next(message.content.strip() for message in payload.messages if message.role == "user")
        chat_session = AIChatSession(
            user_id=admin.id,
            title=first_user_message[:120] or "New chat",
            programme_id=payload.programme_id,
        )
    saved_messages = [message.model_dump(mode="json") for message in payload.messages[-39:]]
    chat_session.messages = saved_messages
    chat_session.programme_id = payload.programme_id
    chat_session.updated_at = utc_now()
    db.add(chat_session)
    db.commit()
    db.refresh(chat_session)

    async def stream_events():
        reply_parts: list[str] = []
        completed = False
        yield f"data: {json.dumps({'type': 'start', 'chat_id': str(chat_session.id)})}\n\n"
        try:
            async for event in stream_chat_with_ai(
                messages=[{"role": message.role, "content": message.content} for message in payload.messages],
                programme_context=programme_context,
                attachments=[attachment.model_dump() for attachment in payload.attachments],
            ):
                if event["type"] == "delta":
                    reply_parts.append(event["text"])
                elif event["type"] == "complete":
                    reply = "".join(reply_parts)
                    chat_session.messages = saved_messages + [{
                        "role": "assistant",
                        "content": reply,
                        "attachments": [],
                    }]
                    chat_session.messages = chat_session.messages[-40:]
                    chat_session.updated_at = utc_now()
                    db.add(chat_session)
                    db.commit()
                    completed = True
                    event["chat_id"] = str(chat_session.id)
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except HTTPException as exc:
            yield f"data: {json.dumps({'type': 'error', 'detail': exc.detail}, ensure_ascii=False)}\n\n"
        finally:
            partial_reply = "".join(reply_parts)
            if not completed and partial_reply.strip():
                chat_session.messages = saved_messages + [{
                    "role": "assistant",
                    "content": partial_reply,
                    "attachments": [],
                }]
                chat_session.messages = chat_session.messages[-40:]
                chat_session.updated_at = utc_now()
                db.add(chat_session)
                db.commit()

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/chat/export")
def download_ai_chat_reply(
    payload: CurriculumChatExportRequest,
    _admin: AdminUser,
    file_format: Literal["docx", "pdf"] = Query(alias="format"),
) -> Response:
    if file_format == "docx":
        content = render_ai_reply_docx(payload.content)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        content = render_ai_reply_pdf(payload.content)
        media_type = "application/pdf"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="curriculum-ai-reply.{file_format}"'},
    )


@router.get("/chats", response_model=list[AIChatSummary])
def list_chat_sessions(
    db: DbSession,
    admin: AdminUser,
    limit: int = Query(default=30, ge=1, le=100),
    search: str | None = Query(default=None, max_length=120),
) -> list[AIChatSummary]:
    query = db.query(AIChatSession).filter(AIChatSession.user_id == admin.id)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                AIChatSession.title.ilike(pattern),
                cast(AIChatSession.messages, SqlString).ilike(pattern),
            )
        )
    sessions = query.order_by(AIChatSession.updated_at.desc()).limit(limit).all()
    return [
        AIChatSummary(
            id=session.id,
            title=session.title,
            programme_id=session.programme_id,
            updated_at=session.updated_at,
        )
        for session in sessions
    ]


@router.get("/chats/{chat_id}", response_model=AIChatDetail)
def get_chat_session(
    chat_id: uuid.UUID,
    db: DbSession,
    admin: AdminUser,
) -> AIChatDetail:
    session = (
        db.query(AIChatSession)
        .filter(AIChatSession.id == chat_id, AIChatSession.user_id == admin.id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return AIChatDetail(
        id=session.id,
        title=session.title,
        programme_id=session.programme_id,
        updated_at=session.updated_at,
        messages=session.messages,
    )


@router.patch("/chats/{chat_id}", response_model=AIChatSummary)
def rename_chat_session(
    chat_id: uuid.UUID,
    payload: AIChatTitleUpdate,
    db: DbSession,
    admin: AdminUser,
) -> AIChatSummary:
    session = (
        db.query(AIChatSession)
        .filter(AIChatSession.id == chat_id, AIChatSession.user_id == admin.id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Chat not found.")
    session.title = payload.title
    session.updated_at = utc_now()
    db.add(session)
    db.commit()
    db.refresh(session)
    return AIChatSummary(
        id=session.id,
        title=session.title,
        programme_id=session.programme_id,
        updated_at=session.updated_at,
    )


@router.delete("/chats/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_chat_session(
    chat_id: uuid.UUID,
    db: DbSession,
    admin: AdminUser,
) -> Response:
    session = (
        db.query(AIChatSession)
        .filter(AIChatSession.id == chat_id, AIChatSession.user_id == admin.id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Chat not found.")
    db.delete(session)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def programme_query(db: DbSession, programme_id: uuid.UUID) -> Programme | None:
    return db.query(Programme).filter(Programme.id == programme_id).first()


def generation_response(job: CurriculumGenerationJob) -> CurriculumGenerationResponse:
    stored_curriculum = job.curriculum if isinstance(job.curriculum, dict) else {}
    progress_data = stored_curriculum.get("_progress")
    return CurriculumGenerationResponse(
        id=job.id,
        programme_id=job.programme_id,
        status=job.status,
        model=job.model,
        curriculum=job.curriculum if job.status == "completed" else None,
        progress=CurriculumGenerationProgress.model_validate(progress_data) if progress_data else None,
        failure_reason=job.failure_reason,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def response_content(curriculum: GeneratedCurriculumContent) -> dict:
    payload = curriculum.model_dump(mode="json")
    payload["credit_distribution"] = build_credit_distribution(curriculum)
    return payload


def validate_course_library(
    curriculum: GeneratedCurriculumContent,
    course_library: list[dict],
) -> None:
    expected_courses = {course["course_code"].casefold(): course for course in course_library}
    generated_courses = [
        (semester.semester_number, course)
        for semester in curriculum.semesters
        for course in semester.courses
    ]
    generated_codes = [course.course_code.casefold() for _, course in generated_courses]
    if len(generated_codes) != len(set(generated_codes)) or set(generated_codes) != set(expected_courses):
        raise ValueError("Generated courses must exactly match the courses configured in Course Library.")

    for semester_number, course in generated_courses:
        source = expected_courses[course.course_code.casefold()]
        if (
            course.course_code != source["course_code"]
            or semester_number != source["semester"]
            or course.title != source["title"]
            or course.category != source["category"]
            or course.credits != Decimal(source["credits"])
            or course.lecture_hours != Decimal(source["lecture_hours"])
            or course.tutorial_hours != Decimal(source["tutorial_hours"])
            or course.practical_hours != Decimal(source["practical_hours"])
        ):
            raise ValueError(
                f"Generated details for {course.course_code} must match Course Library, including its semester, credits, and L-T-P hours."
            )


def validate_course_credit_rules(course_library: list[dict], credit_table: dict | None) -> None:
    if not credit_table:
        return
    category_totals: dict[str, Decimal] = {}
    semester_totals: dict[int, Decimal] = {}
    semester_category_totals: dict[tuple[int, str], Decimal] = {}
    total_credits = Decimal("0")
    for course in course_library:
        credits = Decimal(str(course["credits"]))
        category = course["category"].casefold()
        semester = int(course["semester"])
        total_credits += credits
        category_totals[category] = category_totals.get(category, Decimal("0")) + credits
        semester_totals[semester] = semester_totals.get(semester, Decimal("0")) + credits
        key = (semester, category)
        semester_category_totals[key] = semester_category_totals.get(key, Decimal("0")) + credits

    violations: list[str] = []
    checked_category_minimums: set[str] = set()
    for row in credit_table.get("rows", []):
        scope_type = row.get("scope_type")
        category = row.get("category")
        semester = row.get("semester")
        minimum = Decimal(str(row["minimum"])) if row.get("minimum") is not None else None
        maximum = Decimal(str(row["maximum"])) if row.get("maximum") is not None else None
        target = Decimal("0")
        label = "programme total"
        if scope_type == "category" and category:
            category_key = category.casefold()
            label = f"{category} credits"
            target = category_totals.get(category_key, Decimal("0"))
            if minimum is not None and category_key not in checked_category_minimums:
                checked_category_minimums.add(category_key)
                if target < minimum:
                    violations.append(f"{label} are below the minimum of {minimum}.")
            if semester is not None and maximum is not None:
                semester_target = semester_category_totals.get((int(semester), category_key), Decimal("0"))
                if semester_target > maximum:
                    violations.append(
                        f"{category} credits in semester {semester} exceed the maximum of {maximum}."
                    )
                continue
        elif scope_type == "semester" and semester is not None:
            target = semester_totals.get(int(semester), Decimal("0"))
            label = f"semester {semester} credits"
        elif scope_type == "total":
            target = total_credits
        else:
            continue
        if minimum is not None and scope_type != "category" and target < minimum:
            violations.append(f"{label} are below the minimum of {minimum}.")
        if maximum is not None and target > maximum:
            violations.append(f"{label} exceed the maximum of {maximum}.")
    if violations:
        raise ValueError("Course Library credits do not satisfy the configured credit rules: " + " ".join(violations))


def _run_generation_job(job_id: uuid.UUID, database_bind: Engine) -> None:
    session_factory = sessionmaker(bind=database_bind, autoflush=False, expire_on_commit=False)
    with session_factory() as db:
        job = db.get(CurriculumGenerationJob, job_id)
        if job is None or job.status != "generating":
            return
        stored_state = job.curriculum if isinstance(job.curriculum, dict) else {}
        generation_state = stored_state.get("_generation_state")
        if not isinstance(generation_state, dict):
            job.status = "failed"
            job.failure_reason = "The saved generation request is incomplete. Start a new curriculum generation."
            db.commit()
            return

        def save_progress(event: dict) -> None:
            job.curriculum = {
                "_generation_state": generation_state,
                "_progress": {
                    "stage": event["stage"],
                    "completed_semesters": event["completed_semesters"],
                    "total_semesters": event["total_semesters"],
                    "current_semester": event["current_semester"],
                    "message": event["message"],
                },
                "_partial_curriculum": event["partial_curriculum"],
            }
            db.commit()

        try:
            generated = asyncio.run(
                generate_curriculum_with_gemini(
                    model=job.model,
                    programme=generation_state["programme"],
                    course_library=generation_state["course_library"],
                    credit_table=generation_state["credit_table"],
                    sample_curriculum=generation_state["sample_curriculum"],
                    on_progress=save_progress,
                )
            )
            programme = db.get(Programme, job.programme_id)
            if programme is None:
                raise ValueError("The programme was deleted before generation completed.")
            validate_curriculum(generated, semester_count=programme.semester_count)
            validate_course_library(generated, generation_state["course_library"])
            validate_course_credit_rules(generation_state["course_library"], generation_state["credit_table"])
            final_content = CurriculumDraftContent.model_validate(response_content(generated))
        except HTTPException as exc:
            job.status = "failed"
            job.failure_reason = str(exc.detail)
        except (ValueError, ValidationError) as exc:
            job.status = "failed"
            job.failure_reason = f"The generated curriculum failed validation: {exc}"
        except Exception:
            logger.exception("Unexpected error while generating curriculum job %s", job_id)
            job.status = "failed"
            job.failure_reason = "An unexpected error occurred during curriculum generation. Please try again."
        else:
            job.status = "completed"
            job.curriculum = final_content.model_dump(mode="json")
            job.failure_reason = None
            job.regulatory_references = []
            job.validation_status = "not_run"
            job.validation_checks = []
        db.commit()


@router.post(
    "/programmes/{programme_id}",
    response_model=CurriculumGenerationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def generate_programme_curriculum(
    programme_id: uuid.UUID,
    db: DbSession,
    admin: AdminUser,
    background_tasks: BackgroundTasks,
    sample_curriculum: UploadFile | None = File(default=None),
) -> CurriculumGenerationResponse:
    if not settings.gemini_api_key:
        raise HTTPException(
            status_code=503,
            detail="Curriculum generation is unavailable until GEMINI_API_KEY is configured on the backend.",
        )
    programme = programme_query(db, programme_id)
    if programme is None:
        raise HTTPException(status_code=404, detail="Programme not found")
    if programme.status != "active":
        raise HTTPException(status_code=409, detail="Activate this programme before generating a curriculum.")
    sample_curriculum_text = None
    if sample_curriculum is not None:
        if not sample_curriculum.filename or sample_curriculum.filename.rsplit(".", 1)[-1].lower() != "pdf":
            raise HTTPException(status_code=415, detail="The sample curriculum must be a PDF file.")
        sample_pdf = await sample_curriculum.read(settings.regulatory_max_upload_bytes + 1)
        if len(sample_pdf) > settings.regulatory_max_upload_bytes:
            raise HTTPException(status_code=413, detail="The sample curriculum PDF exceeds the upload size limit.")
        if not sample_pdf.startswith(b"%PDF-"):
            raise HTTPException(status_code=415, detail="The uploaded sample is not a valid PDF.")
        try:
            pages = extract_pdf_pages(sample_pdf)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        sample_curriculum_text = "\n\n".join(
            f"[Page {page_number}]\n{page_text}"
            for page_number, page_text in enumerate(pages, start=1)
        ).strip()
        if not sample_curriculum_text:
            raise HTTPException(
                status_code=422,
                detail="No selectable text was found in the sample PDF. Upload a text-based PDF.",
            )
        if len(sample_curriculum_text) > MAX_SAMPLE_TEXT_CHARS:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"The sample curriculum PDF exceeds the {MAX_SAMPLE_TEXT_CHARS:,}-character analysis limit."
                ),
            )

    library_papers = [
        course
        for course in programme_courses(db, programme)
        if course.status in {"active", "draft"}
    ]
    if not library_papers:
        raise HTTPException(
            status_code=409,
            detail="Add courses to this programme in Course Library before generating its curriculum.",
        )

    programme_input = {
        "university": programme.university.name,
        "programme_name": programme.name,
        "degree_type": programme.degree_type,
        "specialization": programme.specialization,
        "level": programme.level.value,
        "duration_years": str(programme.duration_years),
        "semester_count": programme.semester_count,
        "academic_year": programme.academic_year,
        "qualification_level": programme.qualification_level,
    }
    course_library = [
        {
            "course_code": course.course_code,
            "title": course.name,
            "category": course.category,
            "semester": course.semester,
            "credits": str(course.credits),
            "lecture_hours": str(course.lecture_hours),
            "tutorial_hours": str(course.tutorial_hours),
            "practical_hours": str(course.practical_hours),
            "description": course.description,
            "objectives": course.objectives or [],
            "prerequisites": course.prerequisites or [],
            "learning_resources": [],
        }
        for course in library_papers
    ]
    credit_table_response = get_programme_credit_table(db, programme)
    credit_table = (
        credit_table_response.model_dump(mode="json")
        if credit_table_response is not None
        else None
    )
    try:
        validate_course_credit_rules(course_library, credit_table)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    generation_state = {
        "programme": programme_input,
        "course_library": course_library,
        "credit_table": credit_table,
        "sample_curriculum": sample_curriculum_text,
    }
    job = CurriculumGenerationJob(
        programme_id=programme.id,
        created_by=admin.id,
        status="generating",
        model=settings.gemini_model,
        curriculum={
            "_generation_state": generation_state,
            "_progress": {
                "stage": "queued",
                "completed_semesters": 0,
                "total_semesters": programme.semester_count,
                "current_semester": None,
                "message": "The complete curriculum is queued for generation.",
            },
            "_partial_curriculum": None,
        },
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(_run_generation_job, job.id, db.get_bind())
    return generation_response(job)


@router.get(
    "/programmes/{programme_id}",
    response_model=list[CurriculumGenerationResponse],
)
def list_programme_generations(
    programme_id: uuid.UUID,
    db: DbSession,
    _admin: AdminUser,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[CurriculumGenerationResponse]:
    if db.query(Programme.id).filter(Programme.id == programme_id).first() is None:
        raise HTTPException(status_code=404, detail="Programme not found")
    jobs = (
        db.query(CurriculumGenerationJob)
        .filter(CurriculumGenerationJob.programme_id == programme_id)
        .order_by(CurriculumGenerationJob.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return [generation_response(job) for job in jobs]


@router.get("/{job_id}", response_model=CurriculumGenerationResponse)
def get_generation(
    job_id: uuid.UUID,
    db: DbSession,
    _admin: AdminUser,
) -> CurriculumGenerationResponse:
    job = db.get(CurriculumGenerationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Curriculum generation job not found")
    return generation_response(job)


@router.get("/{job_id}/export")
def export_generated_curriculum(
    job_id: uuid.UUID,
    db: DbSession,
    _admin: AdminUser,
    file_format: Literal["docx", "pdf"] = Query(alias="format"),
) -> Response:
    job = db.get(CurriculumGenerationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Curriculum generation job not found")
    if job.status != "completed" or not job.curriculum:
        raise HTTPException(status_code=409, detail="Only completed curricula can be exported.")
    programme = programme_query(db, job.programme_id)
    if programme is None:
        raise HTTPException(status_code=404, detail="Programme not found")
    details = {
        "title": f"{programme.name} Curriculum",
        "university": programme.university.name,
        "programme": programme.name,
        "academic_year": programme.academic_year,
        "version_number": 1,
        "content": job.curriculum,
    }
    if file_format == "docx":
        content = render_curriculum_docx(**details)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        suffix = "docx"
    else:
        content = render_curriculum_pdf(**details)
        media_type = "application/pdf"
        suffix = "pdf"
    safe_title = re.sub(r"[^A-Za-z0-9._-]+", "-", programme.name).strip("-") or "curriculum"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_title}-curriculum.{suffix}"'},
    )


@router.patch("/{job_id}", response_model=CurriculumGenerationResponse)
def update_generation(
    job_id: uuid.UUID,
    payload: CurriculumDraftContent,
    db: DbSession,
    _admin: AdminUser,
) -> CurriculumGenerationResponse:
    job = db.get(CurriculumGenerationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Curriculum generation job not found")
    if job.status != "completed" or not job.curriculum:
        raise HTTPException(status_code=409, detail="Only completed curriculum drafts can be edited.")
    programme = programme_query(db, job.programme_id)
    generated = GeneratedCurriculumContent.model_validate(payload.model_dump(exclude={"credit_distribution"}))
    try:
        validate_curriculum(generated, semester_count=programme.semester_count)
        final_content = CurriculumDraftContent.model_validate(response_content(generated))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    job.curriculum = final_content.model_dump(mode="json")
    job.regulatory_references = []
    job.validation_status = "not_run"
    job.validation_checks = []
    db.commit()
    db.refresh(job)
    return generation_response(job)
