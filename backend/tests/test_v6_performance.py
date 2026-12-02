"""Tests for F4 (feedback N+1 fix), F7 (pagination across 7 routers), and F8 (activities TTL cache)."""

from contextlib import contextmanager
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import event

import cache
from database import engine
import models
from tests.test_auth import bearer, cognito, token_for  # noqa: F401


@contextmanager
def _capture_sql():
    statements: list[str] = []

    def _before_cursor_execute(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)


def _domain_selects(statements: list[str]) -> list[str]:
    result = []
    for stmt in statements:
        upper = stmt.lstrip().upper()
        if not upper.startswith("SELECT"):
            continue
        if "FROM users" in stmt or "FROM revoked_tokens" in stmt:
            continue
        result.append(stmt)
    return result


def _seed_feedback_with_distinct_lookups(db_session, count: int) -> None:
    partner = models.Partner(name=f"Partner {count}", type="university")
    db_session.add(partner)
    db_session.flush()
    for i in range(count):
        src = models.FeedbackSource(code=f"src_{count}_{i}", name_th=f"ช่องทาง {count}-{i}")
        resp_type = models.RespondentType(code=f"resp_{count}_{i}", name_th=f"ผู้ตอบ {count}-{i}")
        db_session.add_all([src, resp_type])
        db_session.flush()
        fb = models.Feedback(
            title=f"Feedback {count}-{i}",
            comment="Useful comment",
            date=date(2026, 1, 1),
            partner_id=partner.id,
            feedback_source_id=src.id,
            respondent_type_id=resp_type.id,
            is_published=True,
        )
        db_session.add(fb)
    db_session.commit()


# ---------------------------------------------------------------------------
# F4: N+1 elimination in backend/routers/feedback.py
# ---------------------------------------------------------------------------


def test_feedback_list_uses_constant_queries_regardless_of_distinct_lookups(client, db_session, cognito):
    headers = bearer(token_for(client, "staff"))

    _seed_feedback_with_distinct_lookups(db_session, 5)
    with _capture_sql() as stmts_5:
        resp_5 = client.get("/api/v1/feedback/", headers=headers)
    assert resp_5.status_code == 200
    assert len(resp_5.json()) == 5
    selects_5 = _domain_selects(stmts_5)

    # Add 10 more rows with 10 more distinct FeedbackSource + RespondentType rows (total 15)
    _seed_feedback_with_distinct_lookups(db_session, 10)
    db_session.expire_all()
    with _capture_sql() as stmts_15:
        resp_15 = client.get("/api/v1/feedback/", headers=headers)
    assert resp_15.status_code == 200
    data_15 = resp_15.json()
    assert len(data_15) == 15
    assert all(item["source"] and item["respondentTypeName"] for item in data_15)
    selects_15 = _domain_selects(stmts_15)

    assert len(selects_5) == len(selects_15) == 3
    assert not any("FROM feedback_sources" in s for s in selects_15)
    assert not any("FROM respondent_types" in s for s in selects_15)

    with _capture_sql() as stmts_manage:
        resp_manage = client.get("/api/v1/feedback/manage", headers=headers)
    assert resp_manage.status_code == 200
    assert len(resp_manage.json()) == 15
    manage_selects = _domain_selects(stmts_manage)
    assert len(manage_selects) == 2
    assert not any("FROM feedback_sources" in s for s in manage_selects)
    assert not any("FROM respondent_types" in s for s in manage_selects)


# ---------------------------------------------------------------------------
# F7: Backward-compatible pagination across all 7 routers (15 endpoints)
# ---------------------------------------------------------------------------


def _public_partner(db_session, idx: int, owner_user_id: int | None = None) -> models.Partner:
    src = models.Source(
        source_url=f"https://example.test/p/{idx}",
        source_type="official_page",
        source_checked_at=datetime.now(timezone.utc),
        verification_status="verified",
    )
    partner = models.Partner(
        name=f"Partner {idx:02d}",
        type="university",
        country_code="TH",
        description="Public partner",
        website_url="https://example.test",
        is_published=True,
        owner_user_id=owner_user_id,
        sources=[src],
    )
    db_session.add(partner)
    db_session.flush()
    return partner


