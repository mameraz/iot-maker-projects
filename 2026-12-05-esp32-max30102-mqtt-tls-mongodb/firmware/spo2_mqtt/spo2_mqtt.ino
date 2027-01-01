#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <time.h>
#include "MAX30105.h"
#include "spo2_algorithm.h"
#include "secrets.h"

const int LED_PIN = 2;                 // onboard LED on most DevKits
const int BUF = 100;                   // 4 s of data at 25 effective samples/s
const uint32_t FINGER_IR = 50000;      // below this = no finger on sensor

MAX30105 sensor;
WiFiClientSecure net;
PubSubClient mqtt(net);
uint32_t irBuf[BUF], redBuf[BUF];
char tVitals[48], tStatus[48], tAlerts[48];
unsigned long alertUntil = 0, lastNoFinger = 0;

void connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("WiFi");
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print('.'); }
  Serial.printf(" ok %s\n", WiFi.localIP().toString().c_str());
}

void syncTime() {  // TLS cert validity checks need a real clock
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  while (time(nullptr) < 1700000000) delay(250);
}

void onMqtt(char* topic, byte* payload, unsigned int len) {
  Serial.printf("ALERT on %s: %.*s\n", topic, (int)len, (char*)payload);
  digitalWrite(LED_PIN, HIGH);
  alertUntil = millis() + 10000;
}

void connectMqtt() {
  while (!mqtt.connected()) {
    String id = String("esp32-") + PATIENT_ID + "-" + String((uint32_t)ESP.getEfuseMac(), HEX);
    if (mqtt.connect(id.c_str(), MQTT_USER, MQTT_PASS, tStatus, 1, true, "offline")) {
      mqtt.publish(tStatus, "online", true);
      mqtt.subscribe(tAlerts, 1);
      Serial.println("MQTT connected (TLS)");
    } else {
      Serial.printf("MQTT failed rc=%d, retry in 3 s\n", mqtt.state());
      delay(3000);
    }
  }
}

void readSample(int i) {
  while (!sensor.available()) sensor.check();
  redBuf[i] = sensor.getRed();
  irBuf[i] = sensor.getIR();
  sensor.nextSample();
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  snprintf(tVitals, sizeof tVitals, "clinic/vitals/%s", PATIENT_ID);
  snprintf(tStatus, sizeof tStatus, "clinic/status/%s", PATIENT_ID);
  snprintf(tAlerts, sizeof tAlerts, "clinic/alerts/%s", PATIENT_ID);

  Wire.begin(21, 22);
  if (!sensor.begin(Wire, I2C_SPEED_FAST)) {
    Serial.println("MAX30102 not found, check wiring");
    while (true) delay(1000);
  }
  // brightness 60, avg 4, Red+IR mode, 100 Hz, 411 us pulse, 4096 nA range (SparkFun SpO2 example)
  sensor.setup(60, 4, 2, 100, 411, 4096);

  connectWiFi();
  syncTime();
  net.setCACert(CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqtt);
  connectMqtt();

  for (int i = 0; i < BUF; i++) readSample(i);   // prime the buffer
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWiFi();
  if (!mqtt.connected()) connectMqtt();

  // slide window: drop oldest 25, read 25 new (~1 s)
  for (int i = 25; i < BUF; i++) { redBuf[i - 25] = redBuf[i]; irBuf[i - 25] = irBuf[i]; }
  for (int i = 75; i < BUF; i++) { readSample(i); mqtt.loop(); }

  if (alertUntil && millis() > alertUntil) { digitalWrite(LED_PIN, LOW); alertUntil = 0; }

  uint64_t sum = 0;
  for (int i = 0; i < BUF; i++) sum += irBuf[i];
  uint32_t irMean = sum / BUF;
  if (irMean < FINGER_IR) {
    if (millis() - lastNoFinger > 5000) { Serial.println("No finger detected"); lastNoFinger = millis(); }
    return;
  }

  int32_t spo2, hr;
  int8_t spo2Valid, hrValid;
  maxim_heart_rate_and_oxygen_saturation(irBuf, BUF, redBuf, &spo2, &spo2Valid, &hr, &hrValid);

  char payload[160];
  snprintf(payload, sizeof payload,
           "{\"device\":\"esp32-%s\",\"ts\":%ld,\"hr\":%ld,\"hr_valid\":%d,\"spo2\":%ld,\"spo2_valid\":%d,\"ir\":%lu}",
           PATIENT_ID, (long)time(nullptr), (long)hr, (int)hrValid, (long)spo2, (int)spo2Valid,
           (unsigned long)irMean);
  mqtt.publish(tVitals, payload);
  Serial.println(payload);
}
