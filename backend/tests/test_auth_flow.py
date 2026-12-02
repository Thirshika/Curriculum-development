import asyncio
import base64
import json
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
import pymupdf
from docx import Document as WordDocument
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.config import settings
from app.main import app
from app.models import CurriculumGenerationJob, University, User, UserRole
from app.routers import courses as courses_router
from app.schemas import CourseDetailsImportDraft
from app.security import hash_password


@pytest.fixture
def client(tmp_path, monkeypatch):
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(test_engine, "connect")
    def enable_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    TestingSession = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(settings, "review_storage_dir", tmp_path / "reviews")
    monkeypatch.setattr(settings, "regulatory_storage_dir", tmp_path / "regulations")
    Base.metadata.create_all(bind=test_engine)
    university = University(name="ABC University", code="ABC001")
    admin = User(
        email="admin@example.com",
        full_name="Platform Admin",
        password_hash=hash_password("admin-test-password"),
        role=UserRole.ADMIN,
    )
    reviewer = User(
        email="reviewer@example.com",
        full_name="ABC Reviewer",
        password_hash=hash_password("reviewer-test-password"),
        role=UserRole.REVIEWER,
        university_id=university.id,
        must_change_password=True,
    )
    with TestingSession() as db:
        db.add(university)
        db.flush()
        reviewer.university_id = university.id
        db.add_all([admin, reviewer])
        db.commit()

    def override_get_db():
        with TestingSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def test_admin_login_dashboard_and_role_boundaries(client):
    login = client.post(
        "/api/auth/login",
        json={"email": "admin@example.com", "password": "admin-test-password"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "admin"
    assert "curriculum_refresh" in login.cookies

    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    dashboard = client.get("/api/admin/dashboard", headers=headers)
    assert dashboard.status_code == 200
    assert dashboard.json() == {
        "total_universities": 1,
        "reviewer_accounts": 1,
        "total_programmes": 0,
        "total_curricula": 0,
    }
    assert client.get("/api/reviewer/dashboard", headers=headers).status_code == 403


def test_reviewer_is_scoped_and_cannot_access_admin_api(client):
    login = client.post(
        "/api/auth/login",
        json={"email": "reviewer@example.com", "password": "reviewer-test-password"},
    )
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert login.json()["user"]["must_change_password"] is True
    assert client.get("/api/reviewer/dashboard", headers=headers).status_code == 403
    password_change = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={
            "current_password": "reviewer-test-password",
            "new_password": "updated-reviewer-test-password",
        },
    )
    assert password_change.status_code == 200
    dashboard = client.get("/api/reviewer/dashboard", headers=headers)
    assert dashboard.status_code == 200
    assert dashboard.json()["university_name"] == "ABC University"
    assert client.get("/api/admin/dashboard", headers=headers).status_code == 403
    assert client.get("/api/universities", headers=headers).status_code == 403


def test_refresh_rotates_and_logout_revokes_session(client):
    login = client.post(
        "/api/auth/login",
        json={"email": "admin@example.com", "password": "admin-test-password"},
    )
    old_refresh = login.cookies["curriculum_refresh"]
    refreshed = client.post("/api/auth/refresh")
    assert refreshed.status_code == 200
    assert refreshed.cookies["curriculum_refresh"] != old_refresh

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 204
    assert client.post("/api/auth/refresh").status_code == 401


def test_temporary_password_must_be_changed(client):
    login = client.post(
        "/api/auth/login",
        json={"email": "reviewer@example.com", "password": "reviewer-test-password"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    rejected = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "reviewer-test-password", "new_password": "short"},
    )
    assert rejected.status_code == 422

    changed = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={
            "current_password": "reviewer-test-password",
            "new_password": "a-stronger-test-password",
        },
    )
    assert changed.status_code == 200
    assert changed.json()["must_change_password"] is False
    assert client.post(
        "/api/auth/login",
        json={"email": "reviewer@example.com", "password": "a-stronger-test-password"},
    ).status_code == 200


def test_unauthenticated_routes_are_protected(client):
    assert client.get("/api/admin/dashboard").status_code == 401
    assert client.get("/api/reviewer/dashboard").status_code == 401
    assert client.get("/api/universities").status_code == 401
    assert client.get("/api/reviewers").status_code == 401


def test_course_library_saves_programme_and_semester_papers(client):
    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers).json()[0]
    programme_response = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Bachelor of Applied Science",
            "degree_type": "B.Sc.",
            "level": "ug",
            "duration_years": 2,
            "semester_count": 4,
            "academic_year": "2026-2027",
        },
    )
    assert programme_response.status_code == 201
    programme_id = programme_response.json()["id"]
    payload = {
        "course_name": "Applied Science",
        "course_code": "BAS-2026",
        "faculty_school": "Science",
        "department": "Applied Science",
        "description": "A test course for the semester course library.",
        "regulation_year": "2026",
        "academic_year": "2026-2027",
        "effective_from": "2026-08-01",
        "effective_until": "2030-07-31",
        "status": "active",
        "papers": [
            {
                "semester": 1,
                "paper_code": "BAS101",
                "paper_title": "Foundations",
                "paper_type": "Theory",
                "category": "Core",
                "lecture_hours": 3,
                "tutorial_hours": 1,
                "practical_hours": 0,
                "internal_marks": 20,
                "external_marks": 80,
                "credits": 4,
            },
            {
                "semester": 1,
                "paper_code": "BAS102",
                "paper_title": "Minor paper",
                "paper_type": "Theory",
                "category": "Minor (MI)",
                "lecture_hours": 3,
                "tutorial_hours": 1,
                "practical_hours": 0,
                "internal_marks": 20,
                "external_marks": 80,
                "credits": 0,
            },
        ],
    }

    for semester, expected_credits in enumerate([0, 4, 4, 4, 4, 4], start=1):
        credit_default = client.get(
            "/api/courses/credits/default",
            headers=headers,
            params={
                "programme_id": programme_id,
                "category": "Minor (MI)",
                "semester": semester,
            },
        )
        assert credit_default.status_code == 200
        assert Decimal(credit_default.json()["default_credits"]) == Decimal(
            str(expected_credits)
        )

    unconfigured_semester_credit = client.get(
        "/api/courses/credits/default",
        headers=headers,
        params={
            "programme_id": programme_id,
            "category": "Minor (MI)",
            "semester": 7,
        },
    )
    assert unconfigured_semester_credit.status_code == 200
    assert unconfigured_semester_credit.json()["default_credits"] is None
    assert tuple(
        unconfigured_semester_credit.json()[field]
        for field in ("lecture_hours", "tutorial_hours", "practical_hours")
    ) == (None, None, None)

    expected_ltp = {
        "Core (CC)": (3, 1, 0),
        "Minor (MI)": (3, 1, 0),
        "Multidisciplinary (MDC)": (3, 0, 2),
        "AEC": (3, 0, 0),
        "SEC": (1, 0, 4),
        "VAC": (2, 0, 1),
        "Internship (INT)": (0, 0, 8),
    }
    category_semesters = {
        "Core (CC)": (None, 1),
        "Minor (MI)": (1, 2),
        "Multidisciplinary (MDC)": (4, 1),
        "AEC": (3, 1),
        "SEC": (1, 3),
        "VAC": (3, 1),
        "Internship (INT)": (1, 6),
    }
    for paper_category, (empty_semester, populated_semester) in category_semesters.items():
        requests = [(populated_semester, expected_ltp[paper_category])]
        if empty_semester is not None:
            requests.append((empty_semester, (0, 0, 0)))
        for semester, hours in requests:
            ltp_default = client.get(
                "/api/courses/credits/default",
                headers=headers,
                params={
                    "programme_id": programme_id,
                    "category": paper_category,
                    "semester": semester,
                },
            )
            assert ltp_default.status_code == 200
            assert tuple(
                Decimal(ltp_default.json()[field])
                for field in ("lecture_hours", "tutorial_hours", "practical_hours")
            ) == tuple(Decimal(str(hour)) for hour in hours)

    saved = client.put(f"/api/courses/library/{programme_id}", headers=headers, json=payload)
    assert saved.status_code == 200
    assert saved.json()["total_papers"] == 2
    assert Decimal(saved.json()["total_credits"]) == Decimal("4")
    assert Decimal(saved.json()["papers"][0]["total_marks"]) == Decimal("100")
    assert Decimal(saved.json()["papers"][1]["credits"]) == Decimal("0")

    catalogue = client.get("/api/courses/library", headers=headers)
    assert catalogue.status_code == 200
    assert catalogue.json()[0]["course_code"] == "BAS-2026"
    assert catalogue.json()[0]["total_semesters"] == 4

    paper = next(item for item in saved.json()["papers"] if item["paper_code"] == "BAS101")
    minor_paper = next(item for item in saved.json()["papers"] if item["paper_code"] == "BAS102")
    payload["papers"][0]["id"] = paper["id"]
    payload["papers"][1]["id"] = minor_paper["id"]
    payload["papers"][0]["internal_marks"] = 25
    updated = client.put(f"/api/courses/library/{programme_id}", headers=headers, json=payload)
    assert updated.status_code == 200
    assert updated.json()["total_papers"] == 2
    updated_core = next(
        item for item in updated.json()["papers"] if item["paper_code"] == "BAS101"
    )
    assert Decimal(updated_core["total_marks"]) == Decimal("105")

    archived = client.delete(f"/api/courses/library/{programme_id}", headers=headers)
    assert archived.status_code == 204
    archived_catalogue = client.get(
        "/api/courses/library",
        headers=headers,
        params={"status": "archived"},
    )
    assert archived_catalogue.status_code == 200
    assert archived_catalogue.json()[0]["course_code"] == "BAS-2026"


