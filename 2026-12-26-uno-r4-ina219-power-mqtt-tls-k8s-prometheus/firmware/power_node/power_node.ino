/*
 * DC Bench Power Monitor — Arduino UNO R4 WiFi + INA219 + SSD1306 OLED
 *
 * High-side measurement of a low-voltage DC load (USB 5 V rail, 12 V bench
 * supply, small solar/battery circuit). Shows bus voltage, current, power and
 * accumulated energy on the SSD1306 and a power bar on the on-board 12x8 LED
 * matrix. Publishes JSON every 5 s over MQTT TLS (WiFiSSLClient) with a
 * retained Last Will. A Kubernetes stack (Mosquitto TLS, Prometheus exporter,
 * Grafana) stores and alerts on the readings.
 *
 * Low-voltage DC only. Never connect the INA219 to mains.
 *
 * Libraries (Arduino Library Manager):
 *   - WiFiS3 (bundled with the Arduino UNO R4 Boards core)
 *   - PubSubClient by Nick O'Leary (>= 2.8)
 *   - Adafruit INA219
 *   - Adafruit BusIO (dependency of Adafruit INA219)
 *   - Adafruit GFX Library
 *   - Adafruit SSD1306
 *   - Arduino_LED_Matrix (bundled with the UNO R4 core)
 */

#include <Wire.h>
#include <WiFiS3.h>
#include <PubSubClient.h>
#include <Adafruit_INA219.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "Arduino_LED_Matrix.h"
#include <math.h>
#include "arduino_secrets.h"

constexpr uint8_t OLED_ADDR = 0x3C;
constexpr int OLED_WIDTH = 128;
constexpr int OLED_HEIGHT = 64;
constexpr uint8_t BUZZER_PIN = 8;

// Alarm thresholds (low-voltage DC bench use)
constexpr float OVERCURRENT_MA = 2000.0f;
constexpr float UNDERVOLTAGE_V = 4.50f;   // set to 0 to disable for other rails
constexpr float FULL_SCALE_MW  = 15000.0f; // LED-matrix bar full scale

Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
Adafruit_INA219 ina219;          // default I2C address 0x40
ArduinoLEDMatrix matrix;
WiFiSSLClient net;
PubSubClient mqtt(net);

char topicTelemetry[80];
char topicStatus[80];

bool sensorOk = false;
float busV = 0, loadV = 0, currentMA = 0, powerMW = 0, shuntMV = 0;
double energyMWh = 0.0;          // accumulated energy in milliwatt-hours
bool overload = false;
bool undervoltage = false;

unsigned long lastSampleMs = 0;
unsigned long lastPublishMs = 0;
unsigned long lastDisplayMs = 0;
unsigned long lastMqttRetryMs = 0;
unsigned long lastWifiAttemptMs = 0;

void samplePower(unsigned long now) {
  float dtMs = (float)(now - lastSampleMs);
  lastSampleMs = now;
  if (!sensorOk) return;

  shuntMV   = ina219.getShuntVoltage_mV();
  busV      = ina219.getBusVoltage_V();
  currentMA = ina219.getCurrent_mA();
  powerMW   = ina219.getPower_mW();
  loadV     = busV + shuntMV / 1000.0f;

  // Integrate only forward current draw; ignore tiny negative noise.
  if (currentMA > 0.0f && dtMs > 0.0f && dtMs < 5000.0f) {
    energyMWh += (double)powerMW * ((double)dtMs / 3600000.0);
  }

  overload = currentMA > OVERCURRENT_MA;
  undervoltage = (UNDERVOLTAGE_V > 0.0f) && (loadV > 0.5f) && (loadV < UNDERVOLTAGE_V);
  digitalWrite(BUZZER_PIN, (overload || undervoltage) ? HIGH : LOW);
}

void drawMatrixBar() {
  uint8_t frame[8][12] = {{0}};
  float frac = powerMW / FULL_SCALE_MW;
  if (frac < 0) frac = 0;
  if (frac > 1) frac = 1;
  int cols = (int)lroundf(frac * 12.0f);
  for (int c = 0; c < cols; ++c) {
    for (int r = 2; r < 6; ++r) frame[r][c] = 1;
  }
  if (overload || undervoltage) {
    // Flash the top and bottom rows as an alarm border.
    if ((millis() / 300) % 2 == 0) {
      for (int c = 0; c < 12; ++c) { frame[0][c] = 1; frame[7][c] = 1; }
    }
  }
  matrix.renderBitmap(frame, 8, 12);
}

