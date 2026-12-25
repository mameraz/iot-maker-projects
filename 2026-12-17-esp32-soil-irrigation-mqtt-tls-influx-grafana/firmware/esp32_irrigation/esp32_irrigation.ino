// ESP32 soil-moisture irrigation controller
// MQTT over TLS (PubSubClient + WiFiClientSecure), retained remote config, safety interlocks.
// Board: ESP32 Dev Module (Arduino-ESP32 core 3.x)
// Libraries: PubSubClient 2.8 (Nick O'Leary), ArduinoJson 7.x (Benoit Blanchon)
// Not tested on hardware.

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <time.h>
#include "secrets.h"

// ---------- Pins ----------
constexpr int PIN_SOIL     = 34;  // capacitive sensor AOUT (ADC1, works while Wi-Fi is on)
constexpr int PIN_SOIL_PWR = 25;  // powers the sensor only while sampling
constexpr int PIN_PUMP     = 26;  // MOSFET gate (via 220 ohm, 100k pull-down), HIGH = pump on
constexpr int PIN_TANK     = 27;  // float switch to GND; closed (LOW) = water in the reservoir
constexpr int PIN_LED      = 2;   // on-board LED mirrors the pump

constexpr uint32_t SAMPLE_MS    = 30000;  // telemetry + auto decision period
constexpr uint32_t RECONNECT_MS = 5000;
constexpr int PUMP_MAX_PULSE_S  = 30;     // hard ceiling for any single run

// ---------- Config (persisted in NVS, updated from the retained config topic) ----------
struct Config {
  int  dry       = 2900;  // raw ADC reading in dry air  -> 0 %
  int  wet       = 1250;  // raw ADC reading in water    -> 100 %
  int  low       = 35;    // auto-water below this moisture %
  int  pulseS    = 5;     // seconds per auto pulse
  int  soakS     = 600;   // wait after watering before the next auto pulse
  int  maxDailyS = 120;   // daily pump budget in seconds
  bool autoMode  = true;
} cfg;

WiFiClientSecure net;
PubSubClient mqtt(net);
Preferences prefs;

String tTele, tEvent, tStatus, tCmd, tCfg;

bool     pumpOn = false, everWatered = false;
uint32_t pumpStartMs = 0, pumpDurMs = 0, lastWaterMs = 0;
uint32_t lastSampleMs = 0, lastReconnectMs = 0;
uint32_t pumpMsToday = 0;
int      today = -1;
int      lastRaw = 0;
float    lastMoisture = 0;
bool     sensorOk = false;

// ---------- Helpers ----------
void clampConfig() {
  cfg.dry       = constrain(cfg.dry, 0, 4095);
  cfg.wet       = constrain(cfg.wet, 0, 4095);
  cfg.low       = constrain(cfg.low, 5, 90);
  cfg.pulseS    = constrain(cfg.pulseS, 1, PUMP_MAX_PULSE_S);
  cfg.soakS     = constrain(cfg.soakS, 60, 86400);
  cfg.maxDailyS = constrain(cfg.maxDailyS, 0, 600);
}

void loadConfig() {
  prefs.begin("irr", true);
  cfg.dry       = prefs.getInt("dry", cfg.dry);
  cfg.wet       = prefs.getInt("wet", cfg.wet);
  cfg.low       = prefs.getInt("low", cfg.low);
  cfg.pulseS    = prefs.getInt("pulse", cfg.pulseS);
  cfg.soakS     = prefs.getInt("soak", cfg.soakS);
  cfg.maxDailyS = prefs.getInt("maxday", cfg.maxDailyS);
  cfg.autoMode  = prefs.getBool("auto", cfg.autoMode);
  prefs.end();
  clampConfig();
}

void saveConfig() {
  prefs.begin("irr", false);
  prefs.putInt("dry", cfg.dry);
  prefs.putInt("wet", cfg.wet);
  prefs.putInt("low", cfg.low);
  prefs.putInt("pulse", cfg.pulseS);
  prefs.putInt("soak", cfg.soakS);
  prefs.putInt("maxday", cfg.maxDailyS);
  prefs.putBool("auto", cfg.autoMode);
  prefs.end();
}