def test_course_library_rejects_papers_outside_programme_semesters(client):
    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers).json()[0]
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Two Semester Programme",
            "degree_type": "Diploma",
            "level": "diploma",
            "duration_years": 1,
            "semester_count": 2,
            "academic_year": "2026-2027",
        },
    )
    assert programme.status_code == 201
    payload = {
        "course_name": "Two Semester Course",
        "course_code": "TSC-1",
        "faculty_school": "School",
        "department": "Department",
        "description": "A programme with two semesters.",
        "regulation_year": "2026",
        "academic_year": "2026-2027",
        "status": "active",
        "papers": [{
            "semester": 3,
            "paper_code": "TSC301",
            "paper_title": "Out of range",
            "paper_type": "Theory",
            "category": "Core",
            "lecture_hours": 3,
            "tutorial_hours": 0,
            "practical_hours": 0,
            "internal_marks": 0,
            "external_marks": 100,
            "credits": 3,
        }],
    }
    response = client.put(
        f"/api/courses/library/{programme.json()['id']}",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 422


def test_course_library_details_import_parses_structured_json(client):
    headers = admin_headers(client)
    source = {
        "course_name": "Applied Biology",
        "course_code": "BIO-2026",
        "papers": [
            {
                "semester": 1,
                "paper_code": "BIO101",
                "paper_title": "Cell Biology",
                "paper_type": "Theory",
                "category": "Core (CC)",
                "lecture_hours": 3,
                "tutorial_hours": 1,
                "practical_hours": 0,
                "internal_marks": 25,
                "external_marks": 75,
                "credits": 4,
            }
        ],
    }

    response = client.post(
        "/api/courses/library/parse-details",
        headers=headers,
        files={"pasted_text": (None, json.dumps(source))},
    )

    assert response.status_code == 200
    draft = response.json()
    assert draft["course_name"] == "Applied Biology"
    assert draft["course_code"] == "BIO-2026"
    assert draft["papers"][0]["paper_code"] == "BIO101"
    assert draft["papers"][0]["semester"] == 1


@pytest.mark.parametrize("source_kind", ["pasted_text", "file"])
def test_course_library_details_import_extracts_text_sources(
    client,
    monkeypatch,
    source_kind,
):
    headers = admin_headers(client)
    source_text = "Bachelor of Applied Science course details"
    parsed = CourseDetailsImportDraft(
        course_name="Applied Science",
        course_code="BAS-2026",
        papers=[
            {
                "semester": 1,
                "paper_code": "BAS101",
                "paper_title": "Foundations",
                "paper_type": "Theory",
                "category": "Core (CC)",
                "credits": "4",
            }
        ],
    )
    received = {}

    async def fake_parse_course_library_details(*, model, source_text):
        received["model"] = model
        received["source_text"] = source_text
        return parsed

    monkeypatch.setattr(
        courses_router,
        "parse_course_library_details",
        fake_parse_course_library_details,
    )
    if source_kind == "pasted_text":
        upload = {"pasted_text": (None, source_text)}
    else:
        upload = {"file": ("course.txt", source_text.encode("utf-8"), "text/plain")}

    response = client.post(
        "/api/courses/library/parse-details",
        headers=headers,
        files=upload,
    )

    assert response.status_code == 200
    assert received["source_text"] == source_text
    assert response.json()["course_code"] == "BAS-2026"
    assert response.json()["papers"][0]["credits"] == "4"


def admin_headers(client):
    login = client.post(
        "/api/auth/login",
        json={"email": "admin@example.com", "password": "admin-test-password"},
    )
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_reviewer_signup_requires_admin_activation_and_uses_reviewer_login(client):
    headers = admin_headers(client)
    created_university = client.post(
        "/api/universities",
        headers=headers,
        json={"name": "Signup University", "code": "SIGNUP001"},
    )
    assert created_university.status_code == 201
    university_id = created_university.json()["id"]

    signup = client.post(
        "/api/auth/signup",
        json={
            "full_name": "New Reviewer",
            "email": "new-reviewer@example.com",
            "password": "a-strong-signup-password",
            "university_id": university_id,
        },
    )
    assert signup.status_code == 201
    assert "administrator must approve" in signup.json()["message"]
    assert client.post(
        "/api/auth/login",
        json={
            "email": "new-reviewer@example.com",
            "password": "a-strong-signup-password",
            "expected_role": "reviewer",
        },
    ).status_code == 401

    reviewer_list = client.get("/api/reviewers", headers=headers)
    assert reviewer_list.status_code == 200
    reviewer = next(item for item in reviewer_list.json() if item["email"] == "new-reviewer@example.com")
    assert reviewer["is_active"] is False
    assert reviewer["username"] == "SIGNUP001"
    activated = client.patch(
        f"/api/reviewers/{reviewer['id']}",
        headers=headers,
        json={"is_active": True},
    )
    assert activated.status_code == 200

    login = client.post(
        "/api/auth/login",
        json={
            "email": "new-reviewer@example.com",
            "password": "a-strong-signup-password",
            "expected_role": "reviewer",
        },
    )
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "reviewer"
    assert client.post(
        "/api/auth/login",
        json={
            "email": "new-reviewer@example.com",
            "password": "a-strong-signup-password",
            "expected_role": "admin",
        },
    ).status_code == 401


def test_new_university_signup_stays_pending_until_both_records_are_approved(client):
    signup = client.post(
        "/api/auth/signup",
        json={
            "full_name": "New Institution Reviewer",
            "email": "institution-reviewer@example.com",
            "password": "another-strong-signup-password",
            "new_university_name": "New Institution",
            "new_university_code": "newinst001",
        },
    )
    assert signup.status_code == 201

    headers = admin_headers(client)
    universities = client.get(
        "/api/universities",
        headers=headers,
        params={"search": "New Institution"},
    )
    assert universities.status_code == 200
    university = universities.json()[0]
    assert university["code"] == "NEWINST001"
    assert university["status"] == "inactive"

    reviewers = client.get("/api/reviewers", headers=headers)
    reviewer = next(item for item in reviewers.json() if item["email"] == "institution-reviewer@example.com")
    assert reviewer["is_active"] is False

    university_activated = client.patch(
        f"/api/universities/{university['id']}/status",
        headers=headers,
        json={"status": "active"},
    )
    assert university_activated.status_code == 200
    reviewer_activated = client.patch(
        f"/api/reviewers/{reviewer['id']}",
        headers=headers,
        json={"is_active": True},
    )
    assert reviewer_activated.status_code == 200

    login = client.post(
        "/api/auth/login",
        json={
            "email": "institution-reviewer@example.com",
            "password": "another-strong-signup-password",
            "expected_role": "reviewer",
        },
    )
    assert login.status_code == 200


def test_university_management_validates_code_and_deactivates_reviewer(client):
    headers = admin_headers(client)
    created = client.post(
        "/api/universities",
        headers=headers,
        json={
            "name": "  XYZ University  ",
            "code": "xyz001",
            "address": "12 Campus Road",
            "contact_person": "Registrar",
            "contact_email": "registrar@example.com",
            "phone_number": "+1 555 0100",
        },
    )
    assert created.status_code == 201
    university = created.json()
    assert university["code"] == "XYZ001"
    assert university["address"] == "12 Campus Road"

    duplicate = client.post(
        "/api/universities",
        headers=headers,
        json={"name": "Another University", "code": "xyz001"},
    )
    assert duplicate.status_code == 409
    listing = client.get("/api/universities", headers=headers, params={"search": "XYZ"})
    assert [item["id"] for item in listing.json()] == [university["id"]]

    updated = client.patch(
        f"/api/universities/{university['id']}",
        headers=headers,
        json={"contact_person": "New Registrar"},
    )
    assert updated.status_code == 200
    assert updated.json()["contact_person"] == "New Registrar"

    abc = client.get("/api/universities", headers=headers, params={"search": "ABC"}).json()[0]
    deactivated = client.patch(
        f"/api/universities/{abc['id']}/status",
        headers=headers,
        json={"status": "inactive"},
    )
    assert deactivated.status_code == 200
    reviewer_login = client.post(
        "/api/auth/login",
        json={"email": "reviewer@example.com", "password": "reviewer-test-password"},
    )
    assert reviewer_login.status_code == 401

    reactivated = client.patch(
        f"/api/universities/{abc['id']}/status",
        headers=headers,
        json={"status": "active"},
    )
    assert reactivated.status_code == 200
    reviewers = client.get("/api/reviewers", headers=headers).json()
    assert next(item for item in reviewers if item["university_id"] == abc["id"])["is_active"] is False


def test_management_search_finds_university_wide_reviewers_and_contact_details(client):
    headers = admin_headers(client)
    client.post(
        "/api/universities",
        headers=headers,
        json={
            "name": "XYZ University",
            "code": "XYZ001",
            "contact_person": "Registrar",
            "contact_email": "registrar@example.com",
        },
    )

    reviewer_search = client.get(
        "/api/reviewers",
        headers=headers,
        params={"search": "ABC Reviewer"},
    )
    assert reviewer_search.status_code == 200
    assert [item["email"] for item in reviewer_search.json()] == ["reviewer@example.com"]

    university_search = client.get(
        "/api/universities",
        headers=headers,
        params={"search": "reviewer@example.com"},
    )
    assert university_search.status_code == 200
    assert [item["code"] for item in university_search.json()] == ["ABC001"]

    contact_search = client.get(
        "/api/universities",
        headers=headers,
        params={"search": "Registrar"},
    )
    assert contact_search.status_code == 200
    assert [item["code"] for item in contact_search.json()] == ["XYZ001"]


def test_reviewer_provisioning_one_per_university_and_password_reset(client):
    headers = admin_headers(client)
    university = client.post(
        "/api/universities",
        headers=headers,
        json={"name": "XYZ University", "code": "XYZ001"},
    ).json()
    invalid_password = client.post(
        "/api/reviewers",
        headers=headers,
        json={
            "university_id": university["id"],
            "full_name": "XYZ Reviewer",
            "email": "xyz-reviewer@example.com",
            "password": "short",
        },
    )
    assert invalid_password.status_code == 422

    created = client.post(
        "/api/reviewers",
        headers=headers,
        json={
            "university_id": university["id"],
            "full_name": "XYZ Reviewer",
            "email": "xyz-reviewer@example.com",
            "password": "xyz-reviewer-password",
        },
    )
    assert created.status_code == 201
    reviewer = created.json()
    assert reviewer["must_change_password"] is False
    assert reviewer["username"] == "XYZ001"
    assert "password" not in reviewer
    assert "temporary_password" not in reviewer
    assert "xyz-reviewer-password" not in created.text

    reviewer_list = client.get("/api/reviewers", headers=headers)
    assert reviewer_list.status_code == 200
    assert all("password" not in item for item in reviewer_list.json())
    assert "xyz-reviewer-password" not in reviewer_list.text

    duplicate = client.post(
        "/api/reviewers",
        headers=headers,
        json={
            "university_id": university["id"],
            "full_name": "Second Reviewer",
            "email": "second-reviewer@example.com",
            "password": "second-reviewer-password",
        },
    )
    assert duplicate.status_code == 409

    reviewer_id = reviewer["id"]
    username_login = client.post(
        "/api/auth/login",
        json={"username": "xyz001", "password": "xyz-reviewer-password"},
    )
    assert username_login.status_code == 200
    assert username_login.json()["user"]["username"] == "XYZ001"
    assert username_login.json()["user"]["must_change_password"] is False

    updated = client.patch(
        f"/api/reviewers/{reviewer_id}",
        headers=headers,
        json={"full_name": "Updated XYZ Reviewer"},
    )
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Updated XYZ Reviewer"

    reset = client.post(
        f"/api/reviewers/{reviewer_id}/reset-password",
        headers=headers,
        json={"password": "xyz-reviewer-reset-password"},
    )
    assert reset.status_code == 200
    assert reset.json()["must_change_password"] is False
    assert "password" not in reset.json()
    assert "xyz-reviewer-reset-password" not in reset.text
    invalid_reset = client.post(
        f"/api/reviewers/{reviewer_id}/reset-password",
        headers=headers,
        json={"password": "short"},
    )
    assert invalid_reset.status_code == 422
    old_password_login = client.post(
        "/api/auth/login",
        json={"email": "xyz-reviewer@example.com", "password": "xyz-reviewer-password"},
    )
    assert old_password_login.status_code == 401
    new_password_login = client.post(
        "/api/auth/login",
        json={"email": "xyz-reviewer@example.com", "password": "xyz-reviewer-reset-password"},
    )
    assert new_password_login.status_code == 200
    assert new_password_login.json()["user"]["must_change_password"] is False
    deleted = client.delete(f"/api/reviewers/{reviewer_id}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(
        "/api/reviewers",
        headers=headers,
        params={"search": "xyz-reviewer@example.com"},
    ).json() == []
    replacement = client.post(
        "/api/reviewers",
        headers=headers,
        json={
            "university_id": university["id"],
            "full_name": "Replacement XYZ Reviewer",
            "email": "replacement-reviewer@example.com",
            "password": "replacement-reviewer-password",
        },
    )
    assert replacement.status_code == 201, replacement.text


def test_reviewer_cannot_manage_universities_or_reviewer_accounts(client):
    login = client.post(
        "/api/auth/login",
        json={"email": "reviewer@example.com", "password": "reviewer-test-password"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/api/universities", headers=headers).status_code == 403
    assert client.get("/api/reviewers", headers=headers).status_code == 403
    assert client.delete(
        f"/api/reviewers/{login.json()['user']['id']}",
        headers=headers,
    ).status_code == 403
    assert client.post(
        "/api/universities",
        headers=headers,
        json={"name": "Unauthorized", "code": "NOPE001"},
    ).status_code == 403














def test_college_management_scopes_reviewer_accounts(client):
    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers, params={"search": "ABC"}).json()[0]
    college = client.post(
        "/api/colleges",
        headers=headers,
        json={"university_id": university["id"], "name": "North Campus", "code": "NORTH"},
    )
    assert college.status_code == 201, college.text

    created = client.post(
        "/api/reviewers",
        headers=headers,
        json={
            "university_id": university["id"],
            "college_id": college.json()["id"],
            "full_name": "North Campus Reviewer",
            "email": "north-reviewer@example.com",
            "password": "north-reviewer-password",
        },
    )
    assert created.status_code == 201, created.text
    reviewer = created.json()
    assert reviewer["college_id"] == college.json()["id"]
    assert reviewer["college_name"] == "North Campus"
    assert reviewer["username"] == "ABC001-NORTH"
    reviewer_login = client.post(
        "/api/auth/login",
        json={"username": reviewer["username"], "password": "north-reviewer-password"},
    )
    assert reviewer_login.status_code == 200
    assert reviewer_login.json()["user"]["college_name"] == "North Campus"
    assert reviewer_login.json()["user"]["college_id"] == college.json()["id"]

    duplicate = client.post(
        "/api/reviewers",
        headers=headers,
        json={
            "university_id": university["id"],
            "college_id": college.json()["id"],
            "full_name": "Another Reviewer",
            "email": "another-reviewer@example.com",
            "password": "another-reviewer-password",
        },
    )
    assert duplicate.status_code == 409
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "college_id": college.json()["id"],
            "name": "North Campus Programme",
            "degree_type": "BSc",
            "level": "ug",
            "duration_years": "1",
            "semester_count": 2,
            "academic_year": "2028-2029",
        },
    )
    assert programme.status_code == 201, programme.text
    assert programme.json()["college_name"] == "North Campus"
    college_detail = client.get("/api/colleges", headers=headers).json()[0]
    assert college_detail["reviewer_id"] == reviewer["id"]
    assert college_detail["programme_count"] == 1




def test_ai_curriculum_generation_requires_backend_gemini_configuration(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", None)
    response = client.post(
        "/api/ai-generation/programmes/00000000-0000-0000-0000-000000000000",
        headers=headers,
    )
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]


def test_curriculum_chat_uses_configured_ai_service(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")

    async def fake_chat_with_ai(*, messages, programme_context=None, attachments=None):
        assert messages == [{"role": "user", "content": "How do I prepare a draft?"}]
        assert programme_context is None
        assert attachments == []
        return "Add the programme courses in Course Library first."

    monkeypatch.setattr("app.routers.ai_generation.chat_with_ai", fake_chat_with_ai)
    response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "How do I prepare a draft?"}]},
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "Add the programme courses in Course Library first."
    assert response.json()["chat_id"]


def test_curriculum_chat_is_saved_and_listed_in_recent_chats(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")

    async def fake_chat_with_ai(*, messages, programme_context=None, attachments=None):
        return "A saved assistant reply."

    monkeypatch.setattr("app.routers.ai_generation.chat_with_ai", fake_chat_with_ai)
    first_response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Explain credit requirements."}]},
    )
    chat_id = first_response.json()["chat_id"]

    recent = client.get("/api/ai-generation/chats", headers=headers)
    detail = client.get(f"/api/ai-generation/chats/{chat_id}", headers=headers)

    assert recent.status_code == 200
    assert len(recent.json()) == 1
    assert recent.json()[0]["id"] == chat_id
    assert recent.json()[0]["title"] == "Explain credit requirements."
    assert detail.status_code == 200
    assert [message["role"] for message in detail.json()["messages"]] == ["user", "assistant"]

    next_response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={
            "chat_id": chat_id,
            "messages": [
                {"role": "user", "content": "Explain credit requirements."},
                {"role": "assistant", "content": "A saved assistant reply."},
                {"role": "user", "content": "Can you give an example?"},
            ],
        },
    )
    updated = client.get(f"/api/ai-generation/chats/{chat_id}", headers=headers)

    assert next_response.status_code == 200
    assert next_response.json()["chat_id"] == chat_id
    assert updated.json()["title"] == "Explain credit requirements."
    assert len(updated.json()["messages"]) == 4
    assert client.get("/api/ai-generation/chats/00000000-0000-0000-0000-000000000000", headers=headers).status_code == 404


