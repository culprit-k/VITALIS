# ESP32 synthetic gateway: implementation and first bench procedure

**Status:** firmware and laptop receiver are software artifacts only. No physical board has been connected or tested. Synthetic values only; no sensor, person, clinical monitor, hospital feed, Wi-Fi, or treatment/triage workflow.

## Data path

```mermaid
flowchart LR
    A[ESP32-S3 synthetic signal generator] -->|USB serial, 115200 baud, JSONL transport frames| B[Python ESP32 adapter]
    B --> C[Canonical observation-v1 envelope]
    C --> D[Shared schema parser and sequence checks]
    D --> E[TimestampedTwinStream]
    E --> F[AdaptivePhysiologicalTwin]
    F --> G[Aggregate research-only summary]
```

The firmware emits two toy channels once per second: heart rate in `bpm` and SpO₂ in `%`. Values are deterministic bounded sinusoids, not physiological simulation suitable for validation.

### Transport boundary and canonical mapping

The ESP32 wire frame is deliberately a small device transport format containing `seq`, `elapsed_ms`, `session_id`, `channel`, `value`, `unit`, `quality`, and `source`. A ready banner declares `mode=synthetic_only`, `schema_version=1.0.0`, and an ephemeral random boot-session token. Sequence numbers increment for every emitted message (not once per two-channel frame).

The laptop adapter:
1. Requires a valid ready banner before accepting samples.
2. Anchors the ESP32 elapsed clock to receiver UTC at the first accepted frame. This is an approximate session clock, not clock-synchronization validation.
3. Converts each frame into the shared `schemas/observation-v1.schema.json` envelope: `schema_version`, `session_id`, `source_id`, `sequence`, `channel`, `timestamp`, `quality`, `value`, and `unit`.
4. Uses the shared `vitalis.transport.parse_envelope` parser and `to_stream_observation` mapper before data can enter the twin.
5. Rejects duplicate/out-of-order global sequences and mismatched session tokens. A new boot token resets the in-memory stream and twin state.

The adapter currently supports only the two synthetic scalar channels emitted by this firmware. It does not silently map ECG waveforms or other channels.

## Software-only checks

From the repository root:

```bash
pip install -e ".[dev]"
pytest -q tests/test_esp32_gateway.py tests/test_stream.py tests/test_transport.py
```

Replay an ESP32-format JSONL fixture through stdin:

```bash
python scripts/receive_esp32_stream.py --stdin < synthetic_esp32_frames.jsonl
```

The receiver reads stdin for replay or USB serial with `--port COM4` (Windows) or `--port /dev/ttyACM0` (Linux; exact name varies). Serial mode requires `pip install pyserial`. On macOS, select the corresponding `/dev/cu.*` device. Do not guess a port; inspect the OS device list.

## Firmware upload after the board arrives

1. Install Arduino IDE and the Espressif ESP32 board package.
2. Select the exact ESP32-S3 DevKitC-1 board/USB port after confirming the board revision.
3. Open `firmware/esp32_synthetic_gateway/esp32_synthetic_gateway.ino`, compile, and upload.
4. Open the serial monitor at **115200 baud** to confirm the ready banner and two JSON lines per second.
5. Close the serial monitor before starting the Python receiver; serial ports are usually exclusive.
6. In a terminal, install the project and serial support, then run:
   ```bash
   pip install -e ".[dev]"
   pip install pyserial
   python scripts/receive_esp32_stream.py --port <YOUR_SERIAL_PORT>
   ```
7. Verify accepted messages increase, coverage is visible, and the receiver prints no repeated rejections. Stop with Ctrl+C.

## Failure cases and limits

- Malformed JSON, unknown channels, unit mismatch, non-finite values, wrong quality/source, wrong schema fields, invalid timestamps, mismatched session tokens, and regressing/duplicate sequences are rejected.
- Core stream validation rejects per-channel duplicate/out-of-order timestamps and values older than the freshness window.
- Output is summary-only: it does not print sample values and does not write files. Terminal output is still a live operational record; do not pipe it into a public log with sensitive environment information.
- The simple session-time anchor uses host wall-clock time at receiver start. It does not establish device clock accuracy or cross-device synchronization.
- The current firmware is synthetic-only and deliberately has no sensor drivers. Do not connect sensors or people to this bench.
- The twin state is a unitless heuristic, not a probability, diagnosis, clinical alarm, or treatment recommendation. No supervised predictor is loaded by this receiver.

## What this milestone does not complete

It does not prove physical serial behavior, ESP32 board compatibility, USB stability, electrical safety, sensor validity, clinical performance, or real-time guarantees. After hardware arrives, record the exact board/firmware revision and run a minimum 30-minute dummy/synthetic stream, disconnect/reconnect, process restart, and dropped/invalid-message checks. Physical Gate 3 remains open until the test is actually performed and reviewed.
