/*
 * ESP32 educational IV drip-rate monitor
 *
 * An IR slot / photo-interrupter clipped on the drip chamber pulls its digital
 * output to the active level while a drop crosses the beam. The sketch counts
 * drops, estimates drops/min from the median of recent intervals, converts that
 * to mL/h from the set's drop factor, shows the result on an SSD1306 OLED, and
 * sounds a buzzer on no-flow, slow, or fast alarms.
 *
 * Telemetry, alarm events, and a retained Last Will go out over MQTT TLS 1.2.
 * Credentials and the lab CA live in secrets.h (not committed).
 *
 * Educational only. Not a certified medical device. Do not use it to control,
 * verify, or alarm a real infusion. Keep the electronics outside the fluid path
 * and power the bench from USB or a battery, not from a patient-connected supply.
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <string.h>
#include "secrets.h"

static const int PIN_DROP = 27;     // IR sensor DO. Active level set below.
static const int PIN_BUZZER = 26;   // Active buzzer, driven HIGH to sound
static const int PIN_BUTTON = 32;   // Ack / reset button to GND, INPUT_PULLUP
static const int PIN_LED = 2;       // On-board LED on many ESP32 DevKit boards
static const int PIN_SDA = 21;
static const int PIN_SCL = 22;

// true: sensor output is LOW while the beam is blocked by a drop.
static const bool DROP_ACTIVE_LOW = true;

static const uint32_t DEBOUNCE_US = 40000;       // ignore edges closer than 40 ms
static const uint8_t INTERVAL_CAP = 8;
static const uint32_t NO_FLOW_MS = 15000;        // no drop for 15 s after flow started
static const float LOW_DPM = 10.0f;
static const float HIGH_DPM = 40.0f;
static const float DROPS_PER_ML = 20.0f;         // macro drip set; use 60 for a micro set
static const uint32_t TELEMETRY_MS = 5000;
static const uint32_t DISPLAY_MS = 400;
static const uint32_t WIFI_RETRY_MS = 10000;
static const uint32_t MQTT_RETRY_MS = 5000;
static const uint32_t LONG_PRESS_MS = 2000;

Adafruit_SSD1306 display(128, 64, &Wire, -1);
WiFiClientSecure tlsClient;
PubSubClient mqtt(tlsClient);

char topicTelemetry[96];
char topicEvent[96];
char topicStatus[96];

volatile uint32_t isrDropCount = 0;
volatile uint32_t isrLastDropUs = 0;
volatile uint32_t isrIntervals[INTERVAL_CAP];
volatile uint8_t isrIntervalCount = 0;
volatile uint8_t isrIntervalHead = 0;
volatile bool isrHaveDrop = false;

uint32_t seenDrops = 0;
uint32_t totalDrops = 0;
uint32_t lastDropMs = 0;
bool flowStarted = false;

float dropsPerMin = 0.0f;
float mlPerHour = 0.0f;
const char *stateName = "waiting";
const char *publishedState = "";

bool alarmAcked = false;
bool buzzerOn = false;

uint32_t lastTelemetryMs = 0;
uint32_t lastDisplayMs = 0;
uint32_t lastWifiAttemptMs = 0;
uint32_t lastMqttAttemptMs = 0;
bool firstWifiTry = true;
bool firstMqttTry = true;

bool buttonDown = false;
uint32_t buttonDownMs = 0;
bool longPressHandled = false;

void IRAM_ATTR onDropEdge() {
  int level = digitalRead(PIN_DROP);
  bool active = DROP_ACTIVE_LOW ? (level == LOW) : (level == HIGH);
  if (!active) return;

  uint32_t nowUs = micros();
  if (isrHaveDrop && (uint32_t)(nowUs - isrLastDropUs) < DEBOUNCE_US) return;

  if (isrHaveDrop) {
    uint32_t dt = (uint32_t)(nowUs - isrLastDropUs);
    isrIntervals[isrIntervalHead] = dt;
    isrIntervalHead = (uint8_t)((isrIntervalHead + 1) % INTERVAL_CAP);
    if (isrIntervalCount < INTERVAL_CAP) isrIntervalCount++;
  }
  isrLastDropUs = nowUs;
  isrHaveDrop = true;
  isrDropCount++;
}

struct Snapshot {
  uint32_t drops;
  uint32_t lastUs;
  uint8_t n;
  uint32_t intervals[INTERVAL_CAP];
  bool have;
};

Snapshot copySnapshot() {
  Snapshot s;
  noInterrupts();
  s.drops = isrDropCount;
  s.lastUs = isrLastDropUs;
  s.n = isrIntervalCount;
  s.have = isrHaveDrop;
  uint8_t start = (uint8_t)((isrIntervalHead + INTERVAL_CAP - s.n) % INTERVAL_CAP);
  for (uint8_t i = 0; i < s.n; i++) {
    s.intervals[i] = isrIntervals[(start + i) % INTERVAL_CAP];
  }
  interrupts();
  return s;
}

float medianIntervalUs(const Snapshot &s) {
  if (s.n == 0) return 0.0f;
  uint32_t tmp[INTERVAL_CAP];
  for (uint8_t i = 0; i < s.n; i++) tmp[i] = s.intervals[i];
  for (uint8_t i = 1; i < s.n; i++) {
    uint32_t key = tmp[i];
    int j = (int)i - 1;
    while (j >= 0 && tmp[j] > key) {
      tmp[j + 1] = tmp[j];
      j--;
    }
    tmp[j + 1] = key;
  }
  if (s.n % 2 == 1) return (float)tmp[s.n / 2];
  return 0.5f * ((float)tmp[s.n / 2 - 1] + (float)tmp[s.n / 2]);
}

void setBuzzer(bool on) {
  buzzerOn = on;
  digitalWrite(PIN_BUZZER, on ? HIGH : LOW);
  digitalWrite(PIN_LED, on ? HIGH : LOW);
}

bool isAlarm(const char *state) {
  return strcmp(state, "no_flow") == 0 || strcmp(state, "slow") == 0 || strcmp(state, "fast") == 0;
}

void publishJson(const char *topic, const char *payload, bool retained) {
  if (!mqtt.connected()) return;
  mqtt.publish(topic, payload, retained);
}

void publishEvent(const char *event, const char *state) {
  char payload[220];
  snprintf(payload, sizeof(payload),
           "{\"device_id\":\"%s\",\"event\":\"%s\",\"state\":\"%s\",\"drops_per_min\":%.1f,\"ml_per_h\":%.1f,\"total_drops\":%lu}",
           DEVICE_ID, event, state, dropsPerMin, mlPerHour, (unsigned long)totalDrops);
  publishJson(topicEvent, payload, false);
}

void publishTelemetry() {
  char payload[320];
  snprintf(payload, sizeof(payload),
           "{\"device_id\":\"%s\",\"drops_per_min\":%.1f,\"ml_per_h\":%.1f,\"total_drops\":%lu,\"volume_ml\":%.2f,\"state\":\"%s\",\"alarm\":%s,\"acked\":%s,\"drops_per_ml\":%.0f,\"rssi\":%d}",
           DEVICE_ID, dropsPerMin, mlPerHour, (unsigned long)totalDrops,
           (float)totalDrops / DROPS_PER_ML, stateName,
           isAlarm(stateName) ? "true" : "false",
           alarmAcked ? "true" : "false",
           DROPS_PER_ML, WiFi.RSSI());
  publishJson(topicTelemetry, payload, false);
}

void publishStatus(const char *status) {
  char payload[96];
  snprintf(payload, sizeof(payload), "{\"device_id\":\"%s\",\"status\":\"%s\"}", DEVICE_ID, status);
  publishJson(topicStatus, payload, true);
}

void resetTotals() {
  noInterrupts();
  isrDropCount = 0;
  isrIntervalCount = 0;
  isrIntervalHead = 0;
  isrHaveDrop = false;
  interrupts();
  seenDrops = 0;
  totalDrops = 0;
  flowStarted = false;
  dropsPerMin = 0.0f;
  mlPerHour = 0.0f;
  stateName = "waiting";
  alarmAcked = false;
  publishEvent("reset", stateName);
}

void handleButton(uint32_t now) {
  bool pressed = digitalRead(PIN_BUTTON) == LOW;
  if (pressed && !buttonDown) {
    buttonDown = true;
    buttonDownMs = now;
    longPressHandled = false;
  } else if (pressed && buttonDown && !longPressHandled && (now - buttonDownMs) >= LONG_PRESS_MS) {
    longPressHandled = true;
    resetTotals();
  } else if (!pressed && buttonDown) {
    buttonDown = false;
    if (!longPressHandled && (now - buttonDownMs) >= 40) {
      if (isAlarm(stateName)) {
        alarmAcked = true;
        setBuzzer(false);
        publishEvent("ack", stateName);
      }
    }
  }
}

void updateRate(uint32_t now) {
  Snapshot s = copySnapshot();
  if (s.drops != seenDrops) {
    uint32_t added = s.drops - seenDrops;
    seenDrops = s.drops;
    totalDrops += added;
    flowStarted = true;
    lastDropMs = now;
  }

  uint32_t sinceDropMs = flowStarted ? (now - lastDropMs) : 0;
  float medianUs = medianIntervalUs(s);

  if (!flowStarted) {
    stateName = "waiting";
    dropsPerMin = 0.0f;
  } else if (sinceDropMs >= NO_FLOW_MS) {
    stateName = "no_flow";
    dropsPerMin = 0.0f;
    // Drop the stale intervals so the first drops after a stop are not
    // averaged with the long gap.
    noInterrupts();
    isrIntervalCount = 0;
    isrIntervalHead = 0;
    isrHaveDrop = false;
    interrupts();
  } else if (medianUs > 0.0f) {
    dropsPerMin = 60000000.0f / medianUs;
    if (dropsPerMin < LOW_DPM) stateName = "slow";
    else if (dropsPerMin > HIGH_DPM) stateName = "fast";
    else stateName = "flowing";
  } else {
    stateName = "flowing";
    dropsPerMin = 0.0f;
  }
  mlPerHour = dropsPerMin * 60.0f / DROPS_PER_ML;

  if (strcmp(stateName, publishedState) != 0) {
    if (publishedState[0] != '\0') {
      if (isAlarm(stateName)) {
        alarmAcked = false;
        publishEvent("alarm", stateName);
      } else if (isAlarm(publishedState)) {
        alarmAcked = false;
        publishEvent("clear", stateName);
      }
    }
    publishedState = stateName;
  }

  bool wantBuzz = isAlarm(stateName) && !alarmAcked;
  if (wantBuzz) {
    // 200 ms on, 800 ms off
    setBuzzer((now % 1000) < 200);
  } else if (buzzerOn) {
    setBuzzer(false);
  }
}

void drawScreen() {
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(1);
  display.setCursor(0, 0);
  display.print("IV drip  ");
  display.print(stateName);
  display.setTextSize(2);
  display.setCursor(0, 16);
  display.print(dropsPerMin, 1);
  display.setTextSize(1);
  display.print(" /min");
  display.setCursor(0, 38);
  display.print(mlPerHour, 1);
  display.print(" mL/h  n=");
  display.print(totalDrops);
  display.setCursor(0, 54);
  display.print(mqtt.connected() ? "MQTT TLS" : "MQTT down");
  if (alarmAcked && isAlarm(stateName)) display.print("  ACK");
  display.display();
}

void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  uint32_t now = millis();
  if (!firstWifiTry && (now - lastWifiAttemptMs) < WIFI_RETRY_MS) return;
  firstWifiTry = false;
  lastWifiAttemptMs = now;
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASS);
}

void ensureMqtt() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) return;
  uint32_t now = millis();
  if (!firstMqttTry && (now - lastMqttAttemptMs) < MQTT_RETRY_MS) return;
  firstMqttTry = false;
  lastMqttAttemptMs = now;

  char will[96];
  snprintf(will, sizeof(will), "{\"device_id\":\"%s\",\"status\":\"offline\"}", DEVICE_ID);
  if (mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS, topicStatus, 1, true, will)) {
    publishStatus("online");
    Serial.println("MQTT connected");
  } else {
    Serial.printf("MQTT failed, rc=%d\n", mqtt.state());
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_DROP, INPUT_PULLUP);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  setBuzzer(false);

  Wire.begin(PIN_SDA, PIN_SCL);
  if (!display.begin(SSD1306_SWITCHCAPVCC, 0x3C)) {
    Serial.println("SSD1306 not found at 0x3C");
  }
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println("IV drip monitor");
  display.println("educational only");
  display.display();

  snprintf(topicTelemetry, sizeof(topicTelemetry), "telemed/drip/%s/telemetry", DEVICE_ID);
  snprintf(topicEvent, sizeof(topicEvent), "telemed/drip/%s/event", DEVICE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "telemed/drip/%s/status", DEVICE_ID);

  attachInterrupt(digitalPinToInterrupt(PIN_DROP), onDropEdge, CHANGE);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  tlsClient.setCACert(MQTT_CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(30);
}

void loop() {
  ensureWifi();
  ensureMqtt();
  if (mqtt.connected()) mqtt.loop();

  uint32_t now = millis();
  handleButton(now);
  updateRate(now);

  if (now - lastTelemetryMs >= TELEMETRY_MS) {
    lastTelemetryMs = now;
    publishTelemetry();
  }
  if (now - lastDisplayMs >= DISPLAY_MS) {
    lastDisplayMs = now;
    drawScreen();
  }
}
