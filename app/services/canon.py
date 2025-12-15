import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from models import (
    User as UserORM,
    UserCanonicalPlan,
    CompletedBriefItem,
    Notification as NotificationORM,
)

logger = logging.getLogger(__name__)


def merge_and_dedupe(existing: list, new: list) -> list:
    by_id = {}
    for item in existing + new:
        item_id = item.get("id")
        if not item_id:
            continue
        prev = by_id.get(item_id)
        if not prev:
            by_id[item_id] = item
        else:
            prev_date = prev.get("date") or prev.get("start") or ""
            new_date = item.get("date") or item.get("start") or ""
            if new_date > prev_date:
                by_id[item_id] = item
    merged = list(by_id.values())
    merged.sort(key=lambda x: (x.get("date") or x.get("start") or ""), reverse=True)
    return merged


def generate_item_signature(item: dict) -> str:
    text_val = f"{item.get('title', '')}:{item.get('source_id', '')}"
    return hashlib.md5(text_val.encode()).hexdigest()


def generate_timeline_signature(timeframe: str, priority: str, title: str) -> str:
    canonical_string = f"{timeframe}|{priority}|{(title or '').strip().lower()}"
    return hashlib.md5(canonical_string.encode()).hexdigest()


def filter_completed_items(items: list, user_id: str, db: Session) -> list:
    if not items:
        return []
    completed = db.query(CompletedBriefItem).filter(
        CompletedBriefItem.user_id == user_id
    ).all()
    completed_signatures = {c.item_signature for c in completed}
    filtered = []
    for item in items:
        sig = generate_item_signature(item)
        if sig not in completed_signatures:
            filtered.append(item)
    return filtered


def filter_timeline_by_signatures(timeline_data, completed_signatures):
    if not completed_signatures:
        return timeline_data
    if isinstance(timeline_data, dict):
        filtered = {}
        for timeframe, priorities in timeline_data.items():
            if not isinstance(priorities, dict):
                filtered[timeframe] = priorities
                continue
            filtered[timeframe] = {}
            for priority, items in priorities.items():
                if isinstance(items, list):
                    filtered[timeframe][priority] = [
                        item for item in items
                        if item.get("signature") not in completed_signatures
                    ]
                else:
                    filtered[timeframe][priority] = items
        return filtered
    if isinstance(timeline_data, list):
        return [
            item for item in timeline_data
            if item.get("signature") not in completed_signatures
        ]
    return timeline_data


def count_timeline_items(timeline: dict) -> int:
    if not isinstance(timeline, dict):
        return 0
    total = 0
    for sections in timeline.values():
        if not isinstance(sections, dict):
            continue
        for items in sections.values():
            if isinstance(items, list):
                total += len(items)
    return total


def _filter_canon_with_completed(canon: UserCanonicalPlan, completed_signatures: set) -> dict:
    timeline = filter_timeline_by_signatures(canon.approved_timeline or {}, completed_signatures)
    priorities = filter_timeline_by_signatures(canon.active_priorities or [], completed_signatures)
    recs = [
        rec for rec in (canon.pending_recommendations or [])
        if rec.get("signature") not in completed_signatures
    ]
    return {
        "timeline": timeline,
        "priorities": priorities,
        "recommendations": recs,
        "last_ai_sync": canon.last_ai_sync.isoformat() if canon.last_ai_sync else None,
        "last_user_modification": canon.last_user_modification.isoformat() if canon.last_user_modification else None,
    }


def prune_plan_item(plan: UserCanonicalPlan, signature: str):
    if not plan:
        return False
    sig_set = {signature}
    removed = False
    priorities_removed = False
    timeline = plan.approved_timeline or {}
    for tf, sections in timeline.items():
        if not isinstance(sections, dict):
            continue
        for pri, items in sections.items():
            if not isinstance(items, list):
                continue
            new_items = [it for it in items if (it.get("signature") or generate_item_signature(it)) not in sig_set]
            if len(new_items) != len(items):
                timeline[tf][pri] = new_items
                removed = True
    if removed:
        plan.approved_timeline = timeline
        flag_modified(plan, "approved_timeline")

    priorities = plan.active_priorities or []
    new_priorities = []
    for it in priorities:
        sig = it.get("signature") or generate_item_signature(it)
        if sig in sig_set:
            priorities_removed = True
            continue
        new_priorities.append(it)
    if priorities_removed:
        plan.active_priorities = new_priorities
        flag_modified(plan, "active_priorities")

    recs = plan.pending_recommendations or []
    new_recs = [rec for rec in recs if rec.get("signature") not in sig_set]
    if len(new_recs) != len(recs):
        plan.pending_recommendations = new_recs
        flag_modified(plan, "pending_recommendations")

    return removed or priorities_removed or (len(new_recs) != len(recs))


def hard_remove_signature_from_canon(plan: UserCanonicalPlan, signatures):
    sig_set = set(signatures)
    timeline = plan.approved_timeline or {}
    for tf, sections in timeline.items():
        if not isinstance(sections, dict):
            continue
        for pri, items in sections.items():
            if isinstance(items, list):
                timeline[tf][pri] = [it for it in items if (it.get("signature") or "") not in sig_set]
    plan.approved_timeline = timeline
    flag_modified(plan, "approved_timeline")

    priorities = plan.active_priorities or []
    plan.active_priorities = [
        it for it in priorities if (it.get("signature") or "") not in sig_set
    ]
    flag_modified(plan, "active_priorities")

    recs = plan.pending_recommendations or []
    plan.pending_recommendations = [
        rec for rec in recs if (rec.get("signature") or "") not in sig_set
    ]
    flag_modified(plan, "pending_recommendations")
    return True


