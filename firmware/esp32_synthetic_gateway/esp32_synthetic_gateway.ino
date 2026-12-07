/*
 * VITALIS synthetic gateway — ESP32-S3 bench firmware.
 * Generated values only. No sensors, patient connection, Wi-Fi, or storage.
 * Emits canonicalizable JSONL transport frames over USB serial.
 */
#include <Arduino.h>
#include <math.h>

static uint32_t sequenceNumber = 0;
static uint32_t nextFrameAt = 0;
static const uint32_t PERIOD_MS = 1000;
static char sessionId[32];

void emitSample(const char* channel, float value, const char* unit, uint32_t elapsedMs) {
  Serial.print("{\"seq\":");
  Serial.print(sequenceNumber++);
  Serial.print(",\"elapsed_ms\":");
  Serial.print(elapsedMs);
  Serial.print(",\"session_id\":\"");
  Serial.print(sessionId);
  Serial.print("\",\"channel\":\"");
  Serial.print(channel);
  Serial.print("\",\"value\":");
  Serial.print(value, 2);
  Serial.print(",\"unit\":\"");
  Serial.print(unit);
  Serial.print("\",\"quality\":\"good\",\"source\":\"esp32-synthetic-v1\"}\n");
}

void setup() {
  Serial.begin(115200);
  const uint32_t waitStarted = millis();
  while (!Serial && millis() - waitStarted < 3000) {
    delay(10);
  }
  snprintf(sessionId, sizeof(sessionId), "esp32-%08lx", (unsigned long)esp_random());
  nextFrameAt = millis();
  Serial.print("{\"type\":\"vitalis_gateway_ready\",\"mode\":\"synthetic_only\",");
  Serial.print("\"schema_version\":\"1.0.0\",\"session_id\":\"");
  Serial.print(sessionId);
  Serial.println("\"}");
}

void loop() {
  const uint32_t now = millis();
  if ((int32_t)(now - nextFrameAt) < 0) {
    delay(2);
    return;
  }
  nextFrameAt = now + PERIOD_MS;

  // Deterministic, bounded toy signals for transport/software testing only.
  const float t = (float)now / 1000.0f;
  const float heartRate = 76.0f + 4.0f * sinf(t / 8.0f);
  const float spo2 = 97.0f + 0.6f * sinf(t / 13.0f);
  // Sequence is unique and strictly increasing per emitted message.
  emitSample("heart_rate", heartRate, "bpm", now);
  emitSample("spo2", spo2, "%", now);
}
