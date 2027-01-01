// UNO R4 WiFi tank / bin fill-level node
// HC-SR04 distance -> fill %, SSD1306 OLED, on-board 12x8 LED matrix "tank" bar,
// MQTT over TLS (custom CA) with LWT and a retained remote-config topic.
// Libraries: WiFiS3 + Arduino_LED_Matrix (UNO R4 core), ArduinoMqttClient,
//            ArduinoJson 7.x, Adafruit GFX, Adafruit SSD1306.
#include <WiFiS3.h>
#include <ArduinoMqttClient.h>
#include <ArduinoJson.h>
#include "Arduino_LED_Matrix.h"
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "arduino_secrets.h"   // copy arduino_secrets.h.example -> arduino_secrets.h (git-ignored)

constexpr uint8_t TRIG_PIN = 9;
constexpr uint8_t ECHO_PIN = 10;
constexpr unsigned long MEASURE_MS = 2000;
constexpr unsigned long PUBLISH_MS = 10000;
constexpr unsigned long BLINK_MS   = 500;
constexpr float HYST_PCT = 3.0f;           // alarm hysteresis in % points

WiFiSSLClient net;
MqttClient mqtt(net);
ArduinoLEDMatrix matrix;
Adafruit_SSD1306 display(128, 64, &Wire, -1);
bool oledOk = false;

String topicState, topicStatus, topicConfig;

struct Config {
  float emptyCm = 120.0f;  // sensor -> surface distance when the tank is EMPTY
  float fullCm  = 20.0f;   // sensor -> surface distance when the tank is FULL
  float lowPct  = 20.0f;
  float highPct = 90.0f;
};
Config cfg;

float distCm = NAN, levelPct = NAN;
bool alarmLow = false, alarmHigh = false, blinkOn = true;
unsigned long lastMeasure = 0, lastPublish = 0, lastBlink = 0, lastMqttTry = 0;
uint8_t frame[8][12];

// ---------- sensing ----------
float pingCm() {
  digitalWrite(TRIG_PIN, LOW);  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long us = pulseIn(ECHO_PIN, HIGH, 30000UL);   // ~5 m max round trip
  if (us == 0) return NAN;
  float cm = us * 0.0343f / 2.0f;                         // speed of sound ~343 m/s @ 20 C
  if (cm < 2.0f || cm > 400.0f) return NAN;
  return cm;
}

float medianCm() {
  float v[7];
  int n = 0;
  for (int i = 0; i < 7; i++) {
    float c = pingCm();
    if (!isnan(c)) v[n++] = c;
    delay(60);                                            // let echoes die out
  }
  if (n < 3) return NAN;
  for (int i = 1; i < n; i++) {                           // insertion sort
    float k = v[i]; int j = i - 1;
    while (j >= 0 && v[j] > k) { v[j + 1] = v[j]; j--; }
    v[j + 1] = k;
  }
  return v[n / 2];
}

void updateLevel() {
  distCm = medianCm();
  if (isnan(distCm)) { levelPct = NAN; return; }
  float pct = (cfg.emptyCm - distCm) * 100.0f / (cfg.emptyCm - cfg.fullCm);
  levelPct = constrain(pct, 0.0f, 100.0f);
  if (!alarmLow && levelPct < cfg.lowPct) alarmLow = true;
  else if (alarmLow && levelPct > cfg.lowPct + HYST_PCT) alarmLow = false;
  if (!alarmHigh && levelPct > cfg.highPct) alarmHigh = true;
  else if (alarmHigh && levelPct < cfg.highPct - HYST_PCT) alarmHigh = false;
}

// ---------- displays ----------
void drawMatrix() {
  memset(frame, 0, sizeof(frame));
  for (int r = 0; r < 8; r++) { frame[r][0] = 1; frame[r][11] = 1; }   // tank walls
  if (isnan(levelPct)) {                                               // blinking X = no echo
    for (int i = 0; i < 8; i++) { frame[i][2 + i] = blinkOn; frame[i][9 - i] = blinkOn; }
  } else {
    int rows = (int)lroundf(levelPct * 8.0f / 100.0f);
    bool showFill = !(alarmLow || alarmHigh) || blinkOn;               // blink fill on alarm
    for (int i = 0; i < rows && showFill; i++)
      for (int c = 1; c < 11; c++) frame[7 - i][c] = 1;
  }
  matrix.renderBitmap(frame, 8, 12);
}

void drawOled() {
  if (!oledOk) return;
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(1);
  display.setCursor(0, 0);
  display.print(SECRET_TANK_ID);
  display.print(mqtt.connected() ? "  MQTT ok" : "  MQTT --");
  display.setTextSize(3);
  display.setCursor(0, 14);
  if (isnan(levelPct)) display.print("--");
  else { display.print((int)lroundf(levelPct)); display.print('%'); }
  display.setTextSize(1);
  display.setCursor(0, 46);
  display.print("dist ");
  if (isnan(distCm)) display.print("--"); else display.print(distCm, 1);
  display.print(" cm");
  display.setCursor(0, 56);
  if (alarmLow) display.print("LOW ");
  if (alarmHigh) display.print("HIGH");
  if (!alarmLow && !alarmHigh) display.print("OK");
  display.display();
}