bool tankOk() { return digitalRead(PIN_TANK) == LOW; }

void publishEvent(const char* event, const char* reason, float seconds) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["event"] = event;
  doc["reason"] = reason;
  doc["seconds"] = seconds;
  char buf[160];
  size_t n = serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(tEvent.c_str(), (const uint8_t*)buf, n, false);
  Serial.printf("event %s (%s) %.1fs\n", event, reason, seconds);
}

void readSoil() {
  digitalWrite(PIN_SOIL_PWR, HIGH);
  delay(150);                       // let the sensor's oscillator settle
  uint32_t sum = 0;
  for (int i = 0; i < 16; i++) { sum += analogRead(PIN_SOIL); delay(5); }
  digitalWrite(PIN_SOIL_PWR, LOW);
  lastRaw = sum / 16;

  // Disconnected or shorted sensor reads near the rails.
  sensorOk = (lastRaw > 200 && lastRaw < 3900 && cfg.dry != cfg.wet);
  if (sensorOk) {
    float pct = (float)(cfg.dry - lastRaw) * 100.0f / (float)(cfg.dry - cfg.wet);
    lastMoisture = constrain(pct, 0.0f, 100.0f);
  }
}

void startPump(int seconds, const char* reason) {
  if (pumpOn) return;
  if (!tankOk())  { publishEvent("blocked", "tank_empty", 0); return; }
  int32_t remainingMs = (int32_t)cfg.maxDailyS * 1000 - (int32_t)pumpMsToday;
  if (remainingMs <= 0) { publishEvent("blocked", "daily_cap", 0); return; }
  seconds = constrain(seconds, 1, PUMP_MAX_PULSE_S);
  pumpDurMs = min((uint32_t)seconds * 1000UL, (uint32_t)remainingMs);
  pumpStartMs = millis();
  pumpOn = true;
  digitalWrite(PIN_PUMP, HIGH);
  digitalWrite(PIN_LED, HIGH);
  publishEvent("water_start", reason, pumpDurMs / 1000.0f);
}

void stopPump(const char* reason) {
  if (!pumpOn) return;
  digitalWrite(PIN_PUMP, LOW);
  digitalWrite(PIN_LED, LOW);
  uint32_t ran = millis() - pumpStartMs;
  pumpOn = false;
  pumpMsToday += ran;
  lastWaterMs = millis();
  everWatered = true;
  publishEvent("water_stop", reason, ran / 1000.0f);
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["raw"] = lastRaw;
  doc["sensor_ok"] = sensorOk ? 1 : 0;
  if (sensorOk) doc["moisture"] = serialized(String(lastMoisture, 1));
  doc["low"] = cfg.low;
  doc["tank_ok"] = tankOk() ? 1 : 0;
  doc["pump"] = pumpOn ? 1 : 0;
  doc["pump_s_today"] = serialized(String(pumpMsToday / 1000.0f, 1));
  doc["auto"] = cfg.autoMode ? 1 : 0;
  doc["rssi"] = WiFi.RSSI();
  doc["uptime_s"] = millis() / 1000;
  char buf[256];
  size_t n = serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(tTele.c_str(), (const uint8_t*)buf, n, false);
}

void rollDay() {
  struct tm t;
  if (!getLocalTime(&t, 0)) return;        // no NTP yet: keep counting
  if (today != t.tm_yday) {
    if (today != -1) pumpMsToday = 0;     // local midnight: new budget
    today = t.tm_yday;
  }
}

