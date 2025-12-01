import uuid
from datetime import datetime, timezone
from typing import List, Dict

from sqlalchemy.orm import Session

from models import (
    ExternalAccount as ExternalAccountORM,
    DailyBrief as DailyBriefORM,
    User as UserORM,
)


class MissingIntegrationsError(Exception):
    def __init__(self, missing: List[str]):
        super().__init__("missing_integrations")
        self.missing = missing


def _check_integrations(db: Session, user_id: str) -> None:
    missing = []
    gmail = (
        db.query(ExternalAccountORM)
        .filter(
            ExternalAccountORM.user_id == user_id,
            ExternalAccountORM.provider == "google_gmail",
            ExternalAccountORM.access_token.isnot(None),
        )
        .first()
    )
    cal = (
        db.query(ExternalAccountORM)
        .filter(
            ExternalAccountORM.user_id == user_id,
            ExternalAccountORM.provider == "google_calendar",
            ExternalAccountORM.access_token.isnot(None),
        )
        .first()
    )
    if not gmail:
        missing.append("gmail")
    if not cal:
        missing.append("calendar")
    if missing:
        raise MissingIntegrationsError(missing)


def _stub_section(title: str) -> List[Dict]:
    return [{"title": title, "summary": "Coming soon"}]


def generate_daily_brief(user: UserORM, db: Session) -> dict:
    """
    Stubbed daily brief generation. Checks integrations, then returns structured JSON.
    """
    _check_integrations(db, user.id)

    now = datetime.now(timezone.utc)
    today = now.date().isoformat()

    # Placeholder summaries; replace with real Gmail/Calendar/mentions/org data later.
    personal = {
        "top_priority_items": _stub_section("Top priority"),
        "unread_email_summary": _stub_section("Unread email summary"),
        "calendar_summary": _stub_section("Calendar summary"),
        "mentions_summary": _stub_section("Mentions"),
        "suggested_actions": _stub_section("Suggested actions"),
    }
    org = {
        "top_org_risks": _stub_section("Org risks"),
        "department_statuses": _stub_section("Department status"),
        "bottlenecks": _stub_section("Bottlenecks"),
        "org_activity_summary": _stub_section("Org activity"),
    }
    outbound = {
        "at_risk_clients": _stub_section("At-risk clients"),
        "client_opportunities": _stub_section("Client opportunities"),
        "external_triggers": _stub_section("External triggers"),
        "outbound_recommendations": _stub_section("Recommendations"),
    }

    return {
        "date": today,
        "generated_at": now.isoformat(),
        "personal": personal,
        "org": org,
        "outbound": outbound,
    }