def test_streaming_curriculum_chat_saves_reply_and_supports_chat_search(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")

    async def fake_stream_chat_with_ai(*, messages, programme_context=None, attachments=None):
        assert messages == [{"role": "user", "content": "Explain the course outline."}]
        assert programme_context is None
        assert attachments == []
        yield {"type": "delta", "text": "A streamed response."}
        yield {"type": "complete"}

    monkeypatch.setattr("app.routers.ai_generation.stream_chat_with_ai", fake_stream_chat_with_ai)
    response = client.post(
        "/api/ai-generation/chat/stream",
        headers=headers,
        json={
            "messages": [{"role": "user", "content": "Explain the course outline."}],
        },
    )

    assert response.status_code == 200
    assert "A streamed response." in response.text
    chat_id = json.loads(response.text.split("data: ", 1)[1].splitlines()[0])["chat_id"]
    detail = client.get(f"/api/ai-generation/chats/{chat_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["messages"][-1]["content"] == "A streamed response."
    searched = client.get(
        "/api/ai-generation/chats",
        headers=headers,
        params={"search": "course outline"},
    )
    assert [chat["id"] for chat in searched.json()] == [chat_id]


def test_chat_sessions_can_be_renamed_and_deleted(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")

    async def fake_chat_with_ai(*, messages, programme_context=None, attachments=None):
        return "A saved reply."

    monkeypatch.setattr("app.routers.ai_generation.chat_with_ai", fake_chat_with_ai)
    created = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Original title"}]},
    )
    chat_id = created.json()["chat_id"]

    renamed = client.patch(
        f"/api/ai-generation/chats/{chat_id}",
        headers=headers,
        json={"title": "  A clearer title  "},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "A clearer title"
    assert client.get("/api/ai-generation/chats", headers=headers, params={"search": "clearer"}).json()[0]["id"] == chat_id

    deleted = client.delete(f"/api/ai-generation/chats/{chat_id}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/ai-generation/chats/{chat_id}", headers=headers).status_code == 404


def test_stream_chat_with_ai_streams_responses_without_search_tools(monkeypatch):
    from app.curriculum_generation import stream_chat_with_ai

    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")
    monkeypatch.setattr("app.config.settings.gemini_model", "gemini-test-model")
    streamed_chunks = [
        {"candidates": [{"content": {"parts": [{"text": "Current answer. "}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "More detail."}]}}]},
    ]

    class FakeStreamResponse:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def aread(self):
            return b""

        async def aiter_lines(self):
            for chunk in streamed_chunks:
                yield f"data: {json.dumps(chunk)}"

    class FakeAsyncClient:
        def __init__(self, timeout):
            assert timeout.read == 90

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def stream(self, method, url, *, params, headers, json):
            assert method == "POST"
            assert url.endswith("/models/gemini-test-model:streamGenerateContent")
            assert params == {"alt": "sse"}
            assert headers == {"x-goog-api-key": "test-api-key"}
            assert "tools" not in json
            return FakeStreamResponse()

    monkeypatch.setattr("app.curriculum_generation.httpx.AsyncClient", FakeAsyncClient)

    async def collect_events():
        return [
            event async for event in stream_chat_with_ai(
                messages=[{"role": "user", "content": "Search current sources."}],
            )
        ]

    events = asyncio.run(collect_events())
    assert [event["text"] for event in events if event["type"] == "delta"] == [
        "Current answer. ",
        "More detail.",
    ]
    assert events[-1] == {"type": "complete"}


def test_curriculum_chat_accepts_assistant_replies_over_user_message_limit(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")

    async def fake_chat_with_ai(*, messages, programme_context=None, attachments=None):
        assert len(messages[1]["content"]) == 3001
        return "Follow-up reply."

    monkeypatch.setattr("app.routers.ai_generation.chat_with_ai", fake_chat_with_ai)
    response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={
            "messages": [
                {"role": "user", "content": "Explain this topic."},
                {"role": "assistant", "content": "a" * 3001},
                {"role": "user", "content": "Can you clarify?"},
            ],
        },
    )

    assert response.status_code == 200, response.text


def test_curriculum_chat_accepts_file_attachments(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")

    async def fake_chat_with_ai(*, messages, programme_context=None, attachments=None):
        assert messages == [{"role": "user", "content": "Please review this image."}]
        assert attachments == [{
            "name": "diagram.png",
            "mime_type": "image/png",
            "data": "aW1hZ2U=",
        }]
        return "The image shows a diagram."

    monkeypatch.setattr("app.routers.ai_generation.chat_with_ai", fake_chat_with_ai)
    response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={
            "messages": [{"role": "user", "content": "Please review this image."}],
            "attachments": [{
                "name": "diagram.png",
                "mime_type": "image/png",
                "data": "aW1hZ2U=",
            }],
        },
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "The image shows a diagram."
    assert response.json()["chat_id"]


def test_curriculum_chat_accepts_word_document_attachment(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")
    document = WordDocument()
    document.add_paragraph("Word document source text.")
    output = BytesIO()
    document.save(output)
    encoded_document = base64.b64encode(output.getvalue()).decode("ascii")

    async def fake_chat_with_ai(*, messages, programme_context=None, attachments=None):
        assert attachments == [{
            "name": "course-outline.docx",
            "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "data": encoded_document,
        }]
        return "I reviewed the Word document."

    monkeypatch.setattr("app.routers.ai_generation.chat_with_ai", fake_chat_with_ai)
    response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={
            "messages": [{"role": "user", "content": "Review this course outline."}],
            "attachments": [{
                "name": "course-outline.docx",
                "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "data": encoded_document,
            }],
        },
    )

    assert response.status_code == 200, response.text


def test_chat_with_ai_extracts_word_document_text_for_gemini(monkeypatch):
    from app.curriculum_generation import chat_with_ai

    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")
    document = WordDocument()
    document.add_paragraph("Word document source text.")
    output = BytesIO()
    document.save(output)
    encoded_document = base64.b64encode(output.getvalue()).decode("ascii")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "I reviewed the Word document."}]}}]}

    class FakeAsyncClient:
        def __init__(self, timeout):
            assert timeout == 45

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, headers, json):
            parts = json["contents"][0]["parts"]
            assert parts[1] == {"text": "Uploaded Word document: course-outline.docx\nWord document source text."}
            return FakeResponse()

    monkeypatch.setattr("app.curriculum_generation.httpx.AsyncClient", FakeAsyncClient)
    reply = asyncio.run(
        chat_with_ai(
            messages=[{"role": "user", "content": "Review this course outline."}],
            attachments=[{
                "name": "course-outline.docx",
                "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "data": encoded_document,
            }],
        )
    )

    assert reply == "I reviewed the Word document."


def test_ai_chat_reply_downloads_as_pdf_and_docx(client):
    headers = admin_headers(client)
    for file_format, content_type in (
        ("pdf", "application/pdf"),
        ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ):
        response = client.post(
            f"/api/ai-generation/chat/export?format={file_format}",
            headers=headers,
            json={"content": "Downloadable AI reply."},
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == content_type
        assert f"curriculum-ai-reply.{file_format}" in response.headers["content-disposition"]
        if file_format == "pdf":
            with pymupdf.open(stream=response.content, filetype="pdf") as exported_pdf:
                assert "Downloadable AI reply." in exported_pdf[0].get_text()
        else:
            exported_document = WordDocument(BytesIO(response.content))
            assert "Downloadable AI reply." in "\n".join(
                paragraph.text for paragraph in exported_document.paragraphs
            )


def test_ai_chat_pdf_formats_long_markdown_replies(client):
    headers = admin_headers(client)
    content = (
        "# Bachelor of Business Administration\n\n"
        "## Programme overview\n\n"
        "- Six semesters\n"
        "- 120 total credits\n\n"
        + ("The programme prepares graduates for aviation and logistics careers.\n\n" * 40)
    )
    response = client.post(
        "/api/ai-generation/chat/export?format=pdf",
        headers=headers,
        json={"content": content},
    )
    assert response.status_code == 200
    with pymupdf.open(stream=response.content, filetype="pdf") as exported_pdf:
        assert exported_pdf.page_count > 1
        all_text = " ".join(
            " ".join(page.get_text().split()) for page in exported_pdf
        )
        assert "Bachelor of Business Administration" in all_text
        assert "Programme overview" in all_text
        assert "Six semesters" in all_text
        assert "Page 2 of" in all_text
        assert "##" not in all_text


def test_curriculum_chat_uses_gemini_backend_configuration(client, monkeypatch):
    headers = admin_headers(client)
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-gemini-api-key")
    monkeypatch.setattr("app.config.settings.gemini_model", "gemini-test-model")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "Gemini assistant reply."}]}}]}

    class FakeAsyncClient:
        def __init__(self, timeout):
            assert timeout == 45

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, headers, json):
            assert url.endswith("/models/gemini-test-model:generateContent")
            assert headers == {"x-goog-api-key": "test-gemini-api-key"}
            assert json["contents"] == [
                {
                    "role": "user",
                    "parts": [
                        {"text": "Help me generate a curriculum."},
                        {"inlineData": {"mimeType": "image/png", "data": "aW1hZ2U="}},
                    ],
                }
            ]
            return FakeResponse()

    monkeypatch.setattr("app.curriculum_generation.httpx.AsyncClient", FakeAsyncClient)
    response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={
            "messages": [{"role": "user", "content": "Help me generate a curriculum."}],
            "attachments": [{
                "name": "diagram.png",
                "mime_type": "image/png",
                "data": "aW1hZ2U=",
            }],
        },
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "Gemini assistant reply."
    assert response.json()["chat_id"]


