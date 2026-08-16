"""Regression tests for backend validation, dedup safety, filtering, and audit APIs."""

import base64

import pytest

from app.services.dedup import haversine_km
from app.services.packet_codec import PacketReport, encode_packet, packet_from_base64_sms


def test_blank_text_and_partial_coords_rejected(client):
    assert client.post("/reports", json={"text": "   "}).status_code == 422
    assert client.post("/reports", json={"text": "Flood", "lat": 22.5}).status_code == 422
    assert client.post("/reports", json={"text": "Flood", "lon": 88.3}).status_code == 422
    assert client.post("/reports", json={"text": "Flood", "language": "toolonglang"}).status_code == 422


def test_voice_partial_coords_rejected(client):
    r = client.post(
        "/reports/voice",
        files={"audio": ("clip.wav", b"RIFF", "audio/wav")},
        data={"lat": "22.5"},
    )
    assert r.status_code == 422


def test_strict_packet_version_and_base64_validation():
    with pytest.raises(ValueError, match="Packet version"):
        encode_packet(PacketReport(version=2))
    bad_b64 = "!" * 28
    with pytest.raises(ValueError):
        packet_from_base64_sms(bad_b64)
    # Valid base64 of valid packet still decodes
    valid = base64.b64encode(encode_packet(PacketReport(version=1, node_id=9))).decode("ascii")
    assert packet_from_base64_sms(valid).node_id == 9


def test_haversine_antipodal_coordinates_safe():
    dist = haversine_km(0.0, 0.0, 0.0, 180.0)
    assert 20000 < dist < 20050


def test_queue_filters_and_override_audit_log(client):
    a = client.post("/reports", json={"text": "Water in farmland, minor", "lat": 22.5, "lon": 88.1}).json()["incident"]
    b = client.post("/reports", json={"text": "Five people trapped on rooftop", "lat": 22.6, "lon": 88.2}).json()["incident"]
    client.post(f"/incidents/{a['id']}/override", json={"tier": "HIGH", "note": "near school"})
    client.post(f"/incidents/{b['id']}/status", json={"status": "dispatched"})

    assert [i["id"] for i in client.get("/incidents?tier=HIGH").json()] == [a["id"]]
    assert [i["id"] for i in client.get("/incidents?status=dispatched").json()] == [b["id"]]

    logs = client.get(f"/incidents/overrides?incident_id={a['id']}").json()
    assert len(logs) == 1
    assert logs[0]["to_tier"] == "HIGH"
    assert logs[0]["note"] == "near school"


def test_health_ready_endpoint(client):
    assert client.get("/health/ready").json() == {"status": "ready"}


def test_merged_incident_type_escalates_to_medical(client):
    first = client.post("/reports", json={"text": "Flood water rising fast near market", "lat": 22.57, "lon": 88.36}).json()
    second = client.post(
        "/reports",
        json={"text": "Flood water rising fast near market, two people injured need ambulance", "lat": 22.571, "lon": 88.361},
    ).json()
    assert first["incident"]["id"] == second["incident"]["id"]
    assert second["incident"]["incident_type"] == "medical"
