/*
 * ESP32 + Plantower PMS5003 indoor particulate monitor
 *
 * Reads 32-byte PMS5003 frames on UART2, checks the checksum, averages the
 * atmospheric PM1.0 / PM2.5 / PM10 values and the six particle-count bins,
 * drives three status LEDs from the PM2.5 level, and publishes JSON over
 * MQTT on TLS 1.2 with a retained Last Will.
 *
 * Between samples the sensor is put to sleep with its SET pin to spare the fan.
 * Credentials and the lab CA certificate live in secrets.h (not committed).
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <math.h>
#include <string.h>
#include "secrets.h"

static const int PIN_PMS_RX = 16;   // ESP32 RX2  <- PMS5003 pin 5 TX
static const int PIN_PMS_TX = 17;   // ESP32 TX2  -> PMS5003 pin 4 RX (unused in active mode)
static const int PIN_PMS_SET = 25;  // PMS5003 pin 3 SET: HIGH = run, LOW = sleep
static const int PIN_LED_GREEN = 18;
static const int PIN_LED_YELLOW = 19;
static const int PIN_LED_RED = 23;

// One measurement cycle: wake, warm up the fan, collect frames, publish, sleep.
static const uint32_t CYCLE_MS = 60000;
static const uint32_t WARMUP_MS = 30000;
static const uint32_t COLLECT_MS = 10000;
static const uint32_t WIFI_RETRY_MS = 10000;
static const uint32_t MQTT_RETRY_MS = 5000;

// Educational PM2.5 bands in ug/m3 (WHO 2021 24-hour guideline is 15 ug/m3).
static const float PM25_MODERATE = 15.0f;
static const float PM25_HIGH = 35.0f;

WiFiClientSecure tlsClient;
PubSubClient mqtt(tlsClient);

char topicTelemetry[96];
char topicEvent[96];
char topicStatus[96];

enum Phase { PH_SLEEP, PH_WARMUP, PH_COLLECT };
Phase phase = PH_SLEEP;
uint32_t phaseStartMs = 0;
uint32_t lastWifiAttemptMs = 0;
uint32_t lastMqttAttemptMs = 0;

// Frame parser
uint8_t frame[32];
uint8_t frameLen = 0;

struct Accum {
  uint32_t n;
  uint32_t pm1;
  uint32_t pm25;
  uint32_t pm10;
  uint32_t c03;
  uint32_t c05;
  uint32_t c10;
  uint32_t c25;
  uint32_t c50;
  uint32_t c100;
  uint32_t badFrames;
};
Accum acc;

const char *lastBand = "unknown";

uint16_t be16(const uint8_t *p) {
  return (uint16_t)((p[0] << 8) | p[1]);
}

void resetAccum() {
  memset(&acc, 0, sizeof(acc));
}

void setSensorAwake(bool awake) {
  digitalWrite(PIN_PMS_SET, awake ? HIGH : LOW);
}

void setLeds(bool g, bool y, bool r) {
  digitalWrite(PIN_LED_GREEN, g ? HIGH : LOW);
  digitalWrite(PIN_LED_YELLOW, y ? HIGH : LOW);
  digitalWrite(PIN_LED_RED, r ? HIGH : LOW);
}

const char *bandFor(float pm25) {
  if (pm25 <= PM25_MODERATE) return "good";
  if (pm25 <= PM25_HIGH) return "moderate";
  return "high";
}

void showBand(const char *band) {
  if (strcmp(band, "good") == 0) setLeds(true, false, false);
  else if (strcmp(band, "moderate") == 0) setLeds(false, true, false);
  else if (strcmp(band, "high") == 0) setLeds(false, false, true);
  else setLeds(false, false, false);
}

// Returns true when a complete, checksum-valid frame has been stored in frame[].
bool readFrame() {
  while (Serial2.available() > 0) {
    uint8_t b = (uint8_t)Serial2.read();
    if (frameLen == 0) {
      if (b == 0x42) frame[frameLen++] = b;
      continue;
    }
    if (frameLen == 1) {
      if (b == 0x4D) {
        frame[frameLen++] = b;
      } else if (b == 0x42) {
        frame[0] = 0x42;
        frameLen = 1;
      } else {
        frameLen = 0;
      }
      continue;
    }
    frame[frameLen++] = b;
    if (frameLen < 32) continue;
    frameLen = 0;

    if (be16(&frame[2]) != 28) {
      acc.badFrames++;
      continue;
    }
    uint16_t sum = 0;
    for (int i = 0; i < 30; i++) sum += frame[i];
    if (sum != be16(&frame[30])) {
      acc.badFrames++;
      continue;
    }
    return true;
  }
  return false;
}

void acceptFrame() {
  // Atmospheric-environment concentrations (not the CF=1 factory values).
  acc.pm1 += be16(&frame[10]);
  acc.pm25 += be16(&frame[12]);
  acc.pm10 += be16(&frame[14]);
  acc.c03 += be16(&frame[16]);
  acc.c05 += be16(&frame[18]);
  acc.c10 += be16(&frame[20]);
  acc.c25 += be16(&frame[22]);
  acc.c50 += be16(&frame[24]);
  acc.c100 += be16(&frame[26]);
  acc.n++;
}

void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  uint32_t now = millis();
  if (lastWifiAttemptMs != 0 && (now - lastWifiAttemptMs) < WIFI_RETRY_MS) return;
  lastWifiAttemptMs = now;
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASS);
}

void publishStatus(const char *state) {
  if (!mqtt.connected()) return;
  char payload[64];
  snprintf(payload, sizeof(payload), "{\"state\":\"%s\"}", state);
  mqtt.publish(topicStatus, payload, true);
}

void ensureMqtt() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) return;
  uint32_t now = millis();
  if (lastMqttAttemptMs != 0 && (now - lastMqttAttemptMs) < MQTT_RETRY_MS) return;
  lastMqttAttemptMs = now;

  // Last Will: retained "offline" if the broker loses this client.
  bool ok = mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS,
                         topicStatus, 1, true, "{\"state\":\"offline\"}");
  if (ok) {
    publishStatus("online");
    Serial.println("MQTT connected");
  } else {
    Serial.printf("MQTT connect failed, rc=%d\n", mqtt.state());
  }
}

void publishEvent(const char *event, const char *detail) {
  if (!mqtt.connected()) return;
  char payload[160];
  snprintf(payload, sizeof(payload),
           "{\"event\":\"%s\",\"detail\":\"%s\",\"uptime_s\":%lu}",
           event, detail, (unsigned long)(millis() / 1000));
  mqtt.publish(topicEvent, payload, false);
}

void finishCollection() {
  if (acc.n == 0) {
    Serial.println("No valid PMS5003 frames in this window");
    showBand("fault");
    publishEvent("sensor_fault", "no_valid_frames");
    lastBand = "fault";
    return;
  }

  float pm1 = acc.pm1 / (float)acc.n;
  float pm25 = acc.pm25 / (float)acc.n;
  float pm10 = acc.pm10 / (float)acc.n;
  const char *band = bandFor(pm25);
  showBand(band);

  char payload[420];
  snprintf(payload, sizeof(payload),
           "{\"pm1_0\":%.1f,\"pm2_5\":%.1f,\"pm10\":%.1f,"
           "\"n0_3\":%.0f,\"n0_5\":%.0f,\"n1_0\":%.0f,"
           "\"n2_5\":%.0f,\"n5_0\":%.0f,\"n10\":%.0f,"
           "\"samples\":%lu,\"bad_frames\":%lu,\"band\":\"%s\","
           "\"rssi\":%d,\"uptime_s\":%lu}",
           pm1, pm25, pm10,
           acc.c03 / (float)acc.n, acc.c05 / (float)acc.n, acc.c10 / (float)acc.n,
           acc.c25 / (float)acc.n, acc.c50 / (float)acc.n, acc.c100 / (float)acc.n,
           (unsigned long)acc.n, (unsigned long)acc.badFrames, band,
           WiFi.RSSI(), (unsigned long)(millis() / 1000));

  Serial.println(payload);
  if (mqtt.connected()) {
    mqtt.publish(topicTelemetry, payload, false);
  }

  if (strcmp(band, lastBand) != 0 && strcmp(lastBand, "unknown") != 0) {
    char detail[48];
    snprintf(detail, sizeof(detail), "%s_to_%s", lastBand, band);
    publishEvent("band_change", detail);
  } else if (strcmp(lastBand, "unknown") == 0) {
    publishEvent("first_reading", band);
  }
  if (strcmp(lastBand, "fault") == 0 && strcmp(band, "fault") != 0) {
    publishEvent("sensor_recovered", band);
  }
  lastBand = band;
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_PMS_SET, OUTPUT);
  pinMode(PIN_LED_GREEN, OUTPUT);
  pinMode(PIN_LED_YELLOW, OUTPUT);
  pinMode(PIN_LED_RED, OUTPUT);
  setLeds(false, false, false);
  setSensorAwake(true);

  Serial2.begin(9600, SERIAL_8N1, PIN_PMS_RX, PIN_PMS_TX);

  snprintf(topicTelemetry, sizeof(topicTelemetry), "air/pms5003/%s/telemetry", DEVICE_ID);
  snprintf(topicEvent, sizeof(topicEvent), "air/pms5003/%s/event", DEVICE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "air/pms5003/%s/status", DEVICE_ID);

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  tlsClient.setCACert(MQTT_CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(30);

  resetAccum();
  phase = PH_WARMUP;
  phaseStartMs = millis();
  Serial.println("PMS5003 monitor starting");
}

void loop() {
  ensureWifi();
  ensureMqtt();
  mqtt.loop();

  uint32_t now = millis();

  if (phase == PH_SLEEP) {
    if ((now - phaseStartMs) >= (CYCLE_MS - WARMUP_MS - COLLECT_MS)) {
      setSensorAwake(true);
      // Drop bytes left in the UART buffer from the previous cycle.
      while (Serial2.available() > 0) Serial2.read();
      frameLen = 0;
      resetAccum();
      phase = PH_WARMUP;
      phaseStartMs = now;
    }
    delay(5);
    return;
  }

  if (phase == PH_WARMUP) {
    // Keep the parser aligned, but discard warmup frames.
    while (readFrame()) { }
    if ((now - phaseStartMs) >= WARMUP_MS) {
      resetAccum();
      phase = PH_COLLECT;
      phaseStartMs = now;
    }
    delay(2);
    return;
  }

  // PH_COLLECT
  while (readFrame()) acceptFrame();
  if ((now - phaseStartMs) >= COLLECT_MS) {
    finishCollection();
    setSensorAwake(false);
    phase = PH_SLEEP;
    phaseStartMs = now;
  }
  delay(2);
}
