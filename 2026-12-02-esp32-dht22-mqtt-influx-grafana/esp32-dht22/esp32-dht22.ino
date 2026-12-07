#include <WiFi.h>
#include <PubSubClient.h>
#include <DHT.h>
#include "secrets.h"

#define DHT_PIN   4
#define DHT_TYPE  DHT22
#define PUBLISH_INTERVAL_MS 10000UL

DHT dht(DHT_PIN, DHT_TYPE);
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

char topicTelemetry[64];
char topicStatus[64];
unsigned long lastPublish = 0;

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("WiFi: connecting to %s", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
    if (millis() - start > 20000) {
      Serial.println("\nWiFi: timeout, retrying");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
      start = millis();
    }
  }
  Serial.printf("\nWiFi: connected, IP %s\n", WiFi.localIP().toString().c_str());
}

void connectMQTT() {
  while (!mqtt.connected()) {
    connectWiFi();
    Serial.print("MQTT: connecting... ");
    if (mqtt.connect(DEVICE_ID, MQTT_USERNAME, MQTT_PASSWORD,
                     topicStatus, 0, true, "offline")) {
      Serial.println("ok");
      mqtt.publish(topicStatus, "online", true);
    } else {
      Serial.printf("failed, rc=%d, retry in 5 s\n", mqtt.state());
      delay(5000);
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);
  dht.begin();

  snprintf(topicTelemetry, sizeof(topicTelemetry), "sensors/%s/telemetry", DEVICE_ID);
  snprintf(topicStatus,    sizeof(topicStatus),    "sensors/%s/status",    DEVICE_ID);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(256);
  mqtt.setKeepAlive(30);

  connectWiFi();
}

void loop() {
  if (!mqtt.connected()) connectMQTT();
  mqtt.loop();

  unsigned long now = millis();
  if (now - lastPublish >= PUBLISH_INTERVAL_MS) {
    lastPublish = now;

    float h = dht.readHumidity();
    float t = dht.readTemperature();
    if (isnan(h) || isnan(t)) {
      Serial.println("DHT22: read failed (check wiring / pull-up)");
      return;
    }

    char payload[128];
    snprintf(payload, sizeof(payload),
             "{\"temperature\":%.1f,\"humidity\":%.1f,\"rssi\":%d}",
             t, h, WiFi.RSSI());

    bool ok = mqtt.publish(topicTelemetry, payload);
    Serial.printf("%s -> %s [%s]\n", topicTelemetry, payload, ok ? "sent" : "FAILED");
  }
}