def get_or_create_canonical_plan(user_id: str, db: Session):
    default_timeline = {
        "1d": {"critical": [], "high": [], "normal": []},
        "7d": {"milestones": [], "goals": []},
        "28d": {"objectives": [], "projects": []},
    }

    plan = (
        db.query(UserCanonicalPlan)
        .filter(UserCanonicalPlan.user_id == user_id)
        .first()
    )

    if not plan:
        approved_timeline = default_timeline
        active_priorities = []
        now_ts = datetime.now(timezone.utc)

        try:
            user = db.query(UserORM).filter(UserORM.id == user_id).first()
            from app.services.gmail import fetch_unread_emails
            from app.services.calendar import fetch_upcoming_events

            if user:
                emails = fetch_unread_emails(user, db)
                events = fetch_upcoming_events(user, db)
                from main import _generate_personal_brief_with_ai
                ai_result = _generate_personal_brief_with_ai(user, emails, events, db)
                approved_timeline = ai_result.get("timeline", default_timeline)
                active_priorities = ai_result.get("priorities", [])
        except Exception as e:
            logger.warning(f"[Canon] Failed to auto-populate canonical plan: {e}")
            approved_timeline = default_timeline
            active_priorities = []

        plan = UserCanonicalPlan(
            id=str(uuid.uuid4()),
            user_id=user_id,
            approved_timeline=approved_timeline,
            active_priorities=active_priorities,
            pending_recommendations=[],
            dismissed_items=[],
            last_ai_sync=now_ts,
            last_user_modification=now_ts,
        )
        db.add(plan)
        db.commit()
        db.refresh(plan)
        logger.info(f"[Canon] Created canonical plan for user {user_id}")

    return plan


def should_regenerate_recommendations(canonical_plan: UserCanonicalPlan) -> bool:
    if not canonical_plan.last_ai_sync:
        return True
    age = datetime.now(timezone.utc) - canonical_plan.last_ai_sync
    return age.total_seconds() > 3600


def generate_recommendations(user, emails, events, canonical_plan, db, completed_signatures=None, is_manual_refresh=False):
    approved_timeline = canonical_plan.approved_timeline or {
        "1d": {"critical": [], "high": [], "normal": []},
        "7d": {"milestones": [], "goals": []},
        "28d": {"objectives": [], "projects": []}
    }
    approved_priorities = canonical_plan.active_priorities or []
    dismissed_signatures = {
        generate_item_signature(item)
        for item in (canonical_plan.dismissed_items or [])
    }
    if completed_signatures is None:
        completed_signatures = {
            c.item_signature for c in db.query(CompletedBriefItem).filter(CompletedBriefItem.user_id == user.id).all()
        }
    else:
        completed_signatures = set(completed_signatures)
    existing_rec_signatures = {
        rec.get('signature')
        for rec in (canonical_plan.pending_recommendations or [])
        if rec.get('signature')
    }

    from main import _generate_personal_brief_with_ai
    ai_result = _generate_personal_brief_with_ai(user, emails, events, db)

    recommendations = []
    for timeframe in ['1d', '7d', '28d']:
        ai_timeframe = ai_result.get('timeline', {}).get(timeframe, {})
        approved_timeframe = approved_timeline.get(timeframe, {})

        for section_key, section_items in ai_timeframe.items():
            if not isinstance(section_items, list):
                continue
            approved_section = approved_timeframe.get(section_key, [])

            for item in section_items:
                sig = item.get("signature") or generate_item_signature(item)
                is_approved = any(
                    (approved.get("signature") or generate_item_signature(approved)) == sig
                    for approved in approved_section
                )
                is_dismissed = sig in dismissed_signatures
                if sig in completed_signatures:
                    continue
                already_recommended = sig in existing_rec_signatures

                if not is_approved and not is_dismissed and not already_recommended:
                    recommendations.append({
                        "item": item,
                        "reason": f"New {section_key} item detected",
                        "timeframe": timeframe,
                        "section": section_key,
                        "type": "timeline_addition",
                        "signature": sig
                    })

    logger.info(f"[Recs] Generated {len(recommendations)} new rec candidates (after skips).")

    canonical_plan.approved_timeline = approved_timeline
    flag_modified(canonical_plan, "approved_timeline")
    canonical_plan.pending_recommendations = []
    flag_modified(canonical_plan, "pending_recommendations")

    added_to_timeline = 0
    for rec in recommendations:
        timeframe = rec.get("timeframe") or "1d"
        section = rec.get("section") or "high"
        item = rec.get("item") or {}
        sig = rec.get("signature") or generate_item_signature(item)
        rec["signature"] = sig
        if sig and not item.get("signature"):
            item["signature"] = sig

        approved_timeline.setdefault(timeframe, {})
        approved_timeline[timeframe].setdefault(section, [])
        existing_sigs = {
            (it.get("signature") or generate_item_signature(it))
            for it in approved_timeline[timeframe][section]
            if isinstance(it, dict)
        }
        if sig in existing_sigs:
            continue

        approved_timeline[timeframe][section].append(item)
        added_to_timeline += 1
    logger.info(f"[Auto-Timeline] Added {added_to_timeline} tasks directly to timeline")
    return {"recommendations": recommendations, "added": added_to_timeline}


def _normalize_dt(value: Optional[datetime]) -> Optional[datetime]:
    if value and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _get_refresh_interval_minutes(user: UserORM, default_interval: int, allowed: set[int]) -> int:
    prefs = user.preferences or {}
    interval = prefs.get("canon_refresh_interval_minutes", default_interval)
    try:
        interval_int = int(interval)
    except Exception:
        return default_interval
    if interval_int not in allowed:
        return default_interval
    return interval_int
