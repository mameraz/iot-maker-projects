/*
 * Ambient light / daylight monitor
 * Arduino UNO R4 WiFi + BH1750 + SSD1306 OLED
 *
 * Reads illuminance in lux, keeps a 5-sample median, classifies the light
 * level, and accumulates lux-hours since boot. The SSD1306 shows the live
 * reading. The on-board 12x8 LED matrix shows a logarithmic lux bar.
 * An optional active buzzer sounds while the median stays below the
 * low-light threshold.
 *
 * Every 5 seconds the node publishes JSON over MQTT TLS (WiFiSSLClient)
 * with a retained Last Will. Mosquitto, a Prometheus exporter, alert rules,
 * and a Grafana dashboard run on Kubernetes.
 *
 * Libraries (Arduino Library Manager):
 *   - WiFiS3 (bundled with the Arduino UNO R4 Boards core)
 *   - PubSubClient by Nick O'Leary (>= 2.8)
 *   - BH1750 by Christopher Laws
 *   - Adafruit GFX Library
 *   - Adafruit SSD1306
 *   - Arduino_LED_Matrix (bundled with the UNO R4 core)
 */

#include <Wire.h>
#include <WiFiS3.h>
#include <PubSubClient.h>
#include <BH1750.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "Arduino_LED_Matrix.h"
#include <math.h>
#include "arduino_secrets.h"

constexpr uint8_t OLED_ADDR = 0x3C;
constexpr int OLED_WIDTH = 128;
constexpr int OLED_HEIGHT = 64;
constexpr uint8_t BUZZER_PIN = 8;
constexpr uint8_t BH1750_ADDR = 0x23;   // 0x5C if the ADDR pin is tied HIGH

constexpr float LOW_LIGHT_LUX = 50.0f;
constexpr float MATRIX_FULL_SCALE_LUX = 100000.0f;
constexpr uint8_t MEDIAN_N = 5;

Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
BH1750 lightMeter(BH1750_ADDR);
ArduinoLEDMatrix matrix;
WiFiSSLClient net;
PubSubClient mqtt(net);

char topicTelemetry[80];
char topicStatus[80];

bool sensorOk = false;
float lux = 0.0f;
float luxMedian = 0.0f;
float samples[MEDIAN_N];
uint8_t sampleCount = 0;
uint8_t sampleIndex = 0;
double luxHours = 0.0;
bool lowLight = false;
const char *category = "unknown";

unsigned long lastSampleMs = 0;
unsigned long lastPublishMs = 0;
unsigned long lastDisplayMs = 0;
unsigned long lastMqttRetryMs = 0;
unsigned long lastWifiAttemptMs = 0;

const char *classifyLux(float value) {
  if (value < 10.0f) return "dark";
  if (value < 50.0f) return "dim";
  if (value < 300.0f) return "indoor";
  if (value < 1000.0f) return "bright";
  if (value < 10000.0f) return "overcast";
  return "daylight";
}

float medianOfSamples() {
  float tmp[MEDIAN_N];
  uint8_t n = sampleCount;
  for (uint8_t i = 0; i < n; ++i) tmp[i] = samples[i];
  for (uint8_t i = 1; i < n; ++i) {
    float key = tmp[i];
    int j = (int)i - 1;
    while (j >= 0 && tmp[j] > key) {
      tmp[j + 1] = tmp[j];
      --j;
    }
    tmp[j + 1] = key;
  }
  if (n == 0) return 0.0f;
  if (n % 2 == 1) return tmp[n / 2];
  return 0.5f * (tmp[n / 2 - 1] + tmp[n / 2]);
}

