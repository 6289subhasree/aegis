# Architecture

## Pipeline

```mermaid
flowchart LR
    A[Voice / IVR] & B[SMS] & C[App / Text] & D[LoRa relay] --> G[Ingest gateway<br/>FastAPI]
    G --> S[Speech-to-text<br/>voice only]
    S --> T[Language ID + translate]
    G --> T
    T --> X[Extraction<br/>type, people, L/U/A signals]
    X --> Q{Same incident<br/>as a cluster?}
    Q -- yes --> M[Merge, raise V]
    Q -- no --> N[New incident]
    M --> R[Severity scoring<br/>S = 100·Σ wᵢfᵢ]
    N --> R
    R --> TR[Tier: CRITICAL / HIGH / MEDIUM / LOW]
    TR --> D2[Authority dashboard]
    D2 --> H{Responder agrees?}
    H -- yes --> RD[Rescue dispatch]
    H -- no --> O[Override + log]
    O -. recalibrate weights .-> R
```

## Code map

| Stage / Concern | Module |
|---|---|
| App entry & health probes | `backend/app/main.py` |
| Configuration & env settings | `backend/app/config.py` |
| Database engine & session setup | `backend/app/db.py` |
| ORM models (`Incident`, `Report`, `OverrideLog`) | `backend/app/models.py` |
| API schemas & domain literals | `backend/app/schemas.py` |
| Ingest endpoints (`/reports`, `/reports/voice`, `/reports/packet`) | `backend/app/api/reports.py` |
| Queue, override & status endpoints (`/incidents`) | `backend/app/api/incidents.py` |
| Demo endpoints (`/demo`) | `backend/app/api/demo.py` |
| Response serializers & tier ranking | `backend/app/api/serializers.py` |
| Speech-to-text (`SpeechToText` protocol) | `backend/app/services/stt.py` |
| Translation (`Translator` protocol) | `backend/app/services/translate.py` |
| Signal & headcount extraction | `backend/app/services/extraction.py` |
| Embeddings (`Embedder` protocol) | `backend/app/services/embeddings.py` |
| Duplicate detection & centroid merge | `backend/app/services/dedup.py` |
| Severity scoring & escalation rules | `backend/app/services/scoring.py` |
| Pipeline orchestration (`ingest_report`, `ingest_packet_report`) | `backend/app/services/pipeline.py` |
| LoRa 20-byte packet codec | `backend/app/services/packet_codec.py` |
| Simulation & demo scenarios | `backend/app/demo.py`, `simulations/` |
| Responder dashboard | `frontend/src/App.jsx`, `frontend/src/MapView.jsx` |

## Subsystem Interfaces & Data Flow

### Dual-path ingestion into `_upsert_and_score`

1. **Free-text & voice path (`pipeline.ingest_report`)**:
   - Voice uploads (`/reports/voice`) are transcribed via `get_stt().transcribe(...)` (`Transcript(text, english, language)`), skipping text translation when `english_text` is already available.
   - Text/SMS/LoRa text reports (`/reports`) pass through `get_translator().to_english(...)`, then `extraction.extract(...)` produces `Extracted(incident_type, people, life, urgency, isolation)` and `get_embedder().embed(...)` generates a 256-dim unit vector.
2. **Binary telemetry path (`pipeline.ingest_packet_report`)**:
   - Base64-encoded 20-byte frames (`/reports/packet`) are CRC-16-CCITT verified and unpacked by `packet_codec.packet_from_base64_sms(...)` into a `PacketReport`.
   - The `L`/`U`/`A` header flags map directly to structured factors (`L`: `1.0`/`0.0`, `U`: `0.95`/`0.2`, `A`: `1.0`/`0.1`) alongside a synthesized summary string for cluster embedding.
3. **Cluster upsert & scoring (`pipeline._upsert_and_score`)**:
   - Queries open/dispatched incidents (`status != "resolved"`) and checks `dedup.find_matching_incident(...)`.
   - On merge: updates the cluster embedding via running mean (`dedup.update_centroid`), increments `report_count`, takes `max(people_estimate, people)`, backfills missing coordinates, escalates `incident_type` monotonically according to `TYPE_PRIORITY`, and takes the maximum across reports for `f_life`, `f_urgency`, and `f_isolation`.
   - Recomputes `f_people` (`PEOPLE_CAP = 50`), `f_verification` (`VERIFICATION_CAP = 4`), `score`, and `tier`, preserving any existing `override_tier` so human decisions are never overwritten.

### Runtime-checkable adapter protocols

