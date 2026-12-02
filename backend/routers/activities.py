from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import TypeAdapter
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, joinedload, selectinload, with_loader_criteria
from datetime import date
from typing import List, Literal, Optional

from public_visibility import partner_criteria, document_criteria

from cache import activities_cache, clear_activities_cache
import database
import models
import schemas
import auth
import audit

router = APIRouter(prefix="/activities", tags=["activities"])
_ACTIVITY_LIST_ADAPTER = TypeAdapter(List[schemas.ActivityResponse])


def _public_activity(activity: models.Activity) -> dict:
    """Project an ORM activity onto the public contract.

    A published activity may still reference a draft partner.  In that case
    the relationship must not reveal the draft partner through the public API.
    """
    partner = activity.partner
    public_partner = None
    if partner is not None and partner.is_published:
        public_partner = {"id": partner.id, "name": partner.name}

    return {
        "id": activity.id,
        "name": activity.name,
        "date": activity.date,
        "description": activity.description,
        "activity_type": activity.activity_type,
        "date_kind": activity.date_kind,
        "date_precision": activity.date_precision,
        "sources": [schemas.SourceResponse.model_validate(source)
                    for source in activity.sources if source.verification_status == "verified"],
        "end_date": activity.end_date,
        "participants": activity.participants,
        "location": activity.location,
        "time": activity.time,
        "status": activity.status,
        "is_open": activity.is_open,
        "scope_level": activity.scope_level,
        "mou_document_id": (activity.mou_document_id
                            if activity.mou_document and activity.mou_document.is_published else None),
        "partner": public_partner,
    }


