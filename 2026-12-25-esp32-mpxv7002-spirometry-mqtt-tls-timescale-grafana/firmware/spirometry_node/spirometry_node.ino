/*
 * ESP32 + MPXV7002DP educational spirometry / peak-flow node
 * Samples differential pressure at 100 Hz, estimates flow and volume,
 * detects tidal breaths, and records a forced expiratory maneuver.
 * Publishes over MQTT TLS 1.2. Credentials live in secrets.h (not committed).
 *
 * Educational only. Not a certified medical device.
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <math.h>
#include "secrets.h"

static const int PIN_PRESSURE = 34;   // ADC1, input only
static const int PIN_BUTTON = 27;     // active LOW, internal pull-up
static const int PIN_SDA = 21;
static const int PIN_SCL = 22;

static const uint32_t SAMPLE_US = 10000;  // 100 Hz
static const float DT_S = 0.010f;
static const float SENSOR_SUPPLY_V = 5.0f;
// Divider: 10 kOhm from VOUT to ADC node, 18 kOhm from ADC node to GND.
static const float DIVIDER_RATIO = 18.0f / 28.0f;
static const float PRESSURE_DEADBAND_KPA = 0.012f;
// Litres/second per sqrt(kPa). Calibrate with a known-volume syringe.
static const float FLOW_K = 4.0f;
static const float FLOW_SIGN = 1.0f;  // set to -1 if expiration reads negative

static const float MANEUVER_START_LPS = 0.40f;
static const float MANEUVER_END_LPS = 0.10f;
static const uint32_t MANEUVER_END_HOLD_MS = 1000;
static const uint32_t MANEUVER_MAX_MS = 15000;
static const float BREATH_START_LPS = 0.15f;
static const float BREATH_END_LPS = 0.05f;

Adafruit_SSD1306 display(128, 64, &Wire, -1);
bool oledOk = false;

WiFiClientSecure tlsClient;
PubSubClient mqtt(tlsClient);

float zeroKpa = 0.0f;
float pressureKpa = 0.0f;
float flowLps = 0.0f;
float flowFilt = 0.0f;

enum ManeuverState { M_IDLE, M_ARMED, M_RUNNING };
ManeuverState mState = M_IDLE;
uint32_t maneuverStartMs = 0;
uint32_t belowEndSinceMs = 0;
float volumeL = 0.0f;
float pefLps = 0.0f;
float fev1L = 0.0f;
bool fev1Captured = false;
float lastPefLMin = NAN;
float lastFev1 = NAN;
float lastFvc = NAN;
float lastRatio = NAN;

bool inExpiration = false;
uint32_t lastBreathMs = 0;
float breathIntervals[6];
int breathCount = 0;
int breathIndex = 0;
float respBpm = NAN;

bool buttonStable = false;
bool buttonLastRaw = false;
uint32_t buttonChangedMs = 0;

uint32_t lastSampleUs = 0;
uint32_t lastPublishMs = 0;
uint32_t lastDisplayMs = 0;
uint32_t lastMqttAttemptMs = 0;
uint32_t lastWifiAttemptMs = 0;

char topicTelemetry[96];
char topicEvent[96];
char topicStatus[96];

float readPressureKpa() {
  uint32_t acc = 0;
  for (int i = 0; i < 8; i++) acc += analogReadMilliVolts(PIN_PRESSURE);
  float pinV = (acc / 8.0f) / 1000.0f;
  float sensorV = pinV / DIVIDER_RATIO;
  return (sensorV / SENSOR_SUPPLY_V - 0.5f) / 0.2f;
}

float pressureToFlow(float dpKpa) {
  if (fabsf(dpKpa) < PRESSURE_DEADBAND_KPA) return 0.0f;
  float mag = FLOW_K * sqrtf(fabsf(dpKpa));
  return FLOW_SIGN * copysignf(mag, dpKpa);
}

void calibrateZero() {
  double sum = 0.0;
  const int n = 200;
  for (int i = 0; i < n; i++) {
    sum += readPressureKpa();
    delay(10);
  }
  zeroKpa = (float)(sum / n);
}

bool buttonPressedEdge() {
  bool raw = digitalRead(PIN_BUTTON) == LOW;
  uint32_t now = millis();
  if (raw != buttonLastRaw) {
    buttonLastRaw = raw;
    buttonChangedMs = now;
  }
  if ((now - buttonChangedMs) > 40 && raw != buttonStable) {
    buttonStable = raw;
    if (buttonStable) return true;
  }
  return false;
}

void noteBreath(uint32_t now) {
  if (lastBreathMs != 0) {
    float interval = (now - lastBreathMs) / 1000.0f;
    if (interval >= 1.0f && interval <= 12.0f) {
      breathIntervals[breathIndex] = interval;
      breathIndex = (breathIndex + 1) % 6;
      if (breathCount < 6) breathCount++;
      float sum = 0.0f;
      for (int i = 0; i < breathCount; i++) sum += breathIntervals[i];
      float mean = sum / breathCount;
      if (mean > 0.1f) respBpm = 60.0f / mean;
    }
  }
  lastBreathMs = now;
}

void updateTidal(uint32_t now) {
  if (!inExpiration && flowFilt >= BREATH_START_LPS) {
    inExpiration = true;
    noteBreath(now);
  } else if (inExpiration && flowFilt <= BREATH_END_LPS) {
    inExpiration = false;
  }
}

void finishManeuver(uint32_t now) {
  float duration = (now - maneuverStartMs) / 1000.0f;
  mState = M_IDLE;
  if (duration < 0.5f || volumeL < 0.05f) return;
  lastPefLMin = pefLps * 60.0f;
  lastFev1 = fev1Captured ? fev1L : volumeL;
  lastFvc = volumeL;
  lastRatio = (lastFvc > 0.01f) ? (lastFev1 / lastFvc) : NAN;

  if (!mqtt.connected()) return;
  char payload[320];
  snprintf(payload, sizeof(payload),
           "{\"device_id\":\"%s\",\"event\":\"maneuver\",\"pef_l_min\":%.1f,"
           "\"fev1_l\":%.3f,\"fvc_l\":%.3f,\"fev1_fvc\":%.3f,\"duration_s\":%.2f}",
           DEVICE_ID, lastPefLMin, lastFev1, lastFvc,
           isnan(lastRatio) ? 0.0f : lastRatio, duration);
  mqtt.publish(topicEvent, payload, false);
}

void updateManeuver(uint32_t now) {
  if (mState == M_ARMED && flowFilt >= MANEUVER_START_LPS) {
    mState = M_RUNNING;
    maneuverStartMs = now;
    belowEndSinceMs = 0;
    volumeL = 0.0f;
    pefLps = 0.0f;
    fev1L = 0.0f;
    fev1Captured = false;
  }
  if (mState != M_RUNNING) return;

  if (flowFilt > 0.0f) volumeL += flowFilt * DT_S;
  if (flowFilt > pefLps) pefLps = flowFilt;

  uint32_t elapsed = now - maneuverStartMs;
  if (!fev1Captured && elapsed >= 1000) {
    fev1L = volumeL;
    fev1Captured = true;
  }

  if (elapsed > 300 && flowFilt < MANEUVER_END_LPS) {
    if (belowEndSinceMs == 0) belowEndSinceMs = now;
    if (now - belowEndSinceMs >= MANEUVER_END_HOLD_MS) {
      finishManeuver(now);
      return;
    }
  } else {
    belowEndSinceMs = 0;
  }
  if (elapsed >= MANEUVER_MAX_MS) finishManeuver(now);
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  char payload[384];
  char resp[16];
  char pef[16];
  if (isnan(respBpm)) snprintf(resp, sizeof(resp), "null");
  else snprintf(resp, sizeof(resp), "%.1f", respBpm);
  if (isnan(lastPefLMin)) snprintf(pef, sizeof(pef), "null");
  else snprintf(pef, sizeof(pef), "%.1f", lastPefLMin);
  snprintf(payload, sizeof(payload),
           "{\"device_id\":\"%s\",\"pressure_kpa\":%.4f,\"flow_lps\":%.3f,"
           "\"flow_l_min\":%.1f,\"resp_bpm\":%s,\"maneuver_active\":%s,"
           "\"armed\":%s,\"last_pef_l_min\":%s}",
           DEVICE_ID, pressureKpa, flowFilt, flowFilt * 60.0f, resp,
           mState == M_RUNNING ? "true" : "false",
           mState == M_ARMED ? "true" : "false",
           pef);
  mqtt.publish(topicTelemetry, payload, false);
}

void drawScreen() {
  if (!oledOk) return;
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.print("Spiro edu  ");
  if (mState == M_ARMED) display.print("ARMED");
  else if (mState == M_RUNNING) display.print("BLOW");
  else display.print("tidal");
  display.setCursor(0, 16);
  display.print("Flow ");
  display.print(flowFilt * 60.0f, 0);
  display.print(" L/min");
  display.setCursor(0, 28);
  display.print("dP ");
  display.print(pressureKpa, 3);
  display.print(" kPa");
  display.setCursor(0, 40);
  display.print("RR ");
  if (isnan(respBpm)) display.print("--");
  else display.print(respBpm, 1);
  display.print(" /min");
  display.setCursor(0, 52);
  display.print("PEF ");
  if (isnan(lastPefLMin)) display.print("--");
  else display.print(lastPefLMin, 0);
  display.display();
}

void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  uint32_t now = millis();
  if (lastWifiAttemptMs != 0 && now - lastWifiAttemptMs < 5000) return;
  lastWifiAttemptMs = now;
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASS);
}

void ensureMqtt() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) return;
  uint32_t now = millis();
  if (lastMqttAttemptMs != 0 && now - lastMqttAttemptMs < 5000) return;
  lastMqttAttemptMs = now;
  const char *will = "{\"status\":\"offline\"}";
  if (mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS, topicStatus, 1, true, will)) {
    mqtt.publish(topicStatus, "{\"status\":\"online\"}", true);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_PRESSURE, ADC_11db);

  Wire.begin(PIN_SDA, PIN_SCL);
  oledOk = display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (oledOk) {
    display.clearDisplay();
    display.setTextColor(SSD1306_WHITE);
    display.setCursor(0, 0);
    display.print("Zeroing sensor...");
    display.display();
  }

  snprintf(topicTelemetry, sizeof(topicTelemetry), "telemed/spiro/%s/telemetry", DEVICE_ID);
  snprintf(topicEvent, sizeof(topicEvent), "telemed/spiro/%s/event", DEVICE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "telemed/spiro/%s/status", DEVICE_ID);

  calibrateZero();

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  tlsClient.setCACert(MQTT_CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(30);

  lastSampleUs = micros();
  Serial.printf("zero_kpa=%.4f\n", zeroKpa);
}

void loop() {
  ensureWifi();
  ensureMqtt();
  if (mqtt.connected()) mqtt.loop();

  uint32_t nowUs = micros();
  if ((uint32_t)(nowUs - lastSampleUs) >= SAMPLE_US) {
    lastSampleUs += SAMPLE_US;
    pressureKpa = readPressureKpa() - zeroKpa;
    flowLps = pressureToFlow(pressureKpa);
    flowFilt = 0.7f * flowFilt + 0.3f * flowLps;

    uint32_t now = millis();
    if (buttonPressedEdge() && mState == M_IDLE) mState = M_ARMED;
    if (mState == M_IDLE) updateTidal(now);
    else updateManeuver(now);
  }

  uint32_t now = millis();
  if (now - lastPublishMs >= 1000) {
    lastPublishMs = now;
    publishTelemetry();
  }
  if (now - lastDisplayMs >= 200) {
    lastDisplayMs = now;
    drawScreen();
  }
}