def test_curriculum_generation_processes_every_semester_and_splits_truncated_batches(monkeypatch):
    import json as json_module

    from app.curriculum_generation import generate_curriculum_with_gemini

    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-gemini-api-key")
    course_library = [
        {
            "course_code": "TEST101",
            "title": "Foundations",
            "category": "Core",
            "semester": 1,
            "credits": "3",
            "lecture_hours": "3",
            "tutorial_hours": "1",
            "practical_hours": "0",
            "description": "An existing Course Library description.",
            "objectives": ["Use the stored course objective."],
            "prerequisites": [],
            "learning_resources": [],
        },
    ]

    def candidate_response(payload, finish_reason="STOP"):
        return {
            "candidates": [{
                "content": {"parts": [{"text": json_module.dumps(payload)}]},
                "finishReason": finish_reason,
            }]
        }

    class FakeResponse:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            return None

        def json(self):
            return self.body

    class FakeAsyncClient:
        request_budgets = []
        truncated_group = False

        def __init__(self, timeout):
            assert timeout == 300

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, headers, json):
            assert url.endswith("/models/gemini-3.1-flash-lite:generateContent")
            assert headers == {"x-goog-api-key": "test-gemini-api-key"}
            assert json["generationConfig"]["responseMimeType"] == "application/json"
            assert "responseJsonSchema" not in json["generationConfig"]
            budget = json["generationConfig"]["maxOutputTokens"]
            self.request_budgets.append(budget)
            user_prompt = json_module.loads(json["contents"][0]["parts"][0]["text"])
            system_prompt = json["systemInstruction"]["parts"][0]["text"]
            if "Analyse this part" in system_prompt:
                assert "Reference PDF format" in user_prompt["sample_text"]
                return FakeResponse(candidate_response({
                    "document_title": "Reference curriculum",
                    "section_order": ["Programme outcomes", "Semester-wise curriculum"],
                    "semester_table_columns": ["Course Code", "L-T-P", "Credits"],
                    "syllabus_sections": ["Objectives", "Unit-wise contents", "References"],
                    "formatting_requirements": ["Use numbered units."],
                    "academic_reference": [
                        "The sample progresses from foundational concepts to applied laboratory work and uses numbered syllabus units."
                    ],
                }))
            if "Create the programme overview" in system_prompt:
                assert user_prompt["programme"]["programme_name"] == "Test programme"
                assert len(user_prompt["course_library_index"]) == 1
                assert user_prompt["additional_preferences"] == "Emphasize practical learning."
                assert user_prompt["sample_structure"]["semester_table_columns"] == [
                    "Course Code", "L-T-P", "Credits",
                ]
                assert user_prompt["sample_academic_reference"] == [
                    "The sample progresses from foundational concepts to applied laboratory work and uses numbered syllabus units."
                ]
                return FakeResponse(candidate_response({
                    "programme_overview": "A complete two-semester programme for the structured generation test.",
                    "programme_educational_objectives": ["Prepare learners for advanced academic study."],
                    "programme_outcomes": [{"code": "PO1", "statement": "Apply foundational academic knowledge."}],
                    "programme_specific_outcomes": [{"code": "PSO1", "statement": "Apply subject-specific methods."}],
                    "semesters": [
                        {"semester_number": 1, "title": "Foundations"},
                        {"semester_number": 2, "title": "Applied study"},
                    ],
                }))
            if "Generate 3 to 8 distinct proposed courses" in system_prompt:
                assert user_prompt["semester_number"] == 2
                assert user_prompt["additional_preferences"] == "Emphasize practical learning."
                assert user_prompt["sample_academic_reference"] == [
                    "The sample progresses from foundational concepts to applied laboratory work and uses numbered syllabus units."
                ]
                assert "test101" in user_prompt["course_codes_already_used"]
                return FakeResponse(candidate_response({
                    "courses": [
                        {
                            "course_code": "TEST201",
                            "title": "Research Methods",
                            "category": "Major",
                            "credits": "4",
                            "lecture_hours": "2",
                            "tutorial_hours": "1",
                            "practical_hours": "1",
                            "description": "An introduction to research methods.",
                            "objectives": ["Apply introductory research methods."],
                        },
                        {
                            "course_code": "TEST202",
                            "title": "Data Analysis",
                            "category": "Major",
                            "credits": "3",
                            "lecture_hours": "2",
                            "tutorial_hours": "0",
                            "practical_hours": "1",
                            "description": "An introduction to academic data analysis.",
                            "objectives": ["Use core data analysis methods."],
                        },
                        {
                            "course_code": "TEST203",
                            "title": "Research Communication",
                            "category": "Skill-Based",
                            "credits": "2",
                            "lecture_hours": "1",
                            "tutorial_hours": "1",
                            "practical_hours": "0",
                            "description": "An introduction to communicating research.",
                            "objectives": ["Present research findings clearly."],
                        },
                    ],
                }))
            if "Generate detailed, editable syllabus drafts" in system_prompt:
                assert user_prompt["additional_preferences"] == "Emphasize practical learning."
                assert user_prompt["sample_academic_reference"] == [
                    "The sample progresses from foundational concepts to applied laboratory work and uses numbered syllabus units."
                ]
                batch = user_prompt["authoritative_courses"]
                if len(batch) > 1 and not self.truncated_group:
                    self.truncated_group = True
                    return FakeResponse({
                        "candidates": [{
                            "content": {"parts": [{"text": "{"}]},
                            "finishReason": "MAX_TOKENS",
                        }]
                    })
                return FakeResponse(candidate_response({
                    "courses": [{
                        "course_code": course["course_code"],
                        "title": course["title"],
                        "category": course["category"],
                        "credits": course["credits"],
                        "description": f"Draft syllabus description for {course['course_code']}.",
                        "learning_objectives": ["Develop the proposed course skills."],
                        "course_outcomes": [{
                            "code": "CO1",
                            "statement": "Explain and apply the core course concepts.",
                        }],
                        "units": [{
                            "unit_number": 1,
                            "title": "Core concepts",
                            "topics": ["Definitions", "Applications"],
                        }],
                        "teaching_methods": ["Seminar"],
                        "assessment_methods": ["Assignment"],
                        "learning_resources": ["Unverified generated reference"],
                    } for course in batch],
                }))
            if "Map every supplied course outcome" in system_prompt:
                outcomes = user_prompt["course_outcomes"]
                return FakeResponse(candidate_response({
                    "co_po_mapping": [{
                        "course_code": item["course_code"],
                        "course_outcome_code": item["outcome"]["code"],
                        "programme_outcome_codes": ["PO1"],
                    } for item in outcomes],
                    "co_pso_mapping": [{
                        "course_code": item["course_code"],
                        "course_outcome_code": item["outcome"]["code"],
                        "programme_outcome_codes": ["PSO1"],
                    } for item in outcomes],
                }))
            raise AssertionError(f"Unexpected Gemini prompt: {system_prompt[:100]}")

    monkeypatch.setattr("app.curriculum_generation.httpx.AsyncClient", FakeAsyncClient)
    progress_events = []
    result = asyncio.run(
        generate_curriculum_with_gemini(
            model="gemini-3.1-flash-lite",
            programme={"programme_name": "Test programme", "semester_count": 2},
            course_library=course_library,
            credit_table=None,
            sample_curriculum="[Page 1]\nReference PDF format with semester tables.",
            generation_preferences=" Emphasize practical learning. ",
            on_progress=progress_events.append,
        )
    )

    assert [semester.semester_number for semester in result.semesters] == [1, 2]
    assert [[course.course_code for course in semester.courses] for semester in result.semesters] == [
        ["TEST101"],
        ["TEST201", "TEST202", "TEST203"],
    ]
    assert [course.origin for course in result.semesters[0].courses] == ["course_library"]
    assert [course.origin for course in result.semesters[1].courses] == ["ai_generated"] * 3
    first_course = result.semesters[0].courses[0]
    assert first_course.description == "An existing Course Library description."
    assert first_course.learning_objectives == ["Use the stored course objective."]
    assert (
        first_course.learning_resources
        == ["No textbooks or references are recorded in the existing Course Library; add verified references before approval."]
    )
    assert (
        first_course.lecture_hours,
        first_course.tutorial_hours,
        first_course.practical_hours,
    ) == (Decimal("3"), Decimal("1"), Decimal("0"))
    saved_semester_progress = [
        event for event in progress_events
        if event["message"].endswith("saved.")
    ]
    assert [len(event["partial_curriculum"]["semesters"]) for event in saved_semester_progress] == [1, 2]
    assert max(FakeAsyncClient.request_budgets) == 60_000
    assert all(0 < budget <= 60_000 for budget in FakeAsyncClient.request_budgets)


def test_validate_course_library_allows_ai_courses_only_in_empty_semesters():
    from types import SimpleNamespace

    from app.routers.ai_generation import validate_course_library

    library_course = {
        "course_code": "LIB101",
        "title": "Library course",
        "category": "Core",
        "semester": 1,
        "credits": "3",
        "lecture_hours": "3",
        "tutorial_hours": "0",
        "practical_hours": "0",
    }
    library_entry = SimpleNamespace(
        course_code="LIB101",
        title="Library course",
        category="Core",
        credits=Decimal("3"),
        lecture_hours=Decimal("3"),
        tutorial_hours=Decimal("0"),
        practical_hours=Decimal("0"),
        origin="course_library",
    )
    proposed_entry = SimpleNamespace(
        course_code="AI201",
        title="Proposed course",
        category="Major",
        credits=Decimal("4"),
        lecture_hours=Decimal("2"),
        tutorial_hours=Decimal("1"),
        practical_hours=Decimal("1"),
        origin="ai_generated",
    )

    validate_course_library(
        SimpleNamespace(semesters=[
            SimpleNamespace(semester_number=1, courses=[library_entry]),
            SimpleNamespace(semester_number=2, courses=[proposed_entry]),
        ]),
        [library_course],
    )

    with pytest.raises(ValueError, match="only fill empty semesters"):
        validate_course_library(
            SimpleNamespace(semesters=[
                SimpleNamespace(semester_number=1, courses=[library_entry, proposed_entry]),
            ]),
            [library_course],
        )


def test_curriculum_generation_rejects_incomplete_structured_output(monkeypatch):
    from fastapi import HTTPException

    from app.curriculum_generation import generate_curriculum_with_gemini

    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-gemini-api-key")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"candidates": [{
                "content": {"parts": [{"text": "{}"}]},
                "finishReason": "STOP",
            }]}

    class FakeAsyncClient:
        def __init__(self, timeout):
            assert timeout == 300

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            return FakeResponse()

    monkeypatch.setattr("app.curriculum_generation.httpx.AsyncClient", FakeAsyncClient)

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            generate_curriculum_with_gemini(
                model="gemini-3.1-flash-lite",
                programme={"programme_name": "Test programme", "semester_count": 1},
                course_library=[{
                    "course_code": "TEST101",
                    "title": "Foundations",
                    "category": "Core",
                    "semester": 1,
                    "credits": "3",
                    "lecture_hours": "3",
                    "tutorial_hours": "0",
                    "practical_hours": "0",
                }],
                credit_table=None,
            )
        )

    assert error.value.status_code == 502
    assert "did not complete the programme framework" in error.value.detail


def test_curriculum_chat_receives_selected_programme_context(client, monkeypatch):
    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers).json()[0]
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Assistant Context Programme",
            "degree_type": "B.Sc.",
            "level": "ug",
            "duration_years": 3,
            "semester_count": 6,
            "academic_year": "2026-2027",
        },
    )
    assert programme.status_code == 201, programme.text
    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")

    async def fake_chat_with_ai(*, messages, programme_context=None, attachments=None):
        assert programme_context["institution"]["programme_name"] == "Assistant Context Programme"
        assert programme_context["institution"]["semester_count"] == 6
        assert programme_context["courses_by_semester"] == []
        assert "credit_requirements" in programme_context
        assert programme_context["regulatory_guidelines"] == []
        assert attachments == []
        return "This programme has six semesters."

    monkeypatch.setattr("app.routers.ai_generation.chat_with_ai", fake_chat_with_ai)
    response = client.post(
        "/api/ai-generation/chat",
        headers=headers,
        json={
            "programme_id": programme.json()["id"],
            "messages": [{"role": "user", "content": "Show semester-wise subjects."}],
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "This programme has six semesters."
    assert response.json()["chat_id"]


def test_chat_system_prompt_uses_general_and_regulatory_knowledge(monkeypatch):
    from app.curriculum_generation import build_chat_system_prompt

    prompt = build_chat_system_prompt({"institution": {"programme_name": "Test Programme"}})

    assert "general ai knowledge and reasoning" in prompt.lower()
    assert "nep 2020" in prompt.lower()
    assert "ugc guidelines" in prompt.lower()
    assert "ncrf" in prompt.lower()
    assert "application data" in prompt.lower()
    assert "do not limit yourself to the content available inside this website" in prompt.lower()


def test_curriculum_chat_requires_admin_and_valid_conversation(client):
    reviewer_login = client.post(
        "/api/auth/login",
        json={"email": "reviewer@example.com", "password": "reviewer-test-password"},
    )
    reviewer_headers = {"Authorization": "Bearer " + reviewer_login.json()["access_token"]}
    unauthorized = client.post(
        "/api/ai-generation/chat",
        headers=reviewer_headers,
        json={"messages": [{"role": "user", "content": "Help"}]},
    )
    invalid = client.post(
        "/api/ai-generation/chat",
        headers=admin_headers(client),
        json={"messages": [{"role": "assistant", "content": "I can help."}]},
    )

    assert unauthorized.status_code == 403
    assert invalid.status_code == 422

    invalid_attachment = client.post(
        "/api/ai-generation/chat",
        headers=admin_headers(client),
        json={
            "messages": [{"role": "user", "content": "Review this."}],
            "attachments": [{
                "name": "malformed.png",
                "mime_type": "image/png",
                "data": "not-base64!",
            }],
        },
    )
    assert invalid_attachment.status_code == 422


def test_regulatory_course_flow_and_manual_curriculum_structure(client):
    headers = admin_headers(client)
    assert client.get("/api/regulations", headers=headers).status_code == 200
    assert client.get("/api/regulatory-rules", headers=headers).status_code == 200
    assert client.get("/api/courses", headers=headers).status_code == 200
    assert client.get("/api/credit-table", headers=headers).status_code == 200

    university = client.get("/api/universities", headers=headers, params={"search": "ABC"}).json()[0]
    programme_response = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Manual Design Programme",
            "degree_type": "BSc",
            "level": "ug",
            "duration_years": "1",
            "semester_count": 2,
            "academic_year": "2028-2029",
        },
    )
    assert programme_response.status_code == 201, programme_response.text
    programme = programme_response.json()
    assert "applicable_regulations" not in programme

    content = {
        "semesters": [
            {"semester_number": 1, "courses": [{
                "course_code": "MD101", "name": "Design Foundations", "category": "Major",
                "course_type": "theory", "credits": "3",
            }]},
            {"semester_number": 2, "courses": [{
                "course_code": "MD102", "name": "Applied Design", "category": "Major",
                "course_type": "practical", "credits": "4",
            }]},
        ],
    }
    created = client.post(
        "/api/curriculum-structures",
        headers=headers,
        json={"programme_id": programme["id"], "title": "Manual curriculum", "content": content},
    )
    assert created.status_code == 201, created.text
    structure = created.json()
    assert structure["version"]["content"]["semesters"][0]["courses"][0]["course_code"] == "MD101"
    assert structure["version"]["content"]["semesters"][1]["courses"][0]["credits"] == "4"
    assert client.post(f"/api/curriculum-structures/{structure['id']}/validate", headers=headers).status_code == 404


