// ESP32 + Sensirion SCD41 CO2 node -> MQTT over TLS (port 8883, user/pass, pinned private CA)
// Board: ESP32 Dev Module (arduino-esp32 core 3.x)
// Libraries: PubSubClient (Nick O'Leary) 2.8+, "Sensirion I2C SCD4x" 1.x
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <SensirionI2cScd4x.h>
#include "secrets.h"

const char* DEVICE_ID = "esp32-air-01";      // must match the Mosquitto user and ACL
const int LED_GREEN = 25, LED_YELLOW = 26, LED_RED = 27;
const uint16_t CO2_WARN = 800, CO2_ALARM = 1200;   // ppm
const unsigned long PUBLISH_MS = 30000;

WiFiClientSecure tls;
PubSubClient mqtt(tls);
SensirionI2cScd4x scd4x;

char topicState[64], topicStatus[64];
unsigned long lastPoll = 0, lastPublish = 0;

void check(int16_t err, const char* what) {
  if (err == 0) return;
  char msg[64];
  errorToString(err, msg, sizeof(msg));
  Serial.printf("SCD41 %s failed: %s\n", what, msg);
}

void setLeds(uint16_t co2) {
  digitalWrite(LED_GREEN,  co2 < CO2_WARN);
  digitalWrite(LED_YELLOW, co2 >= CO2_WARN && co2 < CO2_ALARM);
  digitalWrite(LED_RED,    co2 >= CO2_ALARM);
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.mode(WIFI_STA);
  WiFi.begin(SECRET_SSID, SECRET_PASS);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print('.');
    if (millis() - t0 > 30000) ESP.restart();
  }
  Serial.printf("\nWi-Fi OK, IP %s\n", WiFi.localIP().toString().c_str());
}

void connectMqtt() {
  while (!mqtt.connected()) {
    connectWiFi();
    Serial.print("MQTT TLS... ");
    // Last Will: broker publishes retained "offline" if we drop off
    if (mqtt.connect(DEVICE_ID, SECRET_MQTT_USER, SECRET_MQTT_PASS,
                     topicStatus, 1, true, "offline")) {
      mqtt.publish(topicStatus, "online", true);
      Serial.println("connected");
    } else {
      Serial.printf("failed, rc=%d (TLS or auth problem?)\n", mqtt.state());
      delay(5000);
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_GREEN, OUTPUT); pinMode(LED_YELLOW, OUTPUT); pinMode(LED_RED, OUTPUT);

  Wire.begin(21, 22);                        // SDA, SCL
  scd4x.begin(Wire, SCD41_I2C_ADDR_62);
  delay(30);
  check(scd4x.wakeUp(), "wakeUp");
  check(scd4x.stopPeriodicMeasurement(), "stopPeriodicMeasurement");
  check(scd4x.reinit(), "reinit");
  check(scd4x.startPeriodicMeasurement(), "startPeriodicMeasurement");  // new value every 5 s

  snprintf(topicState,  sizeof(topicState),  "air/%s/state",  DEVICE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "air/%s/status", DEVICE_ID);

  tls.setCACert(SECRET_CA_CERT);             // trust only our private CA
  mqtt.setServer(SECRET_MQTT_HOST, SECRET_MQTT_PORT);
  mqtt.setKeepAlive(30);
  mqtt.setBufferSize(512);
  connectMqtt();
}

void loop() {
  if (!mqtt.connected()) connectMqtt();
  mqtt.loop();

  if (millis() - lastPoll < 5000) return;
  lastPoll = millis();

  bool ready = false;
  if (scd4x.getDataReadyStatus(ready) != 0 || !ready) return;

  uint16_t co2 = 0;
  float tempC = 0, rh = 0;
  int16_t err = scd4x.readMeasurement(co2, tempC, rh);
  if (err != 0 || co2 == 0) { check(err, "readMeasurement"); return; }
  setLeds(co2);

  if (lastPublish != 0 && millis() - lastPublish < PUBLISH_MS) return;
  lastPublish = millis();

  char payload[160];
  snprintf(payload, sizeof(payload),
           "{\"device\":\"%s\",\"co2\":%u,\"temp_c\":%.2f,\"rh\":%.1f,\"rssi\":%d}",
           DEVICE_ID, (unsigned)co2, tempC, rh, (int)WiFi.RSSI());
  bool ok = mqtt.publish(topicState, payload);
  Serial.printf("%s %s\n", ok ? "sent" : "NOT sent", payload);
}