def _public_document(db_session, partner: models.Partner, idx: int, owner_user_id: int | None = None) -> models.Document:
    src = models.Source(
        source_url=f"https://example.test/d/{idx}",
        source_type="official_document",
        source_checked_at=datetime.now(timezone.utc),
        verification_status="verified",
    )
    doc = models.Document(
        name=f"Agreement {idx:02d}",
        doc_type="mou",
        document_kind="agreement",
        file_availability="metadata_only",
        partner=partner,
        is_published=True,
        cstu_status="keep",
        owner_user_id=owner_user_id,
        sources=[src],
    )
    db_session.add(doc)
    db_session.flush()
    return doc


@pytest.fixture
def paginated_dataset(client, db_session, cognito):
    tokens = {role: bearer(token_for(client, role)) for role in models.ROLES}
    staff = db_session.query(models.User).filter_by(email="staff@example.test").one()
    student = db_session.query(models.User).filter_by(email="student@example.test").one()

    # Create extra student users so /users/ and /users/students have >= 4 rows
    for i in range(3):
        db_session.add(
            models.User(
                cognito_sub=f"stu-extra-{i}",
                email=f"stu{i}@example.test",
                role="student",
                is_active=True,
                created_at=datetime.now(timezone.utc),
            )
        )
    db_session.flush()

    partners = [_public_partner(db_session, i, owner_user_id=staff.id) for i in range(4)]
    docs = [_public_document(db_session, partners[i], i, owner_user_id=staff.id) for i in range(4)]

    # Seed 4 published activities with identical date to verify id.asc() tie-breaker!
    for i in range(4):
        db_session.add(
            models.Activity(
                name=f"Activity {i:02d}",
                date=date(2026, 8, 1),
                date_kind="event",
                date_precision="day",
                partner=partners[i],
                mou_document=docs[i],
                is_published=True,
                owner_user_id=staff.id,
            )
        )

    # Seed 4 exchange records (3 published, 1 unpublished, all owned/linked for /mine)
    for i in range(4):
        db_session.add(
            models.ExchangeStudent(
                name=f"Exchange {i:02d}",
                type="outbound",
                is_published=(i < 3),
                partner=partners[i],
                user_id=student.id,
                owner_user_id=staff.id,
            )
        )

    # Seed 5 feedback rows (3 published, 2 unpublished) + 4 improvements
    src = db_session.query(models.FeedbackSource).first()
    resp_type = db_session.query(models.RespondentType).first()
    feedbacks = []
    for i in range(5):
        fb = models.Feedback(
            title=f"FB {i:02d}",
            comment="Comment",
            date=date(2026, 5, 1),
            partner=partners[0],
            feedback_source=src,
            respondent_type=resp_type,
            submitted_by_user_id=student.id,
            is_published=(i < 3),
        )
        db_session.add(fb)
        feedbacks.append(fb)
    db_session.flush()

    for i in range(4):
        db_session.add(
            models.Improvement(
                title=f"Imp {i:02d}",
                status="planned",
                action_date=date(2026, 6, 1),
                feedbacks=[feedbacks[i]],
                created_by_user_id=staff.id,
                created_at=datetime.now(timezone.utc),
            )
        )

    db_session.commit()
    return tokens