def test_regulation_rule_credit_table_and_course_library_flow(client):
    headers = admin_headers(client)
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "A minimum of 12 credits in Professional Core category is required.")
    pdf_bytes = pdf.tobytes()
    pdf.close()

    uploaded = client.post(
        "/api/regulations",
        headers=headers,
        data={
            "title": "Undergraduate Credit Rules",
            "issuing_authority": "Academic Board",
            "year": "2026",
            "version": "1.0",
            "programme_level": "ug",
        },
        files={"file": ("credit-rules.pdf", pdf_bytes, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    assert document["rule_count"] == 1
    assert document["courses_imported"] == 0

    rules = client.get(
        "/api/regulatory-rules",
        headers=headers,
        params={"document_id": document["id"]},
    )
    assert rules.status_code == 200
    rule = rules.json()[0]
    assert rule["status"] == "applied"
    assert rule["rule_type"] == "category_min"
    assert rule["category"] == "Professional Core"
    assert rule["value"] == "12.00"
    searched_rules = client.get(
        "/api/regulatory-rules",
        headers=headers,
        params={"document_id": document["id"], "search": "Professional Core", "status": "applied"},
    )
    assert searched_rules.status_code == 200
    assert [item["id"] for item in searched_rules.json()] == [rule["id"]]
    table = client.get("/api/credit-table", headers=headers, params={"programme_level": "ug"})
    assert table.json()["rows"] == []

    edited = client.patch(
        f"/api/regulatory-rules/{rule['id']}",
        headers=headers,
        json={
            "text": "A minimum of 12 credits in Professional Core category is required for every programme.",
            "rule_type": "category_min",
            "category": "Professional Core",
            "semester": None,
            "value": "12",
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "applied"
    table = client.get("/api/credit-table", headers=headers, params={"programme_level": "ug"})
    assert table.json()["rows"] == []

    created = client.post(
        "/api/courses",
        headers=headers,
        json={
            "course_code": "PC101",
            "name": "Professional Core Foundations",
            "category": "Professional Core",
            "semester": 1,
            "lecture_hours": "2",
            "tutorial_hours": "1",
            "practical_hours": "0",
            "credits": "11",
        },
    )
    assert created.status_code == 201, created.text
    summary = client.get("/api/courses/summary", headers=headers, params={"programme_level": "ug"})
    category_summary = next(row for row in summary.json()["categories"] if row["category"] == "Professional Core")
    assert category_summary["status"] == "outside_limit"

    imported = client.post(
        "/api/courses/import",
        headers=headers,
        files={
            "file": (
                "courses.csv",
                "course_code,name,category,semester,lecture_hours,tutorial_hours,practical_hours,credits\nPC102,Professional Core Practice,Professional Core,1,1,0,1,1\n",
                "text/csv",
            )
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json() == {"imported": 1, "errors": []}
    summary = client.get("/api/courses/summary", headers=headers, params={"programme_level": "ug"})
    category_summary = next(row for row in summary.json()["categories"] if row["category"] == "Professional Core")
    assert category_summary["used_credits"] == "12.00"
    assert category_summary["status"] == "within_limit"

    overridden = client.put(
        "/api/credit-table/overrides",
        headers=headers,
        json={
            "programme_level": "ug",
            "scope_type": "category",
            "category": "Professional Core",
            "limit_type": "minimum",
            "value": "13",
        },
    )
    assert overridden.status_code == 422, overridden.text
    assert client.get("/api/courses/summary", headers=headers, params={"programme_level": "ug"}).json()["categories"][0]["status"] == "within_limit"

    stored_pdfs = list(settings.regulatory_storage_dir.glob("*.pdf"))
    assert len(stored_pdfs) == 1
    stored_pdf = stored_pdfs[0]
    assert stored_pdf.is_file()
    deleted = client.delete(f"/api/regulations/{document['id']}", headers=headers)
    assert deleted.status_code == 204
    assert not stored_pdf.exists()
    assert client.get(
        "/api/regulations",
        headers=headers,
        params={"search": "Undergraduate Credit Rules"},
    ).json() == []
    assert client.get(
        "/api/regulatory-rules",
        headers=headers,
        params={"document_id": document["id"]},
    ).json() == []
    assert client.get(
        "/api/credit-table",
        headers=headers,
        params={"programme_level": "ug"},
    ).json()["rows"] == []
    assert client.get(
        f"/api/regulations/{document['id']}/download",
        headers=headers,
    ).status_code == 404


def test_regulation_pdf_imports_complete_course_table_rows_into_library(client):
    headers = admin_headers(client)
    pdf = pymupdf.open()
    page = pdf.new_page()
    column_edges = [30, 120, 310, 400, 460, 520, 565]
    row_edges = [80, 112, 144, 176]
    for x in column_edges:
        page.draw_line((x, row_edges[0]), (x, row_edges[-1]))
    for y in row_edges:
        page.draw_line((column_edges[0], y), (column_edges[-1], y))
    course_rows = [
        ["Course Code", "Course Title", "Category", "Semester", "L-T-P", "Credits"],
        ["CS101", "Foundations of Computing", "Major", "I", "3-1-0", "4"],
        ["", "Applied Computing", "Major", "II", "2-0-2", "3"],
    ]
    for row_index, row in enumerate(course_rows):
        for column_index, value in enumerate(row):
            page.insert_text(
                (column_edges[column_index] + 3, row_edges[row_index] + 21),
                value,
                fontsize=7,
            )
    pdf_bytes = pdf.tobytes()
    pdf.close()

    uploaded = client.post(
        "/api/regulations",
        headers=headers,
        data={
            "title": "Course Table Regulation",
            "issuing_authority": "Academic Board",
            "year": "2026",
            "version": "1.0",
            "programme_level": "ug",
        },
        files={"file": ("course-table.pdf", pdf_bytes, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    assert document["courses_imported"] == 2
    assert document["rule_count"] == 0

    listed = client.get("/api/courses", headers=headers).json()
    assert len(listed) == 2
    explicit_code = next(course for course in listed if course["name"] == "Foundations of Computing")
    generated_code = next(course for course in listed if course["name"] == "Applied Computing")
    assert explicit_code["course_code"] == "CS101"
    assert explicit_code["category"] == "Major"
    assert explicit_code["semester"] == 1
    assert explicit_code["lecture_hours"] == "3.00"
    assert explicit_code["tutorial_hours"] == "1.00"
    assert explicit_code["practical_hours"] == "0.00"
    assert explicit_code["credits"] == "4.00"
    assert generated_code["course_code"].startswith("AUTO")
    assert generated_code["semester"] == 2
    assert generated_code["lecture_hours"] == "2.00"
    assert generated_code["tutorial_hours"] == "0.00"
    assert generated_code["practical_hours"] == "2.00"
    assert generated_code["credits"] == "3.00"

    deleted = client.delete(f"/api/regulations/{document['id']}", headers=headers)
    assert deleted.status_code == 204
    assert client.get("/api/courses", headers=headers).json() == []


def test_credit_extraction_classifies_category_totals_without_approval():
    from app.regulatory import extract_credit_rules

    extracted = extract_credit_rules([
        "Major courses may be 4 credits as appropriate.",
        "A minimum of 12 credits in Professional Core category is required.",
        "Credits",
    ])
    assert [(rule["rule_type"], rule["category"], rule["value"]) for rule in extracted] == [
        ("category_total", "Major", 4),
        ("category_min", "Professional Core", 12),
    ]


def test_credit_extraction_reads_minimum_requirement_tables_and_continuation_pages(client):
    from app.regulatory import extract_credit_rules, extract_credit_table_rules, extract_pdf_pages

    pdf = pymupdf.open()
    page = pdf.new_page(width=700, height=300)
    column_edges = [30, 80, 310, 365, 420, 475, 530]
    row_edges = [30, 65, 100, 135, 170, 205]
    for x in column_edges:
        page.draw_line((x, row_edges[0]), (x, row_edges[-1]))
    for y in row_edges:
        page.draw_line((column_edges[0], y), (column_edges[-1], y))
    first_page_rows = [
        ["S. No.", "Broad Category of Course", "", "Minimum Credit Requirement", "", ""],
        ["", "", "", "3-year UG", "", "4-year UG"],
        ["1", "Major (Core)", "60", "", "", "80"],
        ["2", "Minor Stream", "24", "", "", "32"],
        ["3", "Multidisciplinary", "09", "", "", "09"],
    ]
    for row_index, row in enumerate(first_page_rows):
        for column_index, value in enumerate(row):
            if value:
                page.insert_text(
                    (column_edges[column_index] + 3, row_edges[row_index] + 24),
                    value,
                    fontsize=8,
                )
    page.insert_text((30, 250), "A minimum of 160 credits is required for the four-year track.", fontsize=8)

    page = pdf.new_page(width=500, height=180)
    continuation_edges = [30, 80, 310, 400, 490]
    continuation_rows = [
        ["4", "Ability Enhancement Courses (AEC)", "08", "08"],
        ["5", "Skill Enhancement Courses (SEC)", "09", "09"],
        ["6", "Value Added Courses common for all UG", "06 - 08", "06 - 08"],
        ["7", "Summer Internship", "02 - 04", "02 - 04"],
        ["8", "Research Project / Dissertation", "-", "12"],
        ["", "Total", "120", "160"],
    ]
    row_edges = [20, 45, 70, 95, 120, 145, 170]
    for x in continuation_edges:
        page.draw_line((x, row_edges[0]), (x, row_edges[-1]))
    for y in row_edges:
        page.draw_line((continuation_edges[0], y), (continuation_edges[-1], y))
    for row_index, row in enumerate(continuation_rows):
        for column_index, value in enumerate(row):
            if value:
                page.insert_text(
                    (continuation_edges[column_index] + 3, row_edges[row_index] + 18),
                    value,
                    fontsize=7,
                )
    pdf_bytes = pdf.tobytes()
    pdf.close()

    extracted = extract_credit_table_rules(pdf_bytes)
    prose_rules = extract_credit_rules(extract_pdf_pages(pdf_bytes))
    values = {
        (
            rule["category"],
            rule["programme_duration_years"],
            rule["rule_type"],
            rule["value"],
        )
        for rule in extracted
    }
    assert ("Major", 3, "category_min", 60) in values
    assert ("Major", 4, "category_min", 80) in values
    assert ("Minor", 3, "category_min", 24) in values
    assert ("Minor", 4, "category_min", 32) in values
    assert ("Ability Enhancement", 3, "category_min", 8) in values
    assert ("Skill-Based", 4, "category_min", 9) in values
    assert ("Value-Added", 3, "category_min", 6) in values
    assert ("Value-Added", 3, "category_max", 8) in values
    assert ("Value-Added", 4, "category_min", 6) in values
    assert ("Value-Added", 4, "category_max", 8) in values
    assert ("Summer Internship", 3, "category_min", 2) in values
    assert ("Summer Internship", 4, "category_max", 4) in values
    assert ("Research Project", 3, "category_min", None) in values
    assert ("Research Project", 4, "category_min", 12) in values
    assert (None, 3, "total_min", 120) in values
    assert (None, 4, "total_min", 160) in values

    headers = admin_headers(client)
    uploaded = client.post(
        "/api/regulations",
        headers=headers,
        data={
            "title": "UG Credit Requirement Table",
            "issuing_authority": "Academic Board",
            "year": "2026",
            "version": "1.0",
            "programme_level": "ug",
        },
        files={"file": ("credit-table.pdf", pdf_bytes, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    assert document["rule_count"] == len(extracted) + len(prose_rules)

    three_year_table = client.get(
        "/api/credit-table",
        headers=headers,
        params={"programme_level": "ug", "duration_years": 3},
    )
    assert three_year_table.status_code == 200
    limits = {
        row["category"]: row
        for row in three_year_table.json()["rows"]
        if row["scope_type"] == "category"
    }
    assert limits["Major"]["minimum"] == "60.00"
    assert limits["Major"]["maximum"] is None
    assert limits["Value-Added"]["minimum"] == "6.00"
    assert limits["Value-Added"]["maximum"] is None
    assert limits["Value-Added"]["credit_value"] == "6–8"
    assert limits["Research Project"]["credit_value"] == "—"
    assert set(limits) == {
        "Major",
        "Minor",
        "Multidisciplinary",
        "Ability Enhancement",
        "Skill-Based",
        "Value-Added",
        "Summer Internship",
        "Research Project",
    }
    assert all(row["total"] is None for row in three_year_table.json()["rows"])
    assert all(
        row["maximum"] is None and row["maximum_source"] is None
        for row in three_year_table.json()["rows"]
        if row["scope_type"] == "category"
    )
    three_year_total = next(row for row in three_year_table.json()["rows"] if row["scope_type"] == "total")
    assert three_year_total["credit_value"] == "120"
    assert three_year_total["minimum"] == "120.00"

    four_year_table = client.get(
        "/api/credit-table",
        headers=headers,
        params={"programme_level": "ug", "duration_years": 4},
    )
    assert four_year_table.status_code == 200
    four_year_limits = {row["category"]: row for row in four_year_table.json()["rows"]}
    assert four_year_limits["Major"]["credit_value"] == "80"
    assert four_year_limits["Minor"]["credit_value"] == "32"
    assert four_year_limits["Research Project"]["credit_value"] == "12"
    four_year_total = next(row for row in four_year_table.json()["rows"] if row["scope_type"] == "total")
    assert four_year_total["credit_value"] == "160"
    assert four_year_total["minimum"] == "160.00"

    updated_pdf = pymupdf.open()
    updated_page = updated_pdf.new_page(width=700, height=220)
    column_edges = [30, 80, 310, 365, 420, 475, 530]
    row_edges = [30, 65, 100, 135, 170]
    for x in column_edges:
        updated_page.draw_line((x, row_edges[0]), (x, row_edges[-1]))
    for y in row_edges:
        updated_page.draw_line((column_edges[0], y), (column_edges[-1], y))
    updated_rows = [
        ["S. No.", "Broad Category of Course", "", "Minimum Credit Requirement", "", ""],
        ["", "", "", "3-year UG", "", "4-year UG"],
        ["1", "Major (Core)", "70", "", "", "90"],
        ["", "Total", "130", "", "", "170"],
    ]
    for row_index, row in enumerate(updated_rows):
        for column_index, text in enumerate(row):
            if text:
                updated_page.insert_text(
                    (column_edges[column_index] + 3, row_edges[row_index] + 24),
                    text,
                    fontsize=8,
                )
    updated_pdf_bytes = updated_pdf.tobytes()
    updated_pdf.close()
    updated_upload = client.post(
        "/api/regulations",
        headers=headers,
        data={
            "title": "UGC curriculum updated",
            "issuing_authority": "University Grants Commission",
            "year": "2026",
            "version": "2.0",
            "programme_level": "ug",
        },
        files={"file": ("ugc-updated.pdf", updated_pdf_bytes, "application/pdf")},
    )
    assert updated_upload.status_code == 201, updated_upload.text
    latest_three_year = client.get(
        "/api/credit-table",
        headers=headers,
        params={"programme_level": "ug", "duration_years": 3},
    ).json()["rows"]
    latest_four_year = client.get(
        "/api/credit-table",
        headers=headers,
        params={"programme_level": "ug", "duration_years": 4},
    ).json()["rows"]
    assert next(row for row in latest_three_year if row["category"] == "Major")["credit_value"] == "70"
    assert next(row for row in latest_four_year if row["category"] == "Major")["credit_value"] == "90"
    assert next(row for row in latest_three_year if row["scope_type"] == "total")["credit_value"] == "130"
    assert next(row for row in latest_four_year if row["scope_type"] == "total")["credit_value"] == "170"

    minimum_override = client.put(
        "/api/credit-table/overrides",
        headers=headers,
        json={
            "programme_level": "ug",
            "scope_type": "category",
            "category": "Major",
            "limit_type": "minimum",
            "value": "65",
        },
    )
    assert minimum_override.status_code == 422, minimum_override.text

    overridden = client.put(
        "/api/credit-table/overrides",
        headers=headers,
        json={
            "programme_level": "ug",
            "scope_type": "category",
            "category": "Major",
            "limit_type": "maximum",
            "value": "85",
        },
    )
    assert overridden.status_code == 200, overridden.text
    major_limit = next(
        row
        for row in client.get(
            "/api/credit-table",
            headers=headers,
            params={"programme_level": "ug", "duration_years": 3},
        ).json()["rows"]
        if row["category"] == "Major"
    )
    assert major_limit["maximum"] == "85.00"
    assert major_limit["maximum_source"]["manual"] is True
    semester_overridden = client.put(
        "/api/credit-table/overrides",
        headers=headers,
        json={
            "programme_level": "ug",
            "scope_type": "category",
            "category": "Major",
            "semester": 2,
            "limit_type": "maximum",
            "value": "35",
        },
    )
    assert semester_overridden.status_code == 200, semester_overridden.text
    semester_major_limit = next(
        row
        for row in client.get(
            "/api/credit-table",
            headers=headers,
            params={"programme_level": "ug", "duration_years": 3},
        ).json()["rows"]
        if row["category"] == "Major" and row["semester"] == 2
    )
    assert semester_major_limit["maximum"] == "35.00"
    assert semester_major_limit["maximum_source"]["manual"] is True
    distribution_override = client.put(
        "/api/credit-table/overrides",
        headers=headers,
        json={
            "programme_level": "ug",
            "table_view": "distribution",
            "scope_type": "category",
            "category": "Major",
            "semester": 2,
            "limit_type": "maximum",
            "value": "40",
        },
    )
    assert distribution_override.status_code == 200, distribution_override.text
    distribution_major = next(
        row
        for row in client.get(
            "/api/credit-table",
            headers=headers,
            params={
                "programme_level": "ug",
                "duration_years": 3,
                "table_view": "distribution",
            },
        ).json()["rows"]
        if row["category"] == "Major" and row["semester"] == 2
    )
    assert distribution_major["maximum"] == "40.00"
    assert semester_major_limit["maximum"] == "35.00"

    updated_limit_override = client.put(
        "/api/credit-table/overrides",
        headers=headers,
        json={
            "programme_level": "ug",
            "scope_type": "category",
            "category": "Major",
            "semester": 2,
            "limit_type": "maximum",
            "value": "36",
        },
    )
    assert updated_limit_override.status_code == 200, updated_limit_override.text
    limit_rows = client.get(
        "/api/credit-table",
        headers=headers,
        params={"programme_level": "ug", "duration_years": 3},
    ).json()["rows"]
    assert next(
        row for row in limit_rows
        if row["category"] == "Major" and row["semester"] == 2
    )["maximum"] == "36.00"
    distribution_rows = client.get(
        "/api/credit-table",
        headers=headers,
        params={
            "programme_level": "ug",
            "duration_years": 3,
            "table_view": "distribution",
        },
    ).json()["rows"]
    distribution_major = next(
        row for row in distribution_rows
        if row["category"] == "Major" and row["semester"] == 2
    )
    assert distribution_major["maximum"] == "40.00"
    reverted_distribution = client.delete(
        f"/api/credit-table/overrides/{distribution_major['maximum_source']['override_id']}",
        headers=headers,
    )
    assert reverted_distribution.status_code == 200, reverted_distribution.text
    restored_distribution_major = next(
        row
        for row in reverted_distribution.json()["rows"]
        if row["category"] == "Major"
    )
    assert restored_distribution_major["maximum"] is None
    client.delete(
        f"/api/credit-table/overrides/{semester_major_limit['maximum_source']['override_id']}",
        headers=headers,
    )
    restored = client.delete(
        f"/api/credit-table/overrides/{major_limit['maximum_source']['override_id']}",
        headers=headers,
    )
    major_limit = next(
        row for row in client.get(
            "/api/credit-table",
            headers=headers,
            params={"programme_level": "ug", "duration_years": 3},
        ).json()["rows"]
        if row["category"] == "Major"
    )
    assert major_limit["maximum"] is None
    assert major_limit["maximum_source"] is None


def test_complete_curriculum_source_preferences(client, monkeypatch):
    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers).json()[0]
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Source Preference Programme",
            "degree_type": "B.Sc.",
            "level": "ug",
            "duration_years": 1,
            "semester_count": 2,
            "academic_year": "2027-2028",
        },
    ).json()
    saved_courses = client.put(
        f"/api/courses/library/{programme['id']}",
        headers=headers,
        json={
            "course_name": "Source Preference Programme",
            "course_code": "SPP-2027",
            "faculty_school": "Science",
            "department": "Science",
            "description": "Test course source preferences.",
            "regulation_year": "2027",
            "academic_year": "2027-2028",
            "status": "active",
            "papers": [{
                "semester": 1,
                "paper_code": "SPP101",
                "paper_title": "Foundations",
                "paper_type": "Theory",
                "category": "Core",
                "lecture_hours": 3,
                "tutorial_hours": 0,
                "practical_hours": 0,
                "internal_marks": 20,
                "external_marks": 80,
                "credits": 3,
            }],
        },
    )
    assert saved_courses.status_code == 200
    generation_sources = []
    saved_preferences = []
    saved_template_ids = []
    saved_template_heading_colors = []

    def inspect_generation(job_id, database_bind):
        with sessionmaker(bind=database_bind)() as db:
            job = db.get(CurriculumGenerationJob, job_id)
            state = job.curriculum["_generation_state"]
            generation_sources.append(state["course_library"])
            saved_preferences.append(state["generation_preferences"])
            saved_template_ids.append(state["template_id"])
            saved_template_heading_colors.append(state["template_style"]["heading_color"])

    monkeypatch.setattr(settings, "gemini_api_key", "test-api-key")
    monkeypatch.setattr("app.routers.ai_generation._run_generation_job", inspect_generation)

    library_only = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={"source_preference": (None, "library_only")},
    )
    assert library_only.status_code == 409
    assert "Missing semesters: 2" in library_only.json()["detail"]

    oversized_preferences = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={"generation_preferences": (None, "x" * 2001)},
    )
    assert oversized_preferences.status_code == 422
    invalid_template = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={"template_id": (None, "unrecognized")},
    )
    assert invalid_template.status_code == 422

    library_with_ai = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={
            "source_preference": (None, "library_with_ai"),
            "generation_preferences": (None, " Prioritize practical laboratory learning. "),
            "template_id": (None, "minimal"),
        },
    )
    ai_only = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={"source_preference": (None, "ai_only")},
    )
    assert library_with_ai.status_code == 201, library_with_ai.text
    assert ai_only.status_code == 201, ai_only.text
    assert [course["course_code"] for course in generation_sources[0]] == ["SPP101"]
    assert generation_sources[1] == []
    assert saved_preferences == ["Prioritize practical laboratory learning.", None]
    assert saved_template_ids == ["minimal", "classic"]
    assert saved_template_heading_colors == ["222222", "1f3864"]

    ai_programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "AI-only Source Programme",
            "degree_type": "B.Sc.",
            "level": "ug",
            "duration_years": 1,
            "semester_count": 1,
            "academic_year": "2027-2028",
        },
    ).json()
    ai_without_library = client.post(
        f"/api/ai-generation/programmes/{ai_programme['id']}",
        headers=headers,
        files={"source_preference": (None, "ai_only")},
    )
    assert ai_without_library.status_code == 201, ai_without_library.text
    assert generation_sources[2] == []


def test_curriculum_generation_stream_includes_incremental_preview(client, monkeypatch):
    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers).json()[0]
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Streaming Preview Programme",
            "degree_type": "B.Sc.",
            "level": "ug",
            "duration_years": 1,
            "semester_count": 1,
            "academic_year": "2027-2028",
        },
    ).json()

    def finish_with_partial_preview(job_id, database_bind):
        with sessionmaker(bind=database_bind)() as db:
            job = db.get(CurriculumGenerationJob, job_id)
            job.status = "failed"
            job.failure_reason = "Test generation stopped."
            job.curriculum = {
                "_progress": {
                    "stage": "generating_semesters",
                    "completed_semesters": 1,
                    "total_semesters": 1,
                    "current_semester": None,
                    "message": "Semester 1 of 1 saved.",
                },
                "_partial_curriculum": {
                    "programme_overview": "A live preview of the generated programme.",
                    "semesters": [],
                },
            }
            db.commit()

    monkeypatch.setattr(settings, "gemini_api_key", "test-api-key")
    monkeypatch.setattr("app.routers.ai_generation._run_generation_job", finish_with_partial_preview)
    created = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={"source_preference": (None, "ai_only")},
    )
    assert created.status_code == 201, created.text

    streamed = client.get(f"/api/ai-generation/{created.json()['id']}/stream", headers=headers)
    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    event = json.loads(streamed.text.split("data: ", 1)[1].splitlines()[0])
    assert event["type"] == "snapshot"
    assert event["generation"]["status"] == "failed"
    assert event["generation"]["partial_curriculum"]["programme_overview"] == (
        "A live preview of the generated programme."
    )