| Interface | Default (offline) | Optional ML / Voice backend | Factory |
|---|---|---|---|
| `SpeechToText` | `NoSTT` (raises 501 on voice upload) | `WhisperSTT` (`STT_BACKEND=whisper`) | `get_stt()` |
| `Translator` | `PassthroughTranslator` | `IndicTrans2Translator` (`TRANSLATOR=indictrans2`, roadmap) | `get_translator()` |
| `Embedder` | `HashingEmbedder` (256-dim word + char trigram) | `SBertEmbedder` (`EMBEDDER=sbert`) | `get_embedder()` |

## Severity Scoring & Escalation Rules

`scoring.compute_score` evaluates `S(c) = round(100 * clamp(0.40*L + 0.20*U + 0.15*P + 0.15*V + 0.10*A, 0, 1), 1)`:

| Factor | Source | Saturation / Normalization |
|---|---|---|
| `L` (Life threat, `0.40`) | `max(f_life)` across cluster | `[0.0, 1.0]` from `LIFE_PATTERNS` or packet `flag_life` |
| `U` (Urgency, `0.20`) | `max(f_urgency)` across cluster | `[0.0, 1.0]` from `URGENCY_PATTERNS` or packet `flag_urgency` |
| `P` (People affected, `0.15`) | `people_factor(people_estimate)` | `min(1.0, log1p(n) / log1p(50))` |
| `V` (Verification, `0.15`) | `verification_factor(report_count)` | `min(1.0, (count - 1) / 3)` (`0.0` on first report, `1.0` at 4+) |
| `A` (Isolation, `0.10`) | `max(f_isolation)` across cluster | `[0.0, 1.0]` from `ISOLATION_PATTERNS` or packet `flag_isolation` |

`scoring.tier_for` maps scores to `LOW` (`< 30`), `MEDIUM` (`>= 30`), `HIGH` (`>= 60`), or `CRITICAL` (`>= 80`), then applies two non-lowering rules explained via `escalation_reason`:
- **Rule 1**: `life > 0.8` always escalates to `CRITICAL`.
- **Rule 2**: `isolation >= 0.8` combined with `urgency >= 0.7` or `life >= 0.5` escalates to at least `HIGH`.

## Design decisions

**Adapters with offline fallbacks.** STT, translation and embeddings sit behind small protocols.
The defaults need no model download, so the project runs and tests on any laptop; real models
are switched on with environment variables and `requirements-ml.txt`.

**Transparent scoring.** The score is a weighted sum of five named factors, and the API returns
the factor breakdown with every incident. A responder can see why something ranked where it did.

**Human in the loop.** Overrides change the *effective* tier but never overwrite the AI tier, and
each one is written to `override_logs` for later weight calibration.

**Factors take the strongest evidence in a cluster.** If any report in a cluster describes people
trapped, the cluster has a high life-threat factor, even if other reports are vaguer.

**Dedup requires all three signals** (semantic, spatial, temporal). Semantic similarity alone
would merge unrelated floods that use similar words; location and time keep clusters honest.
Reports without a location fall back to semantic and temporal matching only.

## Known limits of the framework stage

- The built-in embedder is lexical (hashed word and character n-grams). It handles near-paraphrase
  but not true semantic similarity or other languages. Sentence-BERT is the intended upgrade, and
  the similarity threshold must be re-tuned when it is switched on.
- Extraction is keyword rules over English text. Every pattern and weight is a proposal to be
  calibrated with domain experts, not a validated model.
- No authentication yet. Override and status endpoints must be protected before any real use.

## LoRa 20-Byte Packet Specification

The physical and mesh relays transmit compact 20-byte binary telemetry frames to guarantee delivery over single SF9 packets and 28-character Base64 SMS:

Matches the packed big-endian struct (`>BBB6sIIB` + `>H`) implemented in `backend/app/services/packet_codec.py`:

| Byte Offset | Field Name | Description & Encoding |
|---|---|---|
| `0` | Header (`ver·chan·lang`) | 1-bit version, 2-bit channel (`voice`/`sms`/`app`/`lora`), 5-bit language ID |
| `1` | Incident Type | 8-bit ID (`other`, `flood`, `collapse`, `rescue`, `medical`, `supplies`) |
| `2` | People Affected | 8-bit unsigned count clamped to `0..255` |
| `3..8` | Geo-cell | 6 bytes: 24-bit unsigned latitude (`[-90, 90]`) + 24-bit unsigned longitude (`[-180, 180]`) |
| `9..12` | Timestamp | 32-bit unsigned Unix epoch seconds |
| `13..16` | Node Identifier | 32-bit unsigned transmitter/relay ID |
| `17` | Flags & Hop Count | Bit 0 = `L` (life threat), Bit 1 = `U` (urgency), Bit 2 = `A` (isolation), Bits 3–4 reserved, Bits 5–7 = hop count (`0..7`) |
| `18..19` | CRC-16 Checksum | CRC-16-CCITT (poly `0x1021`, init `0xFFFF`) over bytes `0..17` |

