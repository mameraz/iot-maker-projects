#include <WiFiS3.h>
#include <ArduinoMqttClient.h>
#include <Wire.h>
#include <Adafruit_MLX90614.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "arduino_secrets.h"

#define OLED_W 128
#define OLED_H 64
#define TRIG_PIN 9
#define ECHO_PIN 10
const char* DEVICE_ID   = "uno-r4-01";
const char* TOPIC_TEMP  = "vitals/patient-demo/temp";
const char* TOPIC_STAT  = "vitals/patient-demo/status";
const float MIN_CM = 2.0, MAX_CM = 6.0, LEAVE_CM = 12.0;
const float CORE_OFFSET_C = 2.6;   // skin->core estimate; calibrate vs a clinical thermometer
const unsigned long STATUS_MS = 30000;

WiFiSSLClient tls;
MqttClient mqtt(tls);
Adafruit_MLX90614 mlx;
Adafruit_SSD1306 oled(OLED_W, OLED_H, &Wire, -1);

unsigned long lastStatus = 0, lastPing = 0;
int stableCount = 0;
bool waitingForLeave = false;

void show(const String& l1, const String& l2 = "", uint8_t big = 2) {
  oled.clearDisplay();
  oled.setTextColor(SSD1306_WHITE);
  oled.setTextSize(1); oled.setCursor(0, 0); oled.println(l1);
  oled.setTextSize(big); oled.setCursor(0, 20); oled.println(l2);
  oled.display();
}

float readDistanceCm() {
  digitalWrite(TRIG_PIN, LOW);  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long us = pulseIn(ECHO_PIN, HIGH, 30000UL);
  return us == 0 ? -1.0f : us * 0.0343f / 2.0f;
}

void connectWiFi() {
  while (WiFi.status() != WL_CONNECTED) {
    show("Wi-Fi...", SECRET_SSID, 1);
    WiFi.begin(SECRET_SSID, SECRET_PASS);
    delay(5000);
  }
}

void connectMqtt() {
  while (!mqtt.connected()) {
    connectWiFi();
    show("MQTT TLS...", SECRET_MQTT_HOST, 1);
    if (mqtt.connect(SECRET_MQTT_HOST, SECRET_MQTT_PORT)) {
      Serial.println("MQTT connected");
      break;
    }
    Serial.print("MQTT error "); Serial.println(mqtt.connectError());
    delay(5000);
  }
}

bool publish(const char* topic, const String& payload) {
  if (!mqtt.beginMessage(topic, false, 1)) return false;
  mqtt.print(payload);
  return mqtt.endMessage() == 1;
}

void setup() {
  Serial.begin(115200);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  Wire.begin();
  if (!oled.begin(SSD1306_SWITCHCAPVCC, 0x3C)) Serial.println("OLED not found");
  if (!mlx.begin()) { show("MLX90614", "MISSING", 2); while (true) delay(1000); }

  if (WiFi.firmwareVersion() < String(WIFI_FIRMWARE_LATEST_VERSION))
    Serial.println("Tip: update the WiFi module firmware");
  tls.setCACert(SECRET_CA_CERT);              // pin our private CA
  mqtt.setId(DEVICE_ID);
  mqtt.setUsernamePassword(SECRET_MQTT_USER, SECRET_MQTT_PASS);
  mqtt.setKeepAliveInterval(30 * 1000L);
  connectMqtt();
  show("Ready", "Approach", 2);
}

void loop() {
  if (!mqtt.connected()) connectMqtt();
  mqtt.poll();

  unsigned long now = millis();
  if (now - lastStatus >= STATUS_MS) {
    lastStatus = now;
    float amb = mlx.readAmbientTempC();
    String s = String("{\"device\":\"") + DEVICE_ID + "\",\"ambient_c\":" + String(amb, 2) +
               ",\"rssi\":" + String(WiFi.RSSI()) + ",\"uptime_s\":" + String(now / 1000) + "}";
    if (!isnan(amb)) publish(TOPIC_STAT, s);
  }

  if (now - lastPing < 150) return;
  lastPing = now;
  float d = readDistanceCm();

  if (waitingForLeave) {                       // one reading per approach
    if (d < 0 || d > LEAVE_CM) { waitingForLeave = false; show("Ready", "Approach", 2); }
    return;
  }

  stableCount = (d >= MIN_CM && d <= MAX_CM) ? stableCount + 1 : 0;
  if (stableCount < 3) return;                 // ~0.45 s steady in range

  show("Hold still...", "", 2);
  float sum = 0; int n = 0;
  for (int i = 0; i < 10; i++) {
    float t = mlx.readObjectTempC();
    if (!isnan(t) && t > 25.0 && t < 45.0) { sum += t; n++; }
    delay(50);
  }
  stableCount = 0;
  waitingForLeave = true;
  if (n < 6) { show("Bad read", "Retry", 2); return; }

  float skin = sum / n;
  float core = skin + CORE_OFFSET_C;
  String p = String("{\"device\":\"") + DEVICE_ID + "\",\"skin_c\":" + String(skin, 2) +
             ",\"est_core_c\":" + String(core, 2) + ",\"dist_cm\":" + String(d, 1) +
             ",\"samples\":" + String(n) + "}";
  bool ok = publish(TOPIC_TEMP, p);
  Serial.println(p);
  show(core >= 38.0 ? "FEVER? (edu only)" : (ok ? "Sent" : "Not sent"), String(core, 1) + " C", 3);
}