def test_illustration_quota_failure_preserves_completed_curriculum(client, monkeypatch):
    from fastapi import HTTPException
    from app.schemas import GeneratedCurriculumContent

    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers).json()[0]
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Image Quota Resilience Programme",
            "degree_type": "B.Sc.",
            "level": "ug",
            "duration_years": 1,
            "semester_count": 1,
            "academic_year": "2027-2028",
        },
    ).json()
    generated = GeneratedCurriculumContent.model_validate({
        "programme_overview": "A complete programme overview for the image-quota test.",
        "programme_educational_objectives": ["Prepare learners for advanced academic study."],
        "programme_outcomes": [{"code": "PO1", "statement": "Apply foundational academic knowledge."}],
        "programme_specific_outcomes": [{"code": "PSO1", "statement": "Apply subject-specific methods."}],
        "semesters": [{
            "semester_number": 1,
            "title": "Foundations",
            "courses": [{
                "course_code": "IMG101",
                "title": "Academic Foundations",
                "category": "Core",
                "origin": "ai_generated",
                "credits": 3,
                "lecture_hours": 3,
                "tutorial_hours": 0,
                "practical_hours": 0,
                "description": "An introduction to academic foundations.",
                "learning_objectives": ["Explain foundational concepts."],
                "course_outcomes": [{"code": "CO1", "statement": "Explain foundational academic concepts."}],
                "units": [{"unit_number": 1, "title": "Foundations", "topics": ["Core concepts"]}],
                "teaching_methods": ["Seminar"],
                "assessment_methods": ["Written examination"],
                "learning_resources": ["Verified course text"],
            }],
        }],
        "co_po_mapping": [{"course_code": "IMG101", "course_outcome_code": "CO1", "programme_outcome_codes": ["PO1"]}],
        "co_pso_mapping": [{"course_code": "IMG101", "course_outcome_code": "CO1", "programme_outcome_codes": ["PSO1"]}],
    })

    async def generate_curriculum(**_kwargs):
        return generated

    async def generate_illustrations(**_kwargs):
        raise HTTPException(status_code=429, detail="Image generation quota exceeded.")

    monkeypatch.setattr(settings, "gemini_api_key", "test-api-key")
    monkeypatch.setattr("app.routers.ai_generation.generate_curriculum_with_gemini", generate_curriculum)
    monkeypatch.setattr("app.routers.ai_generation.generate_curriculum_illustrations", generate_illustrations)

    response = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={"source_preference": (None, "ai_only")},
    )

    assert response.status_code == 201, response.text
    result = client.get(f"/api/ai-generation/{response.json()['id']}", headers=headers).json()
    assert result["status"] == "completed", result
    assert result["curriculum"]["semesters"][0]["courses"][0]["course_code"] == "IMG101"
    assert any("Image generation quota exceeded." in warning for warning in result["warnings"])


