"""ORM-to-schema serialization helpers and tier ranking constants."""

from datetime import datetime
from typing import TypedDict, cast

from ..models import Incident
from ..schemas import FactorBreakdown, IncidentDetail, IncidentOut, IncidentStatus, IncidentType, ReportOut, Tier
from ..services.scoring import TIER_ORDER, Factors, escalation_reason

TIER_RANK: dict[Tier, int] = {tier: idx for idx, tier in enumerate(TIER_ORDER)}


class _IncidentBaseFields(TypedDict):
    id: int
    incident_type: IncidentType
    summary: str
    lat: float | None
    lon: float | None
    report_count: int
    people_estimate: int
    score: float
    tier: Tier
    escalation: str | None
    effective_tier: Tier
    override_tier: Tier | None
    override_note: str | None
    status: IncidentStatus
    factors: FactorBreakdown
    created_at: datetime
    updated_at: datetime


def effective_tier(inc: Incident) -> Tier:
    """Return the responder-overridden tier if set, otherwise the AI-computed tier."""
    return cast(Tier, inc.override_tier or inc.tier)


def _base(inc: Incident) -> _IncidentBaseFields:
    """Build the shared IncidentOut field dictionary from an ORM Incident."""
    ai_tier = cast(Tier, inc.tier)
    factors = Factors(inc.f_life, inc.f_urgency, inc.f_people, inc.f_verification, inc.f_isolation)
    return _IncidentBaseFields(
        id=inc.id,
        incident_type=cast(IncidentType, inc.incident_type),
        summary=inc.summary,
        lat=inc.lat,
        lon=inc.lon,
        report_count=inc.report_count,
        people_estimate=inc.people_estimate,
        score=inc.score,
        tier=ai_tier,
        escalation=escalation_reason(factors, inc.score, ai_tier),
        effective_tier=effective_tier(inc),
        override_tier=cast(Tier | None, inc.override_tier),
        override_note=inc.override_note,
        status=cast(IncidentStatus, inc.status),
        factors=FactorBreakdown(
            life=inc.f_life,
            urgency=inc.f_urgency,
            people=inc.f_people,
            verification=inc.f_verification,
            isolation=inc.f_isolation,
        ),
        created_at=inc.created_at,
        updated_at=inc.updated_at,
    )


def incident_out(inc: Incident) -> IncidentOut:
    """Serialize an ORM Incident for ranked queue responses."""
    return IncidentOut(**_base(inc))


def incident_detail(inc: Incident) -> IncidentDetail:
    """Serialize an ORM Incident with all linked citizen reports."""
    return IncidentDetail(**_base(inc), reports=[ReportOut.model_validate(r) for r in inc.reports])
