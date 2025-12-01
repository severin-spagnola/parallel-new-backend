import uuid
from typing import List, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy import func

from database import SessionLocal
from models import Room as RoomORM, Message as MessageORM, RoomMember as RoomMemberORM

router = APIRouter(prefix="/org", tags=["org-graph"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_user(request: Request, db: Session):
    from main import require_user as _require_user
    return _require_user(request, db)


def _compute_status(fires: int, overdue: int) -> str:
    if fires > 2 or overdue > 5:
        return "critical"
    if fires > 0 or overdue > 2:
        return "strained"
    return "healthy"


@router.get("/graph")
def org_graph(
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    perms = getattr(user, "permissions", {}) or {}
    if not perms.get("backend"):
        raise HTTPException(status_code=403, detail="Managers only")

    if not getattr(user, "org_id", None):
        return {"nodes": [], "edges": []}

    rooms: List[RoomORM] = (
        db.query(RoomORM)
        .filter(RoomORM.org_id == user.org_id)
        .all()
    )

    # message fires
    keyword_filter = func.lower(MessageORM.content).op("similar to")(".*(urgent|blocker|problem).*")
    fires_by_room = dict(
        db.query(MessageORM.room_id, func.count(MessageORM.id))
        .join(RoomORM, RoomORM.id == MessageORM.room_id)
        .filter(RoomORM.org_id == user.org_id)
        .filter(keyword_filter)
        .group_by(MessageORM.room_id)
        .all()
    )

    # members per room
    members_by_room: Dict[str, List[str]] = {}
    memberships = (
        db.query(RoomMemberORM.room_id, RoomMemberORM.user_id)
        .join(RoomORM, RoomORM.id == RoomMemberORM.room_id)
        .filter(RoomORM.org_id == user.org_id)
        .all()
    )
    for room_id, user_id in memberships:
        members_by_room.setdefault(room_id, []).append(user_id)

    nodes = []
    for r in rooms:
        fires = int(fires_by_room.get(r.id, 0))
        sentiment = 0.5  # placeholder
        overdue = 0
        status = _compute_status(fires, overdue)
        nodes.append(
            {
                "id": r.id,
                "name": r.name,
                "fires": fires,
                "sentiment": sentiment,
                "overdue": overdue,
                "status": status,
            }
        )

    edges = []
    room_list = list(rooms)
    for i in range(len(room_list)):
        for j in range(i + 1, len(room_list)):
            a = room_list[i]
            b = room_list[j]
            members_a = set(members_by_room.get(a.id, []))
            members_b = set(members_by_room.get(b.id, []))
            if not members_a and not members_b:
                continue
            overlap = members_a & members_b
            denom = max(len(members_a), len(members_b))
            weight = (len(overlap) / denom) if denom else 0
            if weight > 0:
                edges.append(
                    {"source": a.id, "target": b.id, "weight": weight}
                )

    return {"nodes": nodes, "edges": edges}