def test_generated_curriculum_change_is_validated_and_persisted(client, monkeypatch):
    from app.schemas import CurriculumEditOperation

    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers).json()[0]
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "Curriculum Changes Programme",
            "degree_type": "B.Sc.",
            "level": "ug",
            "duration_years": 1,
            "semester_count": 1,
            "academic_year": "2027-2028",
        },
    ).json()

    def finish_with_curriculum(job_id, database_bind):
        content = {
            "programme_overview": "A programme overview for edit persistence testing.",
            "programme_educational_objectives": ["Build foundational knowledge."],
            "programme_outcomes": [{"code": "PO1", "statement": "Apply foundational knowledge."}],
            "programme_specific_outcomes": [{"code": "PSO1", "statement": "Apply subject methods."}],
            "semesters": [{
                "semester_number": 1,
                "title": "Foundations",
                "courses": [{
                    "course_code": "TEST101",
                    "title": "Business Basics",
                    "category": "Core",
                    "origin": "ai_generated",
                    "credits": "3",
                    "lecture_hours": "2",
                    "tutorial_hours": "1",
                    "practical_hours": "0",
                    "description": "An introduction to business concepts.",
                    "learning_objectives": ["Explain basic business concepts."],
                    "course_outcomes": [{
                        "code": "CO1",
                        "statement": "Explain and apply foundational business concepts.",
                    }],
                    "units": [{
                        "unit_number": 1,
                        "title": "Introduction",
                        "topics": ["Core concepts"],
                    }],
                    "teaching_methods": ["Lecture"],
                    "assessment_methods": ["Assignment"],
                    "learning_resources": ["Verified course material."],
                }],
            }],
            "co_po_mapping": [{
                "course_code": "TEST101",
                "course_outcome_code": "CO1",
                "programme_outcome_codes": ["PO1"],
            }],
            "co_pso_mapping": [{
                "course_code": "TEST101",
                "course_outcome_code": "CO1",
                "programme_outcome_codes": ["PSO1"],
            }],
            "credit_distribution": [{"semester_number": 1, "credits": "3"}],
        }
        with sessionmaker(bind=database_bind)() as db:
            job = db.get(CurriculumGenerationJob, job_id)
            job.status = "completed"
            job.curriculum = content
            db.commit()

    async def suggest_credit_change(**_kwargs):
        return [CurriculumEditOperation(
            op="replace",
            path="/semesters/0/courses/0/credits",
            value="4",
        )]

    monkeypatch.setattr(settings, "gemini_api_key", "test-api-key")
    monkeypatch.setattr("app.routers.ai_generation._run_generation_job", finish_with_curriculum)
    monkeypatch.setattr("app.routers.ai_generation.generate_curriculum_edit_operations", suggest_credit_change)
    created = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={"source_preference": (None, "ai_only")},
    )
    assert created.status_code == 201, created.text

    changed = client.post(
        f"/api/ai-generation/{created.json()['id']}/changes",
        headers=headers,
        json={"instruction": "Change Business Basics to 4 credits."},
    )
    assert changed.status_code == 200, changed.text
    curriculum = changed.json()["curriculum"]
    assert curriculum["semesters"][0]["courses"][0]["credits"] == "4"
    assert curriculum["semesters"][0]["courses"][0]["title"] == "Business Basics"
    assert curriculum["credit_distribution"] == [{"semester_number": 1, "credits": "4"}]

    persisted = client.get(
        f"/api/ai-generation/{created.json()['id']}",
        headers=headers,
    )
    assert persisted.json()["curriculum"] == curriculum