void drawOled() {
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println("DC POWER MONITOR");
  if (!sensorOk) {
    display.setCursor(0, 20);
    display.println("INA219 not found");
    display.display();
    return;
  }
  display.setCursor(0, 14);
  display.print("Vload ");
  display.print(loadV, 3);
  display.println(" V");
  display.setCursor(0, 24);
  display.print("I     ");
  display.print(currentMA, 1);
  display.println(" mA");
  display.setCursor(0, 34);
  display.print("P     ");
  display.print(powerMW / 1000.0f, 3);
  display.println(" W");
  display.setCursor(0, 44);
  display.print("E     ");
  display.print(energyMWh / 1000.0, 4);
  display.println(" Wh");
  display.setCursor(0, 56);
  if (overload) display.print("OVERCURRENT");
  else if (undervoltage) display.print("UNDERVOLTAGE");
  else display.print(mqtt.connected() ? "MQTT TLS ok" : "MQTT offline");
  display.display();
}

void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  unsigned long now = millis();
  if (lastWifiAttemptMs != 0 && now - lastWifiAttemptMs < 15000) return;
  lastWifiAttemptMs = now;
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 8000) {
    delay(250);
  }
}

void ensureMqtt() {
  if (mqtt.connected()) return;
  if (WiFi.status() != WL_CONNECTED) return;
  unsigned long now = millis();
  if (lastMqttRetryMs != 0 && now - lastMqttRetryMs < 5000) return;
  lastMqttRetryMs = now;

  String clientId = String("power-") + DEVICE_ID;
  // Last Will: retained "offline" on the status topic.
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASS, topicStatus, 1, true, "offline")) {
    mqtt.publish(topicStatus, "online", true);
    Serial.println("MQTT TLS connected");
  } else {
    Serial.print("MQTT connect failed, rc=");
    Serial.println(mqtt.state());
  }
}

void publishTelemetry() {
  if (!mqtt.connected() || !sensorOk) return;
  char payload[320];
  snprintf(payload, sizeof(payload),
           "{\"device_id\":\"%s\",\"bus_v\":%.3f,\"load_v\":%.3f,"
           "\"shunt_mv\":%.2f,\"current_ma\":%.2f,\"power_mw\":%.2f,"
           "\"energy_wh\":%.5f,\"overload\":%s,\"undervoltage\":%s,"
           "\"rssi_dbm\":%d}",
           DEVICE_ID, busV, loadV, shuntMV, currentMA, powerMW,
           energyMWh / 1000.0,
           overload ? "true" : "false",
           undervoltage ? "true" : "false",
           (int)WiFi.RSSI());
  mqtt.publish(topicTelemetry, payload, false);
  Serial.println(payload);
}

void setup() {
  Serial.begin(115200);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  Wire.begin();
  matrix.begin();

  snprintf(topicTelemetry, sizeof(topicTelemetry), "iot/power/%s/telemetry", DEVICE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "iot/power/%s/status", DEVICE_ID);

  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    Serial.println("SSD1306 init failed (continuing without display)");
  }

  sensorOk = ina219.begin();
  if (!sensorOk) Serial.println("INA219 not found at 0x40");
  // Default calibration: 32 V, 2 A range, 0.1 ohm shunt.

  ensureWifi();
  net.setCACert(MQTT_CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(30);

  lastSampleMs = millis();
}

void loop() {
  ensureWifi();
  ensureMqtt();
  mqtt.loop();

  unsigned long now = millis();
  if (now - lastSampleMs >= 500) {
    samplePower(now);
  }
  if (now - lastDisplayMs >= 250) {
    lastDisplayMs = now;
    drawOled();
    drawMatrixBar();
  }
  if (now - lastPublishMs >= 5000) {
    lastPublishMs = now;
    publishTelemetry();
  }
}
