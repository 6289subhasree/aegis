"""Pydantic request/response contracts and shared domain literals for the Aegis API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Tier = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
IncidentStatus = Literal["open", "dispatched", "resolved"]
ReportChannel = Literal["text", "sms", "voice", "lora", "app"]
IncidentType = Literal["other", "supplies", "flood", "infrastructure", "collapse", "medical", "rescue"]


class ReportIn(BaseModel):
    """Inbound text, SMS, or LoRa free-text citizen report."""

    text: str = Field(min_length=1, max_length=2000)
    channel: Literal["text", "sms", "voice", "lora"] = "text"
    language: str | None = Field(default=None, max_length=8)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("text")
    @classmethod
    def _strip_and_require_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Report text must not be blank")
        return cleaned

    @model_validator(mode="after")
    def _validate_coord_pair(self) -> "ReportIn":
        if (self.lat is None) != (self.lon is None):
            raise ValueError("Both lat and lon must be provided together")
        return self


class PacketIn(BaseModel):
    """Inbound 28-character Base64-encoded 20-byte LoRa/SMS binary frame."""

    packet_base64: str = Field(min_length=28, max_length=28, description="28-char Base64 SMS or LoRa frame")


class ReportOut(BaseModel):
    """Serialized citizen report attached to an incident cluster."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int | None
    channel: ReportChannel
    original_text: str
    language: str
    translated_text: str
    lat: float | None
    lon: float | None
    needs_verification: bool
    received_at: datetime


class FactorBreakdown(BaseModel):
    """Normalized [0, 1] severity sub-scores backing an incident's rank."""

    life: float
    urgency: float
    people: float
    verification: float
    isolation: float


class IncidentOut(BaseModel):
    """Ranked incident cluster summary exposed on the responder queue."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_type: IncidentType
    summary: str
    lat: float | None
    lon: float | None
    report_count: int
    people_estimate: int
    score: float
    tier: Tier
    escalation: str | None = None
    effective_tier: Tier
    override_tier: Tier | None
    override_note: str | None
    status: IncidentStatus
    factors: FactorBreakdown
    created_at: datetime
    updated_at: datetime


class IncidentDetail(IncidentOut):
    """Full incident cluster including all linked citizen reports."""

    reports: list[ReportOut]


class OverrideIn(BaseModel):
    """Responder tier override payload."""

    tier: Tier
    note: str = Field(default="", max_length=500)


class StatusIn(BaseModel):
    """Workflow status transition payload."""

    status: IncidentStatus


class IngestResult(BaseModel):
    """Outcome of ingesting a report or binary packet into an incident cluster."""

    report: ReportOut
    incident: IncidentOut
    merged: bool


class VoiceIngestResult(IngestResult):
    """Outcome of ingesting a voice recording, including STT transcripts."""

    transcript: str  # in the spoken language
    english: str
    language: str


class OverrideLogOut(BaseModel):
    """Audit log entry recording a responder override for weight calibration."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    from_tier: Tier
    to_tier: Tier
    note: str
    created_at: datetime
