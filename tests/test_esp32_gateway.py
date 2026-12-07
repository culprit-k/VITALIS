from datetime import datetime, timezone
import json
from io import StringIO

import pytest

from scripts.receive_esp32_stream import parse_message, run_lines

START = datetime(2026, 10, 18, 12, tzinfo=timezone.utc)
SESSION_A = "esp32-test-a"
SESSION_B = "esp32-test-b"


def payload(**overrides):
    data = {
        "seq": 3, "elapsed_ms": 1000, "session_id": SESSION_A,
        "channel": "heart_rate", "value": 72.5, "unit": "bpm",
        "quality": "good", "source": "esp32-synthetic-v1",
    }
    data.update(overrides)
    return json.dumps(data)


def ready(session_id=SESSION_A):
    return json.dumps({
        "type": "vitalis_gateway_ready", "mode": "synthetic_only",
        "schema_version": "1.0.0", "session_id": session_id,
    })


def test_valid_esp32_frame_maps_to_canonical_observation():
    envelope, observation = parse_message(payload(), START, SESSION_A)
    assert envelope.schema_version == "1.0.0"
    assert envelope.session_id == SESSION_A
    assert envelope.source_id == "esp32-synthetic-v1"
    assert envelope.sequence == 3
    assert envelope.channel == "heart_rate"
    assert observation.timestamp == START.replace(second=1)
    assert observation.value == 72.5
    assert observation.unit == "bpm"


@pytest.mark.parametrize("line", [
    "not json",
    json.dumps([]),
    payload(extra="not-allowed"),
    payload(seq=True),
    payload(elapsed_ms=-1),
    payload(channel="temperature"),
    payload(unit="%"),
    payload(quality="suspect"),
    payload(source="unknown-device"),
    payload(value=float("nan")),
    payload(value=True),
    payload(session_id="wrong-session"),
])
def test_malformed_or_unsafe_frames_fail_closed(line):
    with pytest.raises(ValueError):
        parse_message(line, START, SESSION_A)


def test_naive_session_start_rejected():
    with pytest.raises(ValueError):
        parse_message(payload(), datetime(2026, 10, 18, 12), SESSION_A)


def test_ready_banner_is_not_an_observation():
    with pytest.raises(ValueError, match="ready banner"):
        parse_message(ready(), START, SESSION_A)


def test_stdin_replay_uses_canonical_adapter_and_aggregate_only_output():
    rows = "\n".join([
        ready(),
        payload(seq=0, elapsed_ms=0, channel="heart_rate", value=72.0),
        payload(seq=1, elapsed_ms=0, channel="spo2", value=98.0, unit="%"),
        payload(seq=2, elapsed_ms=1000, channel="heart_rate", value=72.2),
        payload(seq=3, elapsed_ms=1000, channel="spo2", value=97.8, unit="%"),
    ]) + "\n"
    output = StringIO()
    assert run_lines(StringIO(rows), output=output) == 0
    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    assert lines[-1]["type"] == "gateway_session_summary"
    assert lines[-1]["accepted_messages"] == 4
    assert lines[-1]["raw_data_persisted"] is False
    assert all("value" not in item for item in lines)


def test_duplicate_global_sequence_is_rejected_even_for_another_channel():
    rows = "\n".join([
        ready(),
        payload(seq=0, elapsed_ms=0, channel="heart_rate", value=72.0),
        payload(seq=0, elapsed_ms=0, channel="spo2", value=98.0, unit="%"),
    ]) + "\n"
    output = StringIO()
    assert run_lines(StringIO(rows), output=output) == 2
    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    assert lines[-1]["accepted_messages"] == 1
    assert lines[-1]["rejected_messages"] == 1
    assert any(
        item.get("type") == "gateway_rejection"
        and item.get("reason") == "duplicate or out-of-order global sequence"
        for item in lines
    )


def test_end_to_end_synthetic_gateway_replay_reaches_twin_without_raw_output():
    messages = [ready()]
    for seq in range(8):
        messages.append(payload(
            seq=2 * seq, elapsed_ms=seq * 1000, channel="heart_rate",
            value=72.0 + seq * 0.2, unit="bpm",
        ))
        messages.append(payload(
            seq=2 * seq + 1, elapsed_ms=seq * 1000, channel="spo2",
            value=98.0 - seq * 0.05, unit="%",
        ))
    output = StringIO()
    assert run_lines(StringIO("\n".join(messages) + "\n"), output=output) == 0
    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    summaries = [item for item in lines if item["type"] == "vitalis_twin_summary"]
    session = lines[-1]
    assert len(summaries) == 16
    assert session["type"] == "gateway_session_summary"
    assert session["accepted_messages"] == 16
    assert session["rejected_messages"] == 0
    assert any(item["eligible"] for item in summaries)
    assert all(item["research_only"] is True for item in summaries)
    assert all("value" not in item for item in lines)
    assert all("trajectory_score" not in item or item["type"] == "vitalis_twin_summary"
               for item in lines)


def test_new_boot_session_resets_sequence_and_twin_state():
    rows = "\n".join([
        ready(SESSION_A),
        payload(seq=0, elapsed_ms=0, channel="heart_rate", value=72.0),
        payload(seq=1, elapsed_ms=0, channel="spo2", value=98.0, unit="%"),
        ready(SESSION_B),
        payload(seq=0, elapsed_ms=0, session_id=SESSION_B,
                channel="heart_rate", value=72.1),
        payload(seq=1, elapsed_ms=0, session_id=SESSION_B,
                channel="spo2", value=97.9, unit="%"),
    ]) + "\n"
    output = StringIO()
    assert run_lines(StringIO(rows), output=output) == 0
    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    session = lines[-1]
    assert session["type"] == "gateway_session_summary"
    assert session["accepted_messages"] == 4
    assert session["rejected_messages"] == 0
    assert session["ready_banners"] == 2
    assert all("value" not in item for item in lines)


def test_sample_before_ready_banner_is_rejected():
    output = StringIO()
    assert run_lines(StringIO(payload(seq=0, elapsed_ms=0) + "\n"), output=output) == 2
    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    assert lines[0]["reason"] == "sample received before gateway ready banner"
