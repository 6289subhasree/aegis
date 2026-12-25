"""Report processing pipeline: translate -> extract -> dedup/cluster -> score.

Both free-text/voice reports (`ingest_report`) and structured 20-byte LoRa/SMS telemetry frames
(`ingest_packet_report`) converge into `_upsert_and_score` to cluster and rank incidents uniformly.
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Incident, Report
from ..schemas import IncidentType, ReportChannel
from . import dedup, extraction, scoring
from .embeddings import get_embedder
from .packet_codec import PacketReport
from .translate import get_translator

IngestOutcome = tuple[Report, Incident, bool]

LOW_CONFIDENCE_LIFE = 0.0  # reports with no recognised signal at all are flagged for call-back
TYPE_PRIORITY: dict[IncidentType, int] = {
    "other": 0,
    "supplies": 1,
    "flood": 2,
    "infrastructure": 3,
    "collapse": 3,
    "medical": 4,
    "rescue": 5,
}


def _upsert_and_score(
    db: Session,
    *,
    report: Report,
    summary_text: str,
    embedding: list[float],
    incident_type: str,
    people: int,
    life: float,
    urgency: float,
    isolation: float,
    lat: float | None,
    lon: float | None,
) -> IngestOutcome:
    """Attach `report` to a matching open incident (or create a new one) and recompute score."""
    open_incidents = list(db.scalars(select(Incident).where(Incident.status != "resolved")))
    match = dedup.find_matching_incident(open_incidents, embedding, lat, lon)
    merged = match is not None

    if match is None:
        incident = Incident(
            incident_type=incident_type,
            summary=summary_text[:240],
            lat=lat,
            lon=lon,
            centroid=embedding,
            report_count=1,
            people_estimate=people,
            f_life=0.0,
            f_urgency=0.0,
            f_isolation=0.0,
            status="open",
        )
        db.add(incident)
    else:
        incident = match
        incident.centroid = dedup.update_centroid(incident.centroid, incident.report_count, embedding)
        incident.report_count += 1
        incident.people_estimate = max(incident.people_estimate, people)
        if incident.lat is None and lat is not None:
            incident.lat, incident.lon = lat, lon
        if TYPE_PRIORITY.get(incident_type, 0) > TYPE_PRIORITY.get(incident.incident_type, 0):
            incident.incident_type = incident_type

    # factors take the strongest evidence seen across all reports in the cluster
    incident.f_life = max(incident.f_life, life)
    incident.f_urgency = max(incident.f_urgency, urgency)
    incident.f_isolation = max(incident.f_isolation, isolation)
    incident.f_people = scoring.people_factor(incident.people_estimate)
    incident.f_verification = scoring.verification_factor(incident.report_count)

    factors = scoring.Factors(
        life=incident.f_life,
        urgency=incident.f_urgency,
        people=incident.f_people,
        verification=incident.f_verification,
        isolation=incident.f_isolation,
    )
    incident.score, incident.tier = scoring.score_incident(factors)
    incident.updated_at = datetime.now(timezone.utc)

    report.incident = incident
    db.add(report)
    db.commit()
    db.refresh(incident)
    db.refresh(report)
    return report, incident, merged


def ingest_report(
    db: Session,
    text: str,
    channel: ReportChannel = "text",
    language: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    english_text: str | None = None,
) -> IngestOutcome:
    """Process a text/voice report and return `(report, incident, merged)`."""
    if english_text is not None:
        english, lang = english_text, language or "en"
    else:
        english, lang = get_translator().to_english(text, language)
    ex = extraction.extract(english)
    embedding = get_embedder().embed(english)

    report = Report(
        channel=channel,
        original_text=text,
        language=lang,
        translated_text=english,
        lat=lat,
        lon=lon,
        needs_verification=(ex.life == 0.0 and ex.urgency == 0.0 and ex.isolation == 0.0),
    )
    return _upsert_and_score(
        db,
        report=report,
        summary_text=english,
        embedding=embedding,
        incident_type=ex.incident_type,
        people=ex.people,
        life=ex.life,
        urgency=ex.urgency,
        isolation=ex.isolation,
        lat=lat,
        lon=lon,
    )


def process_report(
    db: Session,
    text: str,
    channel: ReportChannel = "text",
    language: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    english_text: str | None = None,
) -> tuple[Report, Incident]:
    """`english_text` lets a caller that already has an English version (voice, via Whisper's
    translate task) skip the text translator. `text` is always kept as the original."""
    report, incident, _ = ingest_report(
        db, text, channel, language, lat, lon, english_text=english_text
    )
    return report, incident


def ingest_packet_report(db: Session, packet: PacketReport) -> IngestOutcome:
    """Process a verified 20-byte LoRa/SMS packet and return `(report, incident, merged)`."""
    summary_text = (
        f"[{packet.channel.upper()} Node {packet.node_id}] {packet.incident_type.title()}: "
        f"{packet.people} people affected. "
        f"Signals: L={int(packet.flag_life)}, U={int(packet.flag_urgency)}, A={int(packet.flag_isolation)}"
    )
    embedding = get_embedder().embed(f"{packet.incident_type} {summary_text}")

    report = Report(
        channel=packet.channel,
        original_text=summary_text,
        language=packet.language,
        translated_text=summary_text,
        lat=packet.lat,
        lon=packet.lon,
        needs_verification=not packet.flag_life,
    )
    return _upsert_and_score(
        db,
        report=report,
        summary_text=summary_text,
        embedding=embedding,
        incident_type=packet.incident_type,
        people=packet.people,
        life=1.0 if packet.flag_life else 0.0,
        urgency=0.95 if packet.flag_urgency else 0.2,
        isolation=1.0 if packet.flag_isolation else 0.1,
        lat=packet.lat,
        lon=packet.lon,
    )


def process_packet_report(db: Session, packet: PacketReport) -> tuple[Report, Incident]:
    """Process a verified 20-byte LoRa/SMS packet as a structured report."""
    report, incident, _ = ingest_packet_report(db, packet)
    return report, incident