// ---------- network ----------
void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("WiFi connecting");
  WiFi.disconnect();
  WiFi.begin(SECRET_SSID, SECRET_PASS);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) { delay(500); Serial.print('.'); }
  Serial.println(WiFi.status() == WL_CONNECTED ? " ok" : " failed");
}

void onMqttMessage(int size) {
  String topic = mqtt.messageTopic();
  char buf[256];
  int n = 0;
  while (mqtt.available() && n < (int)sizeof(buf) - 1) buf[n++] = (char)mqtt.read();
  buf[n] = '\0';
  while (mqtt.available()) mqtt.read();                   // drop oversize tail
  if (topic != topicConfig) return;

  JsonDocument doc;
  if (deserializeJson(doc, buf)) { Serial.println("config: bad JSON"); return; }
  Config c = cfg;
  c.emptyCm = doc["empty_cm"] | c.emptyCm;
  c.fullCm  = doc["full_cm"]  | c.fullCm;
  c.lowPct  = doc["low_pct"]  | c.lowPct;
  c.highPct = doc["high_pct"] | c.highPct;
  bool ok = c.fullCm >= 2.0f && c.emptyCm <= 400.0f && c.emptyCm > c.fullCm + 5.0f &&
            c.lowPct >= 0.0f && c.highPct <= 100.0f && c.lowPct < c.highPct;
  if (!ok) { Serial.println("config: rejected (out of range)"); return; }
  cfg = c;
  Serial.print("config: empty="); Serial.print(cfg.emptyCm);
  Serial.print(" full="); Serial.print(cfg.fullCm);
  Serial.print(" low="); Serial.print(cfg.lowPct);
  Serial.print(" high="); Serial.println(cfg.highPct);
}

bool mqttConnect() {
  mqtt.setId(SECRET_MQTT_CLIENT_ID);
  mqtt.setUsernamePassword(SECRET_MQTT_USER, SECRET_MQTT_PASS);
  mqtt.setKeepAliveInterval(30 * 1000L);
  mqtt.beginWill(topicStatus, true, 1);                    // retained "offline" LWT
  mqtt.print("offline");
  mqtt.endWill();
  Serial.print("MQTT connecting to "); Serial.println(SECRET_MQTT_HOST);
  if (!mqtt.connect(SECRET_MQTT_HOST, SECRET_MQTT_PORT)) {
    Serial.print("MQTT failed, error "); Serial.println(mqtt.connectError());
    return false;
  }
  mqtt.subscribe(topicConfig, 1);                          // retained config arrives right away
  mqtt.beginMessage(topicStatus, true, 1);
  mqtt.print("online");
  mqtt.endMessage();
  Serial.println("MQTT connected");
  return true;
}

void publishState() {
  JsonDocument doc;
  doc["valid"] = isnan(levelPct) ? 0 : 1;
  if (!isnan(levelPct)) {
    doc["distance_cm"] = roundf(distCm * 10.0f) / 10.0f;
    doc["level_pct"]   = roundf(levelPct * 10.0f) / 10.0f;
  }
  doc["alarm_low"]  = alarmLow ? 1 : 0;
  doc["alarm_high"] = alarmHigh ? 1 : 0;
  doc["empty_cm"]   = cfg.emptyCm;
  doc["full_cm"]    = cfg.fullCm;
  doc["rssi"]       = WiFi.RSSI();
  doc["uptime_s"]   = millis() / 1000UL;
  char out[256];
  size_t n = serializeJson(doc, out, sizeof(out));
  mqtt.beginMessage(topicState, false, 0);
  mqtt.write((const uint8_t*)out, n);
  mqtt.endMessage();
  Serial.println(out);
}

void setup() {
  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && millis() - t0 < 3000) {}
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  digitalWrite(TRIG_PIN, LOW);
  matrix.begin();
  oledOk = display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (!oledOk) Serial.println("SSD1306 not found at 0x3C (continuing without OLED)");

  topicState  = String("tanks/") + SECRET_TANK_ID + "/state";
  topicStatus = String("tanks/") + SECRET_TANK_ID + "/status";
  topicConfig = String("tanks/") + SECRET_TANK_ID + "/config";

  if (WiFi.status() == WL_NO_MODULE) { Serial.println("WiFi module not found"); while (true) delay(1000); }
  Serial.print("WiFi module firmware "); Serial.println(WiFi.firmwareVersion());
  net.setCACert(SECRET_CA_CERT);                           // trust only your private CA
  mqtt.onMessage(onMqttMessage);
  ensureWifi();
}

void loop() {
  unsigned long now = millis();
  ensureWifi();
  if (WiFi.status() == WL_CONNECTED && !mqtt.connected() && now - lastMqttTry > 5000) {
    lastMqttTry = now;
    mqttConnect();
  }
  if (mqtt.connected()) mqtt.poll();

  if (now - lastMeasure >= MEASURE_MS) {
    lastMeasure = now;
    bool prevLow = alarmLow, prevHigh = alarmHigh;
    updateLevel();
    drawOled();
    if ((prevLow != alarmLow || prevHigh != alarmHigh) && mqtt.connected()) {
      publishState();                                      // push alarm edges immediately
      lastPublish = now;
    }
  }
  if (mqtt.connected() && now - lastPublish >= PUBLISH_MS) {
    lastPublish = now;
    publishState();
  }
  if (now - lastBlink >= BLINK_MS) {
    lastBlink = now;
    blinkOn = !blinkOn;
    drawMatrix();
  }
}