@pytest.mark.parametrize(
    "endpoint,role,expected_total",
    [
        ("/api/v1/partners/", None, 4),
        ("/api/v1/partners/manage", "staff", 4),
        ("/api/v1/documents/", None, 4),
        ("/api/v1/documents/manage", "staff", 4),
        ("/api/v1/activities/", None, 4),
        ("/api/v1/activities/manage", "staff", 4),
        ("/api/v1/feedback/", None, 3),
        ("/api/v1/feedback/", "staff", 5),
        ("/api/v1/feedback/mine", "student", 5),
        ("/api/v1/feedback/manage", "staff", 5),
        ("/api/v1/exchange/", None, 3),
        ("/api/v1/exchange/mine", "student", 4),
        ("/api/v1/users/", "admin", 8),
        ("/api/v1/users/students", "staff", 4),
        ("/api/v1/improvements/feedback-options", "staff", 5),
        ("/api/v1/improvements/", "staff", 4),
    ],
)
def test_all_15_endpoints_paginate_and_set_x_total_count(client, paginated_dataset, endpoint, role, expected_total):
    headers = paginated_dataset[role] if role else {}

    full = client.get(endpoint, headers=headers)
    assert full.status_code == 200
    full_data = full.json()
    assert isinstance(full_data, list)
    assert len(full_data) == expected_total
    assert int(full.headers["X-Total-Count"]) == expected_total

    page1 = client.get(endpoint, params={"limit": 2, "offset": 0}, headers=headers)
    page2 = client.get(endpoint, params={"limit": 2, "offset": 2}, headers=headers)
    assert page1.status_code == 200 and page2.status_code == 200
    assert int(page1.headers["X-Total-Count"]) == expected_total
    assert int(page2.headers["X-Total-Count"]) == expected_total

    p1_data = page1.json()
    p2_data = page2.json()
    assert len(p1_data) == 2
    assert len(p2_data) == min(2, expected_total - 2)
    combined_ids = [row["id"] for row in p1_data] + [row["id"] for row in p2_data]
    assert combined_ids == [row["id"] for row in full_data[: len(combined_ids)]]

    # Bounds validation: limit=0, limit=501, offset=-1 -> 422
    assert client.get(endpoint, params={"limit": 0}, headers=headers).status_code == 422
    assert client.get(endpoint, params={"limit": 501}, headers=headers).status_code == 422
    assert client.get(endpoint, params={"offset": -1}, headers=headers).status_code == 422


def test_feedback_public_total_count_excludes_unpublished_and_computes_counts_on_slice(
    client, paginated_dataset
):
    public_resp = client.get("/api/v1/feedback/", params={"limit": 1, "offset": 0})
    assert public_resp.status_code == 200
    assert int(public_resp.headers["X-Total-Count"]) == 3
    assert len(public_resp.json()) == 1

    staff_resp = client.get("/api/v1/feedback/", params={"limit": 2, "offset": 0}, headers=paginated_dataset["staff"])
    assert staff_resp.status_code == 200
    assert int(staff_resp.headers["X-Total-Count"]) == 5
    items = staff_resp.json()
    assert len(items) == 2
    # Rows are ordered date desc, id desc -> FB 04 (0 imps), FB 03 (1 imp)
    assert [item["title"] for item in items] == ["FB 04", "FB 03"]
    assert [item["improvementCount"] for item in items] == [0, 1]


# ---------------------------------------------------------------------------
# F8: Short-TTL cache for public GET /activities/
# ---------------------------------------------------------------------------


def test_activities_cache_hit_preserves_headers_and_skips_db(client, paginated_dataset):
    with _capture_sql() as miss_sql:
        first = client.get("/api/v1/activities/", params={"limit": 2, "offset": 1})
    assert first.status_code == 200
    assert len(_domain_selects(miss_sql)) > 0
    assert first.headers["X-Total-Count"] == "4"
    first_json = first.json()
    assert len(first_json) == 2
    assert [a["id"] for a in first_json] == sorted(a["id"] for a in first_json)

    with _capture_sql() as hit_sql:
        second = client.get("/api/v1/activities/", params={"limit": 2, "offset": 1})
    assert second.status_code == 200
    assert _domain_selects(hit_sql) == []
    assert second.headers["X-Total-Count"] == "4"
    assert second.json() == first_json