void sampleLight(unsigned long now) {
  float dtMs = (float)(now - lastSampleMs);
  lastSampleMs = now;

  float reading = lightMeter.readLightLevel();
  if (reading < 0.0f || isnan(reading)) {
    sensorOk = false;
    lowLight = false;
    digitalWrite(BUZZER_PIN, LOW);
    category = "fault";
    return;
  }

  sensorOk = true;
  lux = reading;
  samples[sampleIndex] = lux;
  sampleIndex = (uint8_t)((sampleIndex + 1) % MEDIAN_N);
  if (sampleCount < MEDIAN_N) sampleCount++;
  luxMedian = medianOfSamples();
  category = classifyLux(luxMedian);
  lowLight = luxMedian < LOW_LIGHT_LUX;

  if (dtMs > 0.0f && dtMs < 5000.0f) {
    luxHours += (double)lux * ((double)dtMs / 3600000.0);
  }
  digitalWrite(BUZZER_PIN, lowLight ? HIGH : LOW);
}

void drawMatrixBar() {
  uint8_t frame[8][12] = {{0}};
  float shown = luxMedian;
  if (shown < 0.0f) shown = 0.0f;
  float frac = log10f(shown + 1.0f) / log10f(MATRIX_FULL_SCALE_LUX + 1.0f);
  if (frac < 0.0f) frac = 0.0f;
  if (frac > 1.0f) frac = 1.0f;
  int cols = (int)lroundf(frac * 12.0f);
  for (int c = 0; c < cols; ++c) {
    for (int r = 2; r < 6; ++r) frame[r][c] = 1;
  }
  if (!sensorOk || lowLight) {
    if ((millis() / 300) % 2 == 0) {
      for (int c = 0; c < 12; ++c) {
        frame[0][c] = 1;
        frame[7][c] = 1;
      }
    }
  }
  matrix.renderBitmap(frame, 8, 12);
}

void drawOled() {
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println("BH1750 LUX MONITOR");
  if (!sensorOk) {
    display.setCursor(0, 20);
    display.println("BH1750 read failed");
    display.setCursor(0, 36);
    display.println(mqtt.connected() ? "MQTT TLS ok" : "MQTT offline");
    display.display();
    return;
  }
  display.setCursor(0, 14);
  display.print("Lux    ");
  display.print(lux, 1);
  display.println(" lx");
  display.setCursor(0, 24);
  display.print("Median ");
  display.print(luxMedian, 1);
  display.println(" lx");
  display.setCursor(0, 34);
  display.print("Level  ");
  display.println(category);
  display.setCursor(0, 44);
  display.print("Dose   ");
  display.print(luxHours, 2);
  display.println(" lx*h");
  display.setCursor(0, 56);
  if (lowLight) display.print("LOW LIGHT");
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

  String clientId = String("lux-") + DEVICE_ID;
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASS, topicStatus, 1, true, "offline")) {
    mqtt.publish(topicStatus, "online", true);
    Serial.println("MQTT TLS connected");
  } else {
    Serial.print("MQTT connect failed, rc=");
    Serial.println(mqtt.state());
  }
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  char payload[360];
  snprintf(payload, sizeof(payload),
           "{\"device_id\":\"%s\",\"lux\":%.2f,\"lux_median\":%.2f,"
           "\"category\":\"%s\",\"lux_hours\":%.4f,"
           "\"low_light\":%s,\"sensor_ok\":%s,\"rssi_dbm\":%d}",
           DEVICE_ID,
           sensorOk ? lux : 0.0f,
           sensorOk ? luxMedian : 0.0f,
           category,
           luxHours,
           (sensorOk && lowLight) ? "true" : "false",
           sensorOk ? "true" : "false",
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

  snprintf(topicTelemetry, sizeof(topicTelemetry), "iot/lux/%s/telemetry", DEVICE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "iot/lux/%s/status", DEVICE_ID);

  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    Serial.println("SSD1306 init failed (continuing without display)");
  }

  sensorOk = lightMeter.begin(BH1750::CONTINUOUS_HIGH_RES_MODE);
  if (!sensorOk) {
    category = "fault";
    Serial.println("BH1750 not found at 0x23");
  }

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
  if (now - lastSampleMs >= 1000) {
    sampleLight(now);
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
