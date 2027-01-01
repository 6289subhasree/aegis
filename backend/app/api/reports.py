"""Report, LoRa/SMS packet, and voice ingestion endpoints."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import IngestResult, PacketIn, ReportIn, ReportOut, VoiceIngestResult
from ..services.packet_codec import packet_from_base64_sms
from ..services.pipeline import ingest_packet_report, ingest_report
from ..services.stt import get_stt
from .serializers import incident_out

router = APIRouter(prefix="/reports", tags=["reports"])

MAX_AUDIO_BYTES = 10 * 1024 * 1024


@router.post("", response_model=IngestResult, status_code=201)
def submit_report(payload: ReportIn, db: Session = Depends(get_db)) -> IngestResult:
    """Submit a text/SMS/LoRa report. It is translated, clustered, scored and ranked."""
    report, incident, merged = ingest_report(
        db, payload.text, payload.channel, payload.language, payload.lat, payload.lon
    )
    return IngestResult(
        report=ReportOut.model_validate(report),
        incident=incident_out(incident),
        merged=merged,
    )


@router.post("/packet", response_model=IngestResult, status_code=201)
def submit_packet(payload: PacketIn, db: Session = Depends(get_db)) -> IngestResult:
    """Ingest a 28-character Base64 encoded 20-byte LoRa/SMS packet.

    Gateway verifies CRC-16, parses flags and geolocation, and feeds pipeline.
    """
    try:
        packet = packet_from_base64_sms(payload.packet_base64)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    report, incident, merged = ingest_packet_report(db, packet)
    return IngestResult(
        report=ReportOut.model_validate(report),
        incident=incident_out(incident),
        merged=merged,
    )


@router.post("/voice", response_model=VoiceIngestResult, status_code=201)
async def submit_voice_report(
    audio: UploadFile = File(...),
    lat: float | None = Form(default=None, ge=-90, le=90),
    lon: float | None = Form(default=None, ge=-180, le=180),
    language: str | None = Form(default=None, max_length=8),
    db: Session = Depends(get_db),
) -> VoiceIngestResult:
    """Submit a voice report. Speech is transcribed locally by Whisper (STT_BACKEND=whisper),
    translated to English if needed, then processed like any other report.

    `language` is an optional hint (e.g. "hi"); leave it empty to auto-detect.
    """
    if (lat is None) != (lon is None):
        raise HTTPException(status_code=422, detail="Both lat and lon must be provided together")

    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="Empty audio upload")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Audio too large (max 10 MB)")

    try:
        transcript = get_stt().transcribe(data, language or None)
    except RuntimeError as e:
        raise HTTPException(status_code=501, detail=str(e)) from e
    if not transcript.english.strip():
        raise HTTPException(status_code=422, detail="No speech detected in the recording")

    report, incident, merged = ingest_report(
        db,
        transcript.text,
        "voice",
        transcript.language,
        lat,
        lon,
        english_text=transcript.english,
    )
    return VoiceIngestResult(
        report=ReportOut.model_validate(report),
        incident=incident_out(incident),
        merged=merged,
        transcript=transcript.text,
        english=transcript.english,
        language=transcript.language,
    )
