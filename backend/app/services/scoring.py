"""Severity scoring.

    S(c) = 100 * (0.40 L + 0.20 U + 0.15 P + 0.15 V + 0.10 A)

L life threat, U urgency, P people affected (log-scaled), V verification, A isolation.
Every factor is normalised to [0, 1]. Weights are initial proposals, to be calibrated with
district disaster-management officers and later with logged responder overrides.
"""

import math
from dataclasses import dataclass

from ..config import Settings, get_settings
from ..schemas import Tier

WEIGHTS: dict[str, float] = {"L": 0.40, "U": 0.20, "P": 0.15, "V": 0.15, "A": 0.10}
LIFE_ESCALATION_THRESHOLD = 0.8
ISOLATION_ESCALATION = 0.8  # isolation factor at or above this compounds with urgency / life risk
URGENCY_ESCALATION = 0.7
LIFE_COMPOUND = 0.5
PEOPLE_CAP = 50  # people count at which the P factor saturates at 1.0
VERIFICATION_CAP = 4  # independent reports at which V saturates at 1.0

TIER_ORDER: tuple[Tier, ...] = ("LOW", "MEDIUM", "HIGH", "CRITICAL")


@dataclass(frozen=True)
class Factors:
    """Normalized [0, 1] severity inputs used by the scoring formula."""

    life: float = 0.0
    urgency: float = 0.0
    people: float = 0.0
    verification: float = 0.0
    isolation: float = 0.0


def people_factor(count: int) -> float:
    """Log-scaled so 1 -> 3 people matters more than 40 -> 50."""
    if count <= 0:
        return 0.0
    return min(1.0, math.log1p(count) / math.log1p(PEOPLE_CAP))


def verification_factor(report_count: int) -> float:
    """First report carries no corroboration; each independent report adds confidence."""
    if report_count <= 1:
        return 0.0
    return min(1.0, (report_count - 1) / (VERIFICATION_CAP - 1))


def compute_score(f: Factors) -> float:
    """Compute the weighted severity score in [0.0, 100.0], rounded to 1 decimal place."""
    raw = (
        WEIGHTS["L"] * f.life
        + WEIGHTS["U"] * f.urgency
        + WEIGHTS["P"] * f.people
        + WEIGHTS["V"] * f.verification
        + WEIGHTS["A"] * f.isolation
    )
    return round(100.0 * max(0.0, min(1.0, raw)), 1)


def band_tier(score: float, settings: Settings | None = None) -> Tier:
    """Tier from the score alone, before any escalation rule."""
    s = settings or get_settings()
    if score >= s.tier_critical:
        return "CRITICAL"
    if score >= s.tier_high:
        return "HIGH"
    if score >= s.tier_medium:
        return "MEDIUM"
    return "LOW"


def tier_for(
    score: float,
    life: float,
    settings: Settings | None = None,
    urgency: float = 0.0,
    isolation: float = 0.0,
) -> Tier:
    """Score band plus two explicit, explainable escalation rules.

    Rule 1: threat to life above 0.8 is always CRITICAL.
    Rule 2: an isolated community (cut off, access lost) that is also urgent or has a credible
            life risk is at least HIGH. Isolation alone is worth only 10 points in the formula, so
            without this rule "bridge collapsed, village cut off" could never reach HIGH.
    """
    if life > LIFE_ESCALATION_THRESHOLD:
        return "CRITICAL"
    tier = band_tier(score, settings)
    if (
        isolation >= ISOLATION_ESCALATION
        and (urgency >= URGENCY_ESCALATION or life >= LIFE_COMPOUND)
        and TIER_ORDER.index(tier) < TIER_ORDER.index("HIGH")
    ):
        tier = "HIGH"
    return tier


def escalation_reason(f: Factors, score: float, tier: Tier, settings: Settings | None = None) -> str | None:
    """Plain-language reason when a rule, not the score band, set the tier."""
    if tier == band_tier(score, settings):
        return None
    if f.life > LIFE_ESCALATION_THRESHOLD:
        return "Escalated to CRITICAL by rule: threat to life above 0.8."
    return "Escalated to HIGH by rule: isolated community with an urgent or life-threatening situation."


def score_incident(f: Factors, settings: Settings | None = None) -> tuple[float, Tier]:
    """Compute both numeric severity score and rule-adjusted tier for an incident."""
    score = compute_score(f)
    return score, tier_for(score, f.life, settings, urgency=f.urgency, isolation=f.isolation)