def test_activities_cache_isolates_all_filter_params_and_skips_422(client, paginated_dataset):
    # Invalid date range returns 422 before hitting cache
    bad = client.get("/api/v1/activities/", params={"date_from": "2026-10-10", "date_to": "2026-10-01"})
    assert bad.status_code == 422

    # Different filter params produce distinct cache entries
    r1 = client.get("/api/v1/activities/", params={"search": "Activity 00"})
    r2 = client.get("/api/v1/activities/", params={"search": "Activity 01"})
    assert [x["name"] for x in r1.json()] == ["Activity 00"]
    assert [x["name"] for x in r2.json()] == ["Activity 01"]
    assert r1.headers["X-Total-Count"] == "1"
    assert r2.headers["X-Total-Count"] == "1"

    # Normalized whitespace search reuses the cached entry
    with _capture_sql() as hit_sql:
        r1_trimmed = client.get("/api/v1/activities/", params={"search": "  Activity 00  "})
    assert _domain_selects(hit_sql) == []
    assert r1_trimmed.json() == r1.json()

    # Different limit/offset do not collide
    p1 = client.get("/api/v1/activities/", params={"limit": 1, "offset": 0})
    p2 = client.get("/api/v1/activities/", params={"limit": 1, "offset": 1})
    assert p1.json()[0]["id"] != p2.json()[0]["id"]


def test_activities_cache_ttl_expiry(client, paginated_dataset, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: now[0])

    with _capture_sql() as sql_1:
        r1 = client.get("/api/v1/activities/")
    assert r1.status_code == 200
    assert len(_domain_selects(sql_1)) > 0

    now[0] = 1014.9
    with _capture_sql() as sql_2:
        r2 = client.get("/api/v1/activities/")
    assert r2.status_code == 200
    assert _domain_selects(sql_2) == []

    now[0] = 1015.0
    with _capture_sql() as sql_3:
        r3 = client.get("/api/v1/activities/")
    assert r3.status_code == 200
    assert len(_domain_selects(sql_3)) > 0


def test_activities_cache_invalidates_on_activity_partner_and_document_mutations(
    client, db_session, paginated_dataset
):
    staff_headers = paginated_dataset["staff"]

    # Prime cache
    initial = client.get("/api/v1/activities/").json()
    assert len(initial) == 4
    first_partner_id = initial[0]["partner"]["id"]
    first_mou_id = initial[0]["mouDocId"]
    assert first_mou_id is not None

    # 1) Activity create + update + delete invalidate cache
    created = client.post(
        "/api/v1/activities/",
        json={"name": "Fresh Event", "is_published": True, "date": "2026-09-01"},
        headers=staff_headers,
    )
    assert created.status_code == 201
    new_id = created.json()["id"]
    after_create = client.get("/api/v1/activities/").json()
    assert len(after_create) == 5

    client.patch(
        f"/api/v1/activities/{new_id}",
        json={"name": "Renamed Event"},
        headers=staff_headers,
    )
    after_patch = client.get("/api/v1/activities/").json()
    assert any(a["name"] == "Renamed Event" for a in after_patch)

    client.delete(f"/api/v1/activities/{new_id}", headers=staff_headers)
    after_delete = client.get("/api/v1/activities/").json()
    assert len(after_delete) == 4

    # 2) Partner update invalidates cache
    client.put(
        f"/api/v1/partners/{first_partner_id}",
        json={"name": "Renamed Public Partner"},
        headers=staff_headers,
    )
    after_partner_update = client.get("/api/v1/activities/").json()
    assert after_partner_update[0]["partner"]["name"] == "Renamed Public Partner"

    # 3) Document unpublish / publish invalidates cache
    client.post(f"/api/v1/documents/{first_mou_id}/unpublish", headers=staff_headers)
    after_doc_unpub = client.get("/api/v1/activities/").json()
    assert after_doc_unpub[0]["mouDocId"] is None

    client.post(f"/api/v1/documents/{first_mou_id}/publish", headers=staff_headers)
    after_doc_pub = client.get("/api/v1/activities/").json()
    assert after_doc_pub[0]["mouDocId"] == first_mou_id