// ---------- MQTT ----------
void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument doc;                        // ArduinoJson 7 copies the input, so the
  if (deserializeJson(doc, payload, len)) {// PubSubClient buffer can be reused below
    Serial.println("bad JSON ignored");
    return;
  }
  if (tCfg == topic) {
    cfg.dry       = doc["dry"]         | cfg.dry;
    cfg.wet       = doc["wet"]         | cfg.wet;
    cfg.low       = doc["low"]         | cfg.low;
    cfg.pulseS    = doc["pulse_s"]     | cfg.pulseS;
    cfg.soakS     = doc["soak_s"]      | cfg.soakS;
    cfg.maxDailyS = doc["max_daily_s"] | cfg.maxDailyS;
    cfg.autoMode  = doc["auto"]        | cfg.autoMode;
    clampConfig();
    saveConfig();
    publishEvent("config_applied", "remote", 0);
  } else if (tCmd == topic) {
    const char* cmd = doc["cmd"] | "";
    if (strcmp(cmd, "water") == 0) {
      startPump(doc["seconds"] | cfg.pulseS, "manual");
    } else if (strcmp(cmd, "stop") == 0) {
      stopPump("manual");
    }
  }
}

void connectMqtt() {
  if (WiFi.status() != WL_CONNECTED) return;
  Serial.print("MQTT connect... ");
  // LWT: broker publishes retained "offline" if we drop off.
  if (mqtt.connect(SECRET_MQTT_USER, SECRET_MQTT_USER, SECRET_MQTT_PASS,
                   tStatus.c_str(), 1, true, "offline")) {
    Serial.println("ok");
    mqtt.publish(tStatus.c_str(), "online", true);
    mqtt.subscribe(tCfg.c_str(), 1);
    mqtt.subscribe(tCmd.c_str(), 1);
  } else {
    Serial.printf("failed, state=%d\n", mqtt.state());
  }
}

// ---------- Setup / loop ----------
void setup() {
  pinMode(PIN_PUMP, OUTPUT);
  digitalWrite(PIN_PUMP, LOW);             // pump off before anything else
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_SOIL_PWR, OUTPUT);
  digitalWrite(PIN_SOIL_PWR, LOW);
  pinMode(PIN_TANK, INPUT_PULLUP);
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_SOIL, ADC_11db);

  Serial.begin(115200);
  loadConfig();

  String base = String("garden/") + SECRET_MQTT_USER;
  tTele = base + "/telemetry";
  tEvent = base + "/event";
  tStatus = base + "/status";
  tCmd = base + "/cmd";
  tCfg = base + "/config";

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(SECRET_WIFI_SSID, SECRET_WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(500);
  Serial.printf("Wi-Fi %s %s\n", WiFi.status() == WL_CONNECTED ? "up" : "not yet up",
                WiFi.localIP().toString().c_str());

  configTzTime(SECRET_TZ, "pool.ntp.org", "time.nist.gov");

  net.setCACert(SECRET_CA_CERT);           // verify the broker against the lab CA
  mqtt.setServer(SECRET_MQTT_HOST, SECRET_MQTT_PORT);
  mqtt.setCallback(onMessage);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(30);
  mqtt.setSocketTimeout(5);
}

void loop() {
  uint32_t now = millis();

  // Safety first: the pump always stops on time or when the reservoir runs dry.
  if (pumpOn && now - pumpStartMs >= pumpDurMs) stopPump("done");
  if (pumpOn && !tankOk()) stopPump("tank_empty");

  // Never block in a reconnect while the pump runs.
  if (!mqtt.connected() && !pumpOn && now - lastReconnectMs >= RECONNECT_MS) {
    lastReconnectMs = now;
    connectMqtt();
  }
  mqtt.loop();

  if (now - lastSampleMs >= SAMPLE_MS || lastSampleMs == 0) {
    lastSampleMs = now;
    rollDay();
    if (!pumpOn) readSoil();               // don't sample mid-pulse (water front distorts it)

    bool soaked = !everWatered || (now - lastWaterMs >= (uint32_t)cfg.soakS * 1000UL);
    if (cfg.autoMode && sensorOk && !pumpOn && soaked && lastMoisture < cfg.low) {
      startPump(cfg.pulseS, "auto");
    }
    publishTelemetry();
    Serial.printf("raw=%d moist=%.1f%% tank=%d pump=%d today=%.1fs\n", lastRaw, lastMoisture,
                  tankOk(), pumpOn, pumpMsToday / 1000.0f);
  }
}