def test_curriculum_library_versions_exports_and_university_scoped_publishing(client, monkeypatch):
    from io import BytesIO

    import pymupdf
    from docx import Document as WordDocument
    from app.schemas import GeneratedCurriculumContent

    headers = admin_headers(client)
    university = client.get("/api/universities", headers=headers, params={"search": "ABC"}).json()[0]
    programme = client.post(
        "/api/programmes",
        headers=headers,
        json={
            "university_id": university["id"],
            "name": "B.A. Library Test",
            "degree_type": "B.A.",
            "level": "ug",
            "duration_years": 1,
            "semester_count": 1,
            "academic_year": "2027-2028",
        },
    ).json()
    course_library = client.put(
        f"/api/courses/library/{programme['id']}",
        headers=headers,
        json={
            "course_name": "B.A. Library Test",
            "course_code": "LIBCOURSE",
            "faculty_school": "Arts",
            "department": "Humanities",
            "description": "A test programme course catalogue.",
            "regulation_year": "2027",
            "academic_year": "2027-2028",
            "status": "active",
            "papers": [{
                "semester": 1,
                "paper_code": "LIB101",
                "paper_title": "Foundations",
                "paper_type": "Theory",
                "category": "Core",
                "lecture_hours": 3,
                "tutorial_hours": 0,
                "practical_hours": 0,
                "internal_marks": 20,
                "external_marks": 80,
                "credits": 120,
            }],
        },
    )
    assert course_library.status_code == 200, course_library.text
    sample_curriculum_text = (
        "Reference PDF format: Programme Objectives, Semester-wise Course Code and L-T-P tables. "
        + ("Reference layout example. " * 1_500)
    ).strip()
    monkeypatch.setattr(
        "app.routers.ai_generation.extract_pdf_pages",
        lambda _content: [sample_curriculum_text],
    )
    sample_template_style = {
        "page_width": 600,
        "page_height": 800,
        "body_font": "Times New Roman",
        "body_font_size": 12,
        "heading_color": "1f3864",
        "accent_color": "1f6b75",
        "table_header_color": "1f3864",
        "table_total_color": "c99500",
        "rule_color": "1f6b75",
    }
    monkeypatch.setattr(
        "app.routers.ai_generation.extract_curriculum_template_style",
        lambda _content: sample_template_style,
    )
    generated_payload = {
        "programme_overview": "A complete one-semester programme draft prepared for library review.",
        "programme_educational_objectives": ["Prepare learners for advanced academic study."],
        "programme_outcomes": [{"code": "PO1", "statement": "Apply foundational academic knowledge."}],
        "programme_specific_outcomes": [{"code": "PSO1", "statement": "Apply subject-specific learning methods."}],
        "semesters": [{
            "semester_number": 1,
            "title": "Foundation semester",
            "courses": [{
                "course_code": "LIB101",
                "title": "Foundations",
                "category": "Core",
                "credits": 120,
                "lecture_hours": 3,
                "tutorial_hours": 0,
                "practical_hours": 0,
                "description": "A substantive foundation course for this sample programme.",
                "learning_objectives": ["Understand key academic foundations."],
                "course_outcomes": [{"code": "CO1", "statement": "Explain foundational academic concepts."}],
                "units": [{"unit_number": 1, "title": "Core foundations", "topics": ["Core concepts"]}],
                "teaching_methods": ["Seminar"],
                "assessment_methods": ["Research assignment"],
                "learning_resources": ["Sample academic text"],
            }],
        }],
        "co_po_mapping": [{"course_code": "LIB101", "course_outcome_code": "CO1", "programme_outcome_codes": ["PO1"]}],
        "co_pso_mapping": [{"course_code": "LIB101", "course_outcome_code": "CO1", "programme_outcome_codes": ["PSO1"]}],
    }
    image_document = pymupdf.open()
    image_page = image_document.new_page(width=64, height=48)
    encoded_illustration = base64.b64encode(image_page.get_pixmap().tobytes("png")).decode("ascii")
    image_document.close()

    async def fake_gemini_generation(
        *,
        model,
        programme,
        course_library,
        credit_table,
        sample_curriculum=None,
        generation_preferences=None,
        on_progress=None,
    ):
        assert model == "gemini-3.1-flash-lite"
        assert [course["course_code"] for course in course_library] == ["LIB101"]
        assert generation_preferences == "Emphasize practical assessment."
        assert sample_curriculum.endswith(sample_curriculum_text)
        assert "[Page 1]" in sample_curriculum
        if on_progress:
            on_progress({
                "stage": "generating_semesters",
                "completed_semesters": 1,
                "total_semesters": 1,
                "current_semester": None,
                "message": "Semester 1 of 1 saved.",
                "sample_structure": {
                    "section_order": ["Programme Outcomes", "Programme Overview"],
                    "syllabus_sections": ["Sample Assessment Rubric"],
                },
                "partial_curriculum": {
                    **generated_payload,
                    "semesters": generated_payload["semesters"],
                },
            })
        return GeneratedCurriculumContent.model_validate(generated_payload)

    monkeypatch.setattr("app.config.settings.gemini_api_key", "test-api-key")
    monkeypatch.setattr("app.routers.ai_generation.generate_curriculum_with_gemini", fake_gemini_generation)

    async def fake_illustrations(**_kwargs):
        return [{
            "placement": "cover",
            "section_key": None,
            "course_code": None,
            "caption": None,
            "mime_type": "image/png",
            "data": encoded_illustration,
        }]

    monkeypatch.setattr("app.routers.ai_generation.generate_curriculum_illustrations", fake_illustrations)
    credit_rule_rows = [
        {
            "scope_type": "category",
            "category": category,
            "semester": None,
            "minimum": str(minimum),
            "maximum": None,
        }
        for category, minimum in (
            ("Ability Enhancement", 8),
            ("Major", 60),
            ("Minor", 24),
            ("Multidisciplinary", 9),
            ("Skill-Based", 9),
            ("Summer Internship", 2),
            ("Value-Added", 6),
        )
    ]
    credit_rule_rows.append({
        "scope_type": "total",
        "category": None,
        "semester": None,
        "minimum": "140",
        "maximum": None,
    })
    monkeypatch.setattr(
        "app.routers.ai_generation.get_programme_credit_table",
        lambda *_args: SimpleNamespace(model_dump=lambda **_kwargs: {"rows": credit_rule_rows}),
    )
    generation = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={
            "sample_curriculum": ("reference.pdf", b"%PDF-test", "application/pdf"),
            "generation_preferences": (None, "Emphasize practical assessment."),
        },
    )
    assert generation.status_code == 201, generation.text
    generation_job = generation.json()
    assert "regulatory_references" not in generation_job
    assert "validation_status" not in generation_job
    assert "credit_rule_warnings" not in generation_job
    completed_generation = client.get(
        f"/api/ai-generation/{generation_job['id']}",
        headers=headers,
    )
    assert completed_generation.status_code == 200, completed_generation.text
    assert completed_generation.json()["status"] == "completed"
    assert completed_generation.json()["progress"] is None
    assert "credit_rule_warnings" not in completed_generation.json()
    assert "_generated_illustrations" not in completed_generation.json()["curriculum"]

    direct_pdf = client.get(
        f"/api/ai-generation/{generation_job['id']}/export",
        headers=headers,
        params={"format": "pdf"},
    )
    direct_docx = client.get(
        f"/api/ai-generation/{generation_job['id']}/export",
        headers=headers,
        params={"format": "docx"},
    )
    assert direct_pdf.status_code == 200, direct_pdf.text
    assert direct_pdf.content.startswith(b"%PDF-")
    with pymupdf.open(stream=direct_pdf.content, filetype="pdf") as exported_pdf:
        assert exported_pdf[0].rect.width == 600
        assert exported_pdf[0].rect.height == 800
        assert exported_pdf[0].get_images()
    assert direct_docx.status_code == 200, direct_docx.text
    assert direct_docx.content.startswith(b"PK")
    exported_docx = WordDocument(BytesIO(direct_docx.content))
    assert len(exported_docx.inline_shapes) == 1
    exported_text = [paragraph.text for paragraph in exported_docx.paragraphs]
    normalized_exported_text = [text.upper() for text in exported_text]
    assert normalized_exported_text.index("PROGRAMME OUTCOMES") < normalized_exported_text.index("PROGRAMME OVERVIEW")
    assert any("SAMPLE ASSESSMENT RUBRIC" in text for text in normalized_exported_text)

    created = client.post(
        "/api/curricula",
        headers=headers,
        json={"generation_job_id": generation_job["id"], "title": "Library test curriculum"},
    )
    assert created.status_code == 201, created.text
    curriculum = created.json()
    assert curriculum["status"] == "draft"
    assert curriculum["current_version_number"] == 1
    assert curriculum["generation_job_id"] == generation_job["id"]
    assert "_generated_illustrations" not in curriculum["current_version"]["content"]
    assert client.post(
        "/api/curricula",
        headers=headers,
        json={"generation_job_id": generation_job["id"]},
    ).status_code == 409

    for file_format, expected_content_type, expected_prefix in (
        ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK"),
        ("pdf", "application/pdf", b"%PDF-"),
    ):
        export = client.get(
            f"/api/curricula/{curriculum['id']}/versions/1/export",
            headers=headers,
            params={"format": file_format},
        )
        assert export.status_code == 200, export.text
        assert export.headers["content-type"] == expected_content_type
        assert export.content.startswith(expected_prefix)
        if file_format == "docx":
            exported_document = WordDocument(BytesIO(export.content))
            exported_text = "\n".join([
                *(paragraph.text for paragraph in exported_document.paragraphs),
                *(
                    cell.text
                    for table in exported_document.tables
                    for row in table.rows
                    for cell in row.cells
                ),
            ])
        else:
            with pymupdf.open(stream=export.content, filetype="pdf") as exported_document:
                exported_text = "\n".join(page.get_text() for page in exported_document)
                assert exported_document[0].rect.width == 600
                assert exported_document[0].rect.height == 800
        normalized_exported_text = exported_text.replace("\xa0", " ").replace("\xad", "-")
        assert "Library test curriculum" in normalized_exported_text
        assert "Foundations".casefold() in normalized_exported_text.casefold()

    edited_content = curriculum["current_version"]["content"]
    edited_content["semesters"][0]["courses"][0]["title"] = "Updated foundations"
    edited = client.patch(
        f"/api/curricula/{curriculum['id']}",
        headers=headers,
        json={"content": edited_content},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["current_version_number"] == 2
    version_two_pdf = client.get(
        f"/api/curricula/{curriculum['id']}/versions/2/export",
        headers=headers,
        params={"format": "pdf"},
    )
    assert version_two_pdf.status_code == 200, version_two_pdf.text
    with pymupdf.open(stream=version_two_pdf.content, filetype="pdf") as exported_pdf:
        assert exported_pdf[0].get_images()
    history = client.get(f"/api/curricula/{curriculum['id']}/versions", headers=headers)
    assert [version["version_number"] for version in history.json()] == [1, 2]
    assert history.json()[0]["content"]["semesters"][0]["courses"][0]["title"] == "Foundations"
    filtered = client.get("/api/curricula", headers=headers, params={"search": "Library test"})
    assert filtered.status_code == 200
    assert filtered.json()[0]["id"] == curriculum["id"]

    disposable_generation = client.post(
        f"/api/ai-generation/programmes/{programme['id']}",
        headers=headers,
        files={
            "sample_curriculum": ("reference.pdf", b"%PDF-test", "application/pdf"),
            "generation_preferences": (None, "Emphasize practical assessment."),
        },
    )
    assert disposable_generation.status_code == 201, disposable_generation.text
    disposable_curriculum = client.post(
        "/api/curricula",
        headers=headers,
        json={"generation_job_id": disposable_generation.json()["id"], "title": "Disposable draft"},
    )
    assert disposable_curriculum.status_code == 201, disposable_curriculum.text
    deleted_draft = client.delete(
        f"/api/curricula/{disposable_curriculum.json()['id']}",
        headers=headers,
    )
    assert deleted_draft.status_code == 204
    assert client.get(
        f"/api/curricula/{disposable_curriculum.json()['id']}",
        headers=headers,
    ).status_code == 404

    foreign_university = client.post(
        "/api/universities",
        headers=headers,
        json={"name": "Foreign Review University", "code": "FRU001"},
    ).json()
    foreign_reviewer = client.post(
        "/api/reviewers",
        headers=headers,
        json={
            "university_id": foreign_university["id"],
            "full_name": "Foreign Reviewer",
            "email": "foreign-reviewer@example.com",
            "password": "foreign-reviewer-password",
        },
    )
    assert foreign_reviewer.status_code == 201, foreign_reviewer.text

    reviewer_login = client.post(
        "/api/auth/login",
        json={"email": "reviewer@example.com", "password": "reviewer-test-password"},
    )
    reviewer_headers = {"Authorization": f"Bearer {reviewer_login.json()['access_token']}"}
    changed = client.post(
        "/api/auth/change-password",
        headers=reviewer_headers,
        json={
            "current_password": "reviewer-test-password",
            "new_password": "reviewer-updated-strong-password",
        },
    )
    assert changed.status_code == 200

    published = client.post(
        f"/api/curricula/{curriculum['id']}/publish",
        headers=headers,
        json={"reviewer_id": reviewer_login.json()["user"]["id"], "deadline": "2028-01-15"},
    )
    assert published.status_code == 201, published.text
    assigned_reviewer_deletion = client.delete(
        f"/api/reviewers/{reviewer_login.json()['user']['id']}",
        headers=headers,
    )
    assert assigned_reviewer_deletion.status_code == 409
    assert "review history" in assigned_reviewer_deletion.json()["detail"]
    assert client.delete(f"/api/curricula/{curriculum['id']}", headers=headers).status_code == 409
    assignment = published.json()["assignment"]
    assert assignment["status"] == "pending"
    assert assignment["version_number"] == 2
    assert "validation_status" not in assignment
    notifications = client.get("/api/curricula/reviewer/notifications", headers=reviewer_headers)
    assert notifications.status_code == 200
    assert notifications.json()[0]["assignment_id"] == assignment["id"]
    marked_read = client.post(
        f"/api/curricula/reviewer/notifications/{notifications.json()[0]['id']}/read",
        headers=reviewer_headers,
    )
    assert marked_read.status_code == 200
    assert marked_read.json()["read_at"]

    reviewer_assignments = client.get("/api/curricula/reviewer/assignments", headers=reviewer_headers)
    assert reviewer_assignments.status_code == 200
    assert [item["id"] for item in reviewer_assignments.json()] == [assignment["id"]]
    reviewer_download = client.get(
        f"/api/curricula/reviewer/assignments/{assignment['id']}/download",
        headers=reviewer_headers,
        params={"format": "pdf"},
    )
    assert reviewer_download.status_code == 200
    assert reviewer_download.content.startswith(b"%PDF-")

    review_detail = client.get(
        f"/api/reviews/assignments/{assignment['id']}",
        headers=reviewer_headers,
    )
    assert review_detail.status_code == 200, review_detail.text
    assert review_detail.json()["assignment"]["status"] == "under_review"
    assert review_detail.json()["curriculum_content"]["programme_overview"]
    assert client.get("/api/reviews/assignments", headers=reviewer_headers).status_code == 403

    saved_draft = client.post(
        f"/api/reviews/assignments/{assignment['id']}/comments",
        headers=reviewer_headers,
        json={
            "body": "Draft note on the course.",
            "section_path": "Semester 1 / Foundations / Course Outcomes",
            "priority": "high",
            "is_submitted": False,
        },
    )
    assert saved_draft.status_code == 201, saved_draft.text
    blocked_decision = client.post(
        f"/api/reviews/assignments/{assignment['id']}/submit",
        headers=reviewer_headers,
        json={"decision": "revision_requested"},
    )
    assert blocked_decision.status_code == 409
    submitted_comment = client.patch(
        f"/api/reviews/comments/{saved_draft.json()['id']}",
        headers=reviewer_headers,
        json={
            "body": "Please update the foundations section to clarify the expected learning outcomes.",
            "is_submitted": True,
        },
    )
    assert submitted_comment.status_code == 200, submitted_comment.text
    comment = submitted_comment.json()
    assert comment["status"] == "open"
    assert comment["version_number"] == 2

    from io import BytesIO

    from docx import Document

    correction = Document()
    correction.add_paragraph("Reviewer annotated correction for version 2.")
    correction_bytes = BytesIO()
    correction.save(correction_bytes)
    uploaded_document = client.post(
        f"/api/reviews/assignments/{assignment['id']}/documents",
        headers=reviewer_headers,
        files={
            "file": (
                "annotated-curriculum.docx",
                correction_bytes.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert uploaded_document.status_code == 201, uploaded_document.text
    uploaded_document_id = uploaded_document.json()["id"]
    secured_download = client.get(
        f"/api/reviews/documents/{uploaded_document_id}/download",
        headers=reviewer_headers,
    )
    assert secured_download.status_code == 200
    assert secured_download.content.startswith(b"PK")

    requested = client.post(
        f"/api/reviews/assignments/{assignment['id']}/submit",
        headers=reviewer_headers,
        json={"decision": "revision_requested", "message": "Please address the high-priority feedback."},
    )
    assert requested.status_code == 200, requested.text
    assert requested.json()["assignment"]["status"] == "revision_requested"
    assert client.post(
        f"/api/reviews/assignments/{assignment['id']}/submit",
        headers=reviewer_headers,
        json={"decision": "reviewer_rejected"},
    ).status_code == 422
    assert client.post(
        f"/api/reviews/admin/assignments/{assignment['id']}/final-decision",
        headers=headers,
        json={"decision": "rejected"},
    ).status_code == 422
    assert client.post(
        f"/api/reviews/admin/assignments/{assignment['id']}/final-decision",
        headers=headers,
        json={"decision": "approved"},
    ).status_code == 409
    admin_feedback = client.get("/api/reviews/assignments", headers=headers, params={"status": "revision_requested"})
    assert admin_feedback.status_code == 200, admin_feedback.text
    feedback = next(item for item in admin_feedback.json() if item["assignment"]["id"] == assignment["id"])
    assert feedback["comments"][0]["body"] == comment["body"]
    assert feedback["documents"][0]["id"] == uploaded_document_id

    reply = client.post(
        f"/api/reviews/comments/{comment['id']}/replies",
        headers=headers,
        json={"body": "We will update the course outcomes in the next version."},
    )
    assert reply.status_code == 201, reply.text
    assert reply.json()["author_role"] == "admin"
    resolved = client.patch(
        f"/api/reviews/comments/{comment['id']}/status",
        headers=headers,
        json={"status": "resolved"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    reviewer_history_view = client.get(
        f"/api/reviews/assignments/{assignment['id']}",
        headers=reviewer_headers,
    )
    assert reviewer_history_view.status_code == 200, reviewer_history_view.text
    assert reviewer_history_view.json()["comments"][0]["replies"][0]["body"] == reply.json()["body"]

    updated_content = edited.json()["current_version"]["content"]
    updated_content["programme_overview"] = "A revised two-semester programme draft that incorporates reviewer feedback."
    revised = client.patch(
        f"/api/curricula/{curriculum['id']}",
        headers=headers,
        json={"content": updated_content},
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["current_version_number"] == 3
    comparison = client.get(
        f"/api/reviews/curricula/{curriculum['id']}/compare",
        headers=headers,
        params={"from_version": 2, "to_version": 3},
    )
    assert comparison.status_code == 200, comparison.text
    assert any(change["path"] == "programme_overview" for change in comparison.json()["changes"])

    republished = client.post(
        f"/api/curricula/{curriculum['id']}/publish",
        headers=headers,
        json={"reviewer_id": reviewer_login.json()["user"]["id"]},
    )
    assert republished.status_code == 201, republished.text
    revised_assignment = republished.json()["assignment"]
    assert revised_assignment["version_number"] == 3
    assert revised_assignment["id"] != assignment["id"]
    admin_revision = WordDocument()
    admin_revision.add_paragraph("Updated administrator curriculum export.")
    admin_revision_bytes = BytesIO()
    admin_revision.save(admin_revision_bytes)
    admin_document = client.post(
        f"/api/reviews/admin/assignments/{revised_assignment['id']}/documents",
        headers=headers,
        files={
            "file": (
                "revised-curriculum.docx",
                admin_revision_bytes.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert admin_document.status_code == 201, admin_document.text
    assert admin_document.json()["uploader_name"] == "Platform Admin"
    assert client.get(
        f"/api/reviews/assignments/{revised_assignment['id']}",
        headers=reviewer_headers,
    ).status_code == 200
    revised_review = client.get(
        f"/api/reviews/assignments/{revised_assignment['id']}",
        headers=reviewer_headers,
    )
    assert any(item["id"] == admin_document.json()["id"] for item in revised_review.json()["documents"])
    assert client.get(
        f"/api/reviews/documents/{admin_document.json()['id']}/download",
        headers=reviewer_headers,
    ).status_code == 200
    approved = client.post(
        f"/api/reviews/assignments/{revised_assignment['id']}/submit",
        headers=reviewer_headers,
        json={"decision": "reviewer_recommended", "message": "The revised curriculum is recommended for final approval."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["assignment"]["status"] == "reviewer_recommended"
    assert client.post(
        f"/api/reviews/admin/assignments/{revised_assignment['id']}/final-decision",
        headers=reviewer_headers,
        json={"decision": "approved"},
    ).status_code == 403
    final_approval = client.post(
        f"/api/reviews/admin/assignments/{revised_assignment['id']}/final-decision",
        headers=headers,
        json={"decision": "approved"},
    )
    assert final_approval.status_code == 200, final_approval.text
    assert final_approval.json()["assignment"]["status"] == "approved"
    original_assignment = client.get(
        f"/api/reviews/assignments?status=revision_requested",
        headers=headers,
    )
    assert original_assignment.status_code == 200
    assert any(item["assignment"]["id"] == assignment["id"] for item in original_assignment.json())
    admin_notifications = client.get("/api/curricula/reviewer/notifications", headers=headers)
    assert admin_notifications.status_code == 200
    assert any(item["title"] == "Curriculum review completed" for item in admin_notifications.json())

    archived = client.post(f"/api/curricula/{curriculum['id']}/archive", headers=headers)
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    assert client.patch(
        f"/api/curricula/{curriculum['id']}",
        headers=headers,
        json={"title": "Should not edit archived item"},
    ).status_code == 409
    assert client.get(
        f"/api/curricula/reviewer/assignments/{assignment['id']}/download",
        headers=reviewer_headers,
        params={"format": "pdf"},
    ).status_code == 200

    foreign_login = client.post(
        "/api/auth/login",
        json={"email": "foreign-reviewer@example.com", "password": "foreign-reviewer-password"},
    )
    assert foreign_login.status_code == 200
    foreign_headers = {"Authorization": f"Bearer {foreign_login.json()['access_token']}"}
    assert client.get(
        f"/api/reviews/assignments/{assignment['id']}",
        headers=foreign_headers,
    ).status_code == 404
    assert client.get(
        f"/api/reviews/documents/{uploaded_document_id}/download",
        headers=foreign_headers,
    ).status_code == 404
    assert client.get("/api/curricula/reviewer/assignments", headers=foreign_headers).json() == []
    assert client.get("/api/curricula/reviewer/notifications", headers=foreign_headers).json() == []
    assert client.get(
        f"/api/curricula/reviewer/assignments/{assignment['id']}/download",
        headers=foreign_headers,
        params={"format": "pdf"},
    ).status_code == 404
