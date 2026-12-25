// ESP32 + BME280: deep sleep, MQTT over TLS, HTTPS OTA via manifest
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <HTTPClient.h>
#include <HTTPUpdate.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <Adafruit_BME280.h>
#include "secrets.h"

#define FW_VERSION 1            // bump BEFORE exporting each OTA binary
#define HAS_VBAT_DIVIDER 0      // set to 1 if the 100k/100k divider is on GPIO34

constexpr uint32_t SLEEP_SECONDS   = 300;   // use 30 while testing
constexpr uint32_t MAX_BACKOFF_S   = 3600;
constexpr uint32_t OTA_EVERY_BOOTS = 12;    // ~hourly at 5-min wakes
constexpr uint32_t WIFI_TIMEOUT_MS = 10000;
constexpr int      VBAT_PIN        = 34;

RTC_DATA_ATTR uint32_t bootCount  = 0;      // survives deep sleep, resets on power loss
RTC_DATA_ATTR uint32_t failStreak = 0;

Adafruit_BME280 bme;
WiFiClientSecure tls;
PubSubClient mqtt(tls);

struct Reading { float t, h, p, vbat; };

uint32_t backoffSeconds() {
  uint32_t shift = failStreak > 4 ? 4 : failStreak;
  uint32_t s = SLEEP_SECONDS << shift;
  return s > MAX_BACKOFF_S ? MAX_BACKOFF_S : s;
}

[[noreturn]] void sleepFor(uint32_t seconds) {
  mqtt.disconnect();
  tls.stop();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  Serial.printf("Sleeping %lu s\n", (unsigned long)seconds);
  Serial.flush();
  esp_sleep_enable_timer_wakeup((uint64_t)seconds * 1000000ULL);
  esp_deep_sleep_start();
}

Reading readSensor() {
  Reading r{NAN, NAN, NAN, NAN};
  Wire.begin(21, 22);
  if (!bme.begin(0x76, &Wire) && !bme.begin(0x77, &Wire)) {
    Serial.println("BME280 not found (is it a BMP280?)");
  } else {
    // Forced mode: one measurement, then the sensor sleeps (~0.1 uA)
    bme.setSampling(Adafruit_BME280::MODE_FORCED,
                    Adafruit_BME280::SAMPLING_X1,   // temperature
                    Adafruit_BME280::SAMPLING_X1,   // pressure
                    Adafruit_BME280::SAMPLING_X1,   // humidity
                    Adafruit_BME280::FILTER_OFF);
    if (bme.takeForcedMeasurement()) {
      r.t = bme.readTemperature();
      r.h = bme.readHumidity();
      r.p = bme.readPressure() / 100.0F;
    }
  }
#if HAS_VBAT_DIVIDER
  r.vbat = analogReadMilliVolts(VBAT_PIN) * 2 / 1000.0f;
#endif
  return r;
}

bool connectWiFi() {
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(DEVICE_ID);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < WIFI_TIMEOUT_MS) delay(100);
  if (WiFi.status() != WL_CONNECTED) { Serial.println("Wi-Fi timeout"); return false; }
  Serial.printf("Wi-Fi OK, IP %s, RSSI %d\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
  return true;
}

bool publishReading(const Reading& r) {
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
  mqtt.setSocketTimeout(5);
  if (!mqtt.connect(DEVICE_ID, DEVICE_ID, MQTT_PASS)) {
    Serial.printf("MQTT connect failed, state=%d\n", mqtt.state());
    return false;
  }
  JsonDocument doc;
  if (!isnan(r.t))    doc["temp_c"]       = roundf(r.t * 100) / 100;
  if (!isnan(r.h))    doc["humidity_pct"] = roundf(r.h * 10) / 10;
  if (!isnan(r.p))    doc["pressure_hpa"] = roundf(r.p * 10) / 10;
  if (!isnan(r.vbat)) doc["vbat_v"]       = roundf(r.vbat * 100) / 100;
  doc["rssi_dbm"] = WiFi.RSSI();
  doc["boot"]     = bootCount;
  doc["fw"]       = FW_VERSION;

  char payload[256];
  size_t n = serializeJson(doc, payload, sizeof(payload));
  String topic = String("sensors/") + DEVICE_ID + "/env";
  bool ok = mqtt.publish(topic.c_str(), (const uint8_t*)payload, n, false);
  Serial.printf("Publish %s: %s\n", ok ? "OK" : "FAILED", payload);
  mqtt.loop();
  delay(100);                 // let the TLS record flush before closing
  mqtt.disconnect();
  tls.stop();
  return ok;
}

void checkForUpdate() {
  HTTPClient http;
  http.setTimeout(8000);
  if (!http.begin(tls, OTA_MANIFEST_URL)) return;
  int code = http.GET();
  if (code != HTTP_CODE_OK) {
    Serial.printf("Manifest HTTP %d\n", code);
    http.end();
    return;
  }
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, http.getString());
  http.end();
  if (err) { Serial.printf("Manifest JSON error: %s\n", err.c_str()); return; }

  int remote = doc["version"] | 0;
  String url = doc["url"] | "";
  if (remote <= FW_VERSION || !url.startsWith("https://")) {
    Serial.printf("Firmware current (v%d, server v%d)\n", FW_VERSION, remote);
    return;
  }
  Serial.printf("OTA v%d -> v%d from %s\n", FW_VERSION, remote, url.c_str());
  httpUpdate.rebootOnUpdate(true);
  t_httpUpdate_return res = httpUpdate.update(tls, url);   // same CA-pinned TLS client
  if (res == HTTP_UPDATE_FAILED) {
    Serial.printf("OTA failed (%d): %s\n", httpUpdate.getLastError(),
                  httpUpdate.getLastErrorString().c_str());
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  ++bootCount;
  Serial.printf("\nBoot #%lu, fw v%d, wake cause %d\n",
                (unsigned long)bootCount, FW_VERSION, (int)esp_sleep_get_wakeup_cause());

  Reading r = readSensor();           // read before Wi-Fi: less self-heating, less radio time

  if (!connectWiFi()) {
    failStreak++;
    sleepFor(backoffSeconds());
  }

  tls.setCACert(CA_CERT);             // verify server cert against the lab CA
  tls.setHandshakeTimeout(10);

  bool ok = publishReading(r);
  failStreak = ok ? 0 : failStreak + 1;

  if (bootCount == 1 || bootCount % OTA_EVERY_BOOTS == 0) checkForUpdate();

  sleepFor(ok ? SLEEP_SECONDS : backoffSeconds());
}

void loop() {}   // never reached
