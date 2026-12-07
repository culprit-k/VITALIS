"""USB-serial adapter for the VITALIS canonical bench observation contract.

ESP32 frames carry a monotonic boot clock. This adapter anchors that clock to
receiver UTC time, constructs the versioned observation envelope, validates it
with the shared transport parser, and emits aggregate-only research summaries.
Synthetic bench data only; no patient connection or clinical use.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from typing import TextIO

from vitalis.adaptive_twin import AdaptivePhysiologicalTwin, TwinConfig
from vitalis.stream import TimestampedTwinStream
from vitalis.transport import SCHEMA_VERSION, parse_envelope, to_stream_observation

SOURCE = "esp32-synthetic-v1"
CHANNELS = {"heart_rate": "bpm", "spo2": "%"}
BANNER_TYPE = "vitalis_gateway_ready"


def parse_message(
    line: str, session_start: datetime, expected_session_id: str | None = None
):
    """Adapt one ESP32 frame into a validated canonical envelope and Observation."""
    if session_start.tzinfo is None or session_start.utcoffset() is None:
        raise ValueError("session_start must be timezone-aware")
    try:
        message = json.loads(line)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("invalid JSON line") from exc
    if not isinstance(message, dict):
        raise ValueError("message must be a JSON object")
    if message.get("type") == BANNER_TYPE:
        raise ValueError("ready banner is not an observation")
    required = {
        "seq", "elapsed_ms", "session_id", "channel", "value", "unit",
        "quality", "source",
    }
    if set(message) != required:
        raise ValueError("message fields do not match ESP32 transport v1")
    seq = message["seq"]
    elapsed_ms = message["elapsed_ms"]
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ValueError("seq must be a non-negative integer")
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or elapsed_ms < 0:
        raise ValueError("elapsed_ms must be a non-negative integer")
    session_id = message["session_id"]
    if not isinstance(session_id, str) or not session_id or len(session_id) > 64:
        raise ValueError("session_id must be a non-empty string")
    if expected_session_id is not None and session_id != expected_session_id:
        raise ValueError("sample session_id does not match active gateway session")
    channel = message["channel"]
    if channel not in CHANNELS:
        raise ValueError("unsupported channel")
    if message["unit"] != CHANNELS[channel]:
        raise ValueError("unit mismatch")
    if message["quality"] != "good":
        raise ValueError("quality must be good")
    if message["source"] != SOURCE:
        raise ValueError("unexpected source")

    canonical = {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "source_id": SOURCE,
        "sequence": seq,
        "channel": channel,
        "timestamp": (
            session_start.astimezone(timezone.utc) + timedelta(milliseconds=elapsed_ms)
        ).isoformat().replace("+00:00", "Z"),
        "quality": message["quality"],
        "value": message["value"],
        "unit": message["unit"],
    }
    envelope = parse_envelope(json.dumps(canonical, separators=(",", ":")))
    return envelope, to_stream_observation(envelope)


def make_stream() -> TimestampedTwinStream:
    twin = AdaptivePhysiologicalTwin(
        channels=list(CHANNELS),
        config=TwinConfig(min_history=5, history_window=48, min_channels=2, min_systems=2),
    )
    return TimestampedTwinStream(twin, channel_units=CHANNELS, max_age_seconds=10)


def run_lines(lines: TextIO, *, output: TextIO = sys.stdout) -> int:
    """Process serial/JSONL input without persisting raw frames or sample values."""
    session_start: datetime | None = None
    active_session_id: str | None = None
    stream = make_stream()
    accepted = rejected = banners = 0
    last_seq = -1
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            try:
                message = json.loads(line)
            except (json.JSONDecodeError, TypeError) as exc:
                raise ValueError("invalid JSON line") from exc
            if not isinstance(message, dict):
                raise ValueError("message must be a JSON object")

            if message.get("type") == BANNER_TYPE:
                if (
                    message.get("mode") != "synthetic_only"
                    or message.get("schema_version") != SCHEMA_VERSION
                    or not isinstance(message.get("session_id"), str)
                    or not message["session_id"]
                ):
                    raise ValueError("unsupported gateway ready banner")
                banners += 1
                new_session_id = message["session_id"]
                if active_session_id is not None and new_session_id != active_session_id:
                    # A new boot token marks a new isolated stream/twin session.
                    stream.reset()
                    session_start = None
                    last_seq = -1
                active_session_id = new_session_id
                continue

            if active_session_id is None:
                raise ValueError("sample received before gateway ready banner")
            if session_start is None:
                # Anchor device uptime to receipt time. This is not clock-sync validation.
                raw_elapsed = message.get("elapsed_ms")
                if isinstance(raw_elapsed, bool) or not isinstance(raw_elapsed, int) or raw_elapsed < 0:
                    raise ValueError("elapsed_ms must be a non-negative integer")
                session_start = datetime.now(timezone.utc) - timedelta(milliseconds=raw_elapsed)

            envelope, observation = parse_message(
                line, session_start, expected_session_id=active_session_id
            )
            if envelope.sequence <= last_seq:
                raise ValueError("duplicate or out-of-order global sequence")
            last_seq = envelope.sequence
            if not stream.ingest(observation):
                rejected += 1
                continue
            accepted += 1
            result = stream.score(observation.timestamp)
            summary = {
                "type": "vitalis_twin_summary",
                "accepted_messages": accepted,
                "rejected_messages": rejected,
                "sequence": envelope.sequence,
                "coverage": result["coverage"],
                "eligible": result["eligible"],
                "state": result["state"],
                "trajectory_score": result["trajectory_score"],
                "score_semantics": "unitless heuristic; not a probability or clinical risk",
                "research_only": True,
            }
            print(json.dumps(summary, separators=(",", ":"), allow_nan=False), file=output)
        except (ValueError, OverflowError) as exc:
            rejected += 1
            print(json.dumps({
                "type": "gateway_rejection", "reason": str(exc),
                "rejected_messages": rejected,
            }), file=output)
    print(json.dumps({
        "type": "gateway_session_summary", "accepted_messages": accepted,
        "rejected_messages": rejected, "ready_banners": banners,
        "raw_data_persisted": False, "research_only": True,
    }), file=output)
    return 0 if rejected == 0 else 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="USB serial port, e.g. COM4 or /dev/ttyACM0")
    source.add_argument("--stdin", action="store_true",
                        help="read newline-delimited messages from stdin for offline tests")
    parser.add_argument("--baud", type=int, default=115200)
    args = parser.parse_args()
    if args.baud <= 0:
        parser.error("--baud must be positive")
    if args.stdin:
        return run_lines(sys.stdin)
    try:
        import serial  # type: ignore[import-not-found]
    except ImportError:
        print('Install optional serial support with: pip install pyserial', file=sys.stderr)
        return 3
    try:
        with serial.Serial(args.port, args.baud, timeout=1) as device:
            print("Connected. Ctrl+C to stop. Synthetic bench mode only.", file=sys.stderr)
            return run_lines(device)
    except KeyboardInterrupt:
        return 130
    except serial.SerialException as exc:
        print(f"Serial connection failed: {exc}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