@router.get("/", response_model=List[schemas.ActivityResponse])
def list_published_activities(
    search: str | None = None,
    activity_type: str | None = None,
    status: str | None = None,
    scope_level: Literal["program", "faculty", "university"] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(database.get_db),
):
    """List, search and filter published activities."""

    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must not exceed date_to")

    normalized_search = search.strip() if search and search.strip() else None
    cache_key = (
        normalized_search,
        activity_type or None,
        status or None,
        scope_level,
        date_from,
        date_to,
        limit,
        offset,
    )
    cached = activities_cache.get(cache_key)
    if cached is not None:
        payload_bytes, total = cached
        return Response(
            content=payload_bytes,
            media_type="application/json",
            headers={"X-Total-Count": str(total)},
        )

    query = (
        db.query(models.Activity)
        .options(
            joinedload(models.Activity.partner),
            selectinload(models.Activity.sources),
            joinedload(models.Activity.mou_document),
            with_loader_criteria(models.Partner, and_(*partner_criteria())),
            with_loader_criteria(models.Document, and_(*document_criteria())),
        )
        .filter(models.Activity.is_published.is_(True), models.Activity.is_deleted.is_(False))
    )

    # Match only publicly eligible partner names, just as in the response.
    if normalized_search:
        term = f"%{normalized_search}%"
        query = query.filter(or_(
            models.Activity.name.ilike(term),
            models.Activity.partner.has(and_(
                *partner_criteria(), models.Partner.name.ilike(term),
            )),
        ))

    # Filter by activity type
    if activity_type:
        query = query.filter(
            models.Activity.activity_type == activity_type
        )

    # Filter by status
    if status:
        query = query.filter(
            models.Activity.status == status
        )

    # Filter by cooperation level (invalid values are rejected with 422)
    if scope_level:
        query = query.filter(
            models.Activity.scope_level == scope_level
        )

    # The activity must end on or after date_from.
    # If there is no end_date, use the activity start date.
    if date_from:
        query = query.filter(
            or_(
                models.Activity.end_date >= date_from,
                and_(
                    models.Activity.end_date.is_(None),
                    models.Activity.date >= date_from,
                ),
            )
        )

    # The activity must start on or before date_to.
    if date_to:
        query = query.filter(
            models.Activity.date <= date_to
        )

    total = query.order_by(None).count()
    activities = (
        query
        .order_by(models.Activity.date.asc(), models.Activity.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    payload = [
        schemas.ActivityResponse.model_validate(_public_activity(activity))
        for activity in activities
    ]
    payload_bytes = _ACTIVITY_LIST_ADAPTER.dump_json(payload, by_alias=True)
    activities_cache.set(cache_key, (payload_bytes, total))
    return Response(
        content=payload_bytes,
        media_type="application/json",
        headers={"X-Total-Count": str(total)},
    )


@router.get("/manage", response_model=List[schemas.ActivityManageResponse])
def list_managed_activities(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    response: Response = None,
    db: Session = Depends(database.get_db),
    user: models.User = Depends(auth.require_role("coordinator", "staff", "admin")),
):
    """Internal list including unpublished: coordinators see their own, staff/admin see all."""
    query = db.query(models.Activity).options(joinedload(models.Activity.partner)).filter(
        models.Activity.is_deleted.is_(False))
    if user.role == "coordinator":
        query = query.filter(models.Activity.owner_user_id == user.id)
    if response is not None:
        response.headers["X-Total-Count"] = str(query.order_by(None).count())
    return query.order_by(models.Activity.date.desc(), models.Activity.id.desc()).offset(offset).limit(limit).all()


@router.get(
    "/{activity_id}",
    response_model=schemas.ActivityResponse,
    responses={404: {"model": schemas.ErrorResponse}},
)
def get_activity(
    activity_id: int, db: Session = Depends(database.get_db),
    user: Optional[models.User] = Depends(auth.optional_user),
):
    """Get an activity by ID: published for everyone, drafts too for staff/admin
    and the owning coordinator. Otherwise 404."""
    query = db.query(models.Activity).options(
        joinedload(models.Activity.partner), joinedload(models.Activity.mou_document),
        selectinload(models.Activity.sources),
        with_loader_criteria(models.Partner, and_(*partner_criteria())),
        with_loader_criteria(models.Document, and_(*document_criteria())),
    ).filter(models.Activity.id == activity_id, models.Activity.is_deleted.is_(False))
    activity = query.first()
    if activity is not None and not activity.is_published and (
            user is None or not _can_manage_activity(activity, user)):
        activity = None
    if activity is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    
    return _public_activity(activity)


def _can_manage_activity(activity: models.Activity, user: models.User) -> bool:
    if user.role in ("staff", "admin"):
        return True
    return user.role == "coordinator" and activity.owner_user_id == user.id


def _check_agreement_link(db: Session, user: models.User, document_id: int | None,
                          partner_id: int | None = None) -> None:
    """An activity may link to an agreement the caller can see: any live one for
    staff/admin; for coordinators their own or a public one. When both the
    activity and the agreement name a partner, they must be the same. Otherwise 422."""
    if document_id is None:
        return
    query = db.query(models.Document).filter(
        models.Document.id == document_id, models.Document.is_deleted.is_(False))
    if user.role == "coordinator":
        query = query.filter(or_(models.Document.owner_user_id == user.id, and_(*document_criteria())))
    document = query.first()
    if document is None:
        raise HTTPException(status_code=422, detail="mou_document_id must reference an agreement you can see")
    if partner_id is not None and document.partner_id is not None and document.partner_id != partner_id:
        raise HTTPException(status_code=422, detail="mou_document_id must belong to the selected partner_id")


@router.post("/", response_model=schemas.ActivityManageResponse, status_code=201)
def create_activity(
    body: schemas.ActivityCreate,
    db: Session = Depends(database.get_db),
    user: models.User = Depends(auth.require_role("coordinator", "staff", "admin")),
):
    data = body.model_dump()
    _check_agreement_link(db, user, data.get("mou_document_id"), data.get("partner_id"))
    if user.role == "coordinator":
        # Coordinators can create records, but publication remains a staff/admin action.
        data["is_published"] = False
    row = models.Activity(**data, owner_user_id=user.id)
    db.add(row)
    db.flush()
    audit.record(db, user, "create", "activities", row.id, after=audit.snapshot(row))
    db.commit()
    clear_activities_cache()
    db.refresh(row)
    return row


@router.patch("/{activity_id}", response_model=schemas.ActivityManageResponse)
def update_activity(
    activity_id: int, body: schemas.ActivityUpdate,
    db: Session = Depends(database.get_db),
    user: models.User = Depends(auth.require_role("coordinator", "staff", "admin")),
):
    row = db.query(models.Activity).filter(models.Activity.id == activity_id, models.Activity.is_deleted.is_(False)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    if not _can_manage_activity(row, user):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    data = body.model_dump(exclude_unset=True)
    if user.role == "coordinator" and "is_published" in data:
        raise HTTPException(status_code=403, detail="Only staff/admin can change publication status")
    partner_changed = "partner_id" in data and data["partner_id"] != row.partner_id
    agreement_changed = "mou_document_id" in data and data["mou_document_id"] != row.mou_document_id
    if partner_changed or agreement_changed:
        _check_agreement_link(
            db, user,
            data.get("mou_document_id", row.mou_document_id),
            data.get("partner_id", row.partner_id),
        )
    before = audit.snapshot(row)
    for key, value in data.items():
        setattr(row, key, value)
    audit.record(db, user, "update", "activities", row.id, before=before, after=audit.snapshot(row))
    db.commit()
    clear_activities_cache()
    db.refresh(row)
    return row


@router.delete("/{activity_id}", status_code=204)
def delete_activity(
    activity_id: int, db: Session = Depends(database.get_db),
    user: models.User = Depends(auth.require_role("staff", "admin")),
):
    row = db.query(models.Activity).filter(models.Activity.id == activity_id, models.Activity.is_deleted.is_(False)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    before = audit.snapshot(row)
    row.is_deleted = True
    row.is_published = False
    audit.record(db, user, "delete", "activities", row.id, before=before, after=audit.snapshot(row))
    db.commit()
    clear_activities_cache()
    return None
