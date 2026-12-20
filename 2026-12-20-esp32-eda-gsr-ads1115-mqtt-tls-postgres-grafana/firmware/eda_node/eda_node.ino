// ESP32 + ADS1115 electrodermal activity (EDA/GSR) node -> MQTT over TLS
// Libraries: Adafruit ADS1X15, PubSubClient, ArduinoJson (v7), ESP32 Arduino core 3.x
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Adafruit_ADS1X15.h>
#include <ArduinoJson.h>
#include <time.h>
#include "secrets.h"

constexpr float    R_REF = 470000.0f;   // fixed resistor to GND (ohms)
constexpr float    R_SERIES = 10000.0f; // protective series resistor in electrode line (ohms)
constexpr uint8_t  SAMPLES_PER_REPORT = 8;
constexpr uint32_t SAMPLE_INTERVAL_MS = 125; // 8 Hz -> 1 report per second

Adafruit_ADS1115 ads;
WiFiClientSecure tls;
PubSubClient mqtt(tls);

String topic = String("eda/") + DEVICE_ID + "/telemetry";
float acc[SAMPLES_PER_REPORT];
uint8_t n = 0;
uint32_t lastSample = 0, lastMqttTry = 0;

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print('.'); }
  Serial.printf("\nWiFi OK %s\n", WiFi.localIP().toString().c_str());
}

void syncTime() {
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  while (time(nullptr) < 1700000000) { delay(300); }
}

void ensureMqtt() {
  if (mqtt.connected()) return;
  if (millis() - lastMqttTry < 5000) return;
  lastMqttTry = millis();
  if (mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS)) Serial.println("MQTT connected");
  else Serial.printf("MQTT failed rc=%d\n", mqtt.state());
}

// Returns skin conductance in microsiemens, or NAN if electrodes are open/shorted.
float readConductanceUs() {
  float vout = ads.computeVolts(ads.readADC_SingleEnded(0)); // across R_REF
  float vref = ads.computeVolts(ads.readADC_SingleEnded(1)); // 3.3 V rail
  if (vout < 0.003f || vref < 2.5f || vout >= vref - 0.001f) return NAN;
  float rTotal = R_REF * (vref - vout) / vout;
  float rSkin = rTotal - R_SERIES;
  if (rSkin < 1000.0f) return NAN;
  return 1e6f / rSkin;
}

void setup() {
  Serial.begin(115200);
  Wire.begin(21, 22);
  if (!ads.begin(0x48)) { Serial.println("ADS1115 not found"); while (true) delay(1000); }
  ads.setGain(GAIN_ONE); // +/-4.096 V
  ads.setDataRate(RATE_ADS1115_128SPS);
  connectWifi();
  syncTime();
  tls.setCACert(MQTT_CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();
  ensureMqtt();
  mqtt.loop();
  if (millis() - lastSample < SAMPLE_INTERVAL_MS) return;
  lastSample = millis();
  float g = readConductanceUs();
  if (!isnan(g)) acc[n++] = g;
  if (n < SAMPLES_PER_REPORT) return;
  float sum = 0, mn = acc[0], mx = acc[0];
  for (uint8_t i = 0; i < n; i++) { sum += acc[i]; mn = min(mn, acc[i]); mx = max(mx, acc[i]); }
  JsonDocument doc;
  doc["device"] = DEVICE_ID;
  doc["ts"] = (uint32_t)time(nullptr);
  doc["scl_us"] = sum / n;
  doc["min_us"] = mn;
  doc["max_us"] = mx;
  doc["n"] = n;
  doc["rssi"] = WiFi.RSSI();
  char buf[256];
  size_t len = serializeJson(doc, buf, sizeof(buf));
  if (mqtt.connected()) mqtt.publish(topic.c_str(), (const uint8_t*)buf, len, false);
  Serial.println(buf);
  n = 0;
}
