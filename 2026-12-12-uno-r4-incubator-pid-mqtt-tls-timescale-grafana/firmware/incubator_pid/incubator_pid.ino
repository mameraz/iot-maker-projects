// incubator_pid.ino - DIY 37 C lab incubator controller for Arduino UNO R4 WiFi.
// DS18B20 -> PID -> MOSFET heater (PWM), SSD1306 status, MQTT over TLS telemetry + commands.
// EDUCATIONAL ONLY: not a certified medical device or validated lab incubator.
#include <WiFiS3.h>
#include <ArduinoMqttClient.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <strings.h>
#include "arduino_secrets.h"   // copy arduino_secrets.h.example -> arduino_secrets.h (gitignored)

// ---- Pins ----
const uint8_t PIN_ONEWIRE = 2;   // DS18B20 data, 4.7k pull-up to 5V
const uint8_t PIN_HEATER  = 3;   // PWM -> MOSFET gate via 220R, 10k gate pull-down

// ---- Limits and timing ----
const float SP_MIN = 25.0f, SP_MAX = 42.0f;
const float OVERTEMP_C = 45.0f;        // firmware cutoff (the thermal fuse is still required)
const float OVERTEMP_RESET_C = 42.0f;
const unsigned long SAMPLE_MS = 1000;  // one 12-bit DS18B20 conversion (750 ms) per second
const unsigned long PUBLISH_MS = 5000;
const unsigned long RECONNECT_MS = 60000;

float setpoint = 37.0f;
float kp = 18.0f, ki = 0.25f, kd = 40.0f;  // output %, per degC; starting values - tune them
bool enabled = true;

OneWire oneWire(PIN_ONEWIRE);
DallasTemperature sensors(&oneWire);
Adafruit_SSD1306 display(128, 64, &Wire, -1);
WiFiSSLClient net;
MqttClient mqtt(net);

String tTelemetry, tStatus, tCmd;
float tempC = NAN, lastTemp = NAN, dFilt = 0.0f;
float pTerm = 0.0f, iTerm = 0.0f, dTerm = 0.0f, outputPct = 0.0f;
uint8_t badReads = 0;
bool overtemp = false, displayOk = false, publishNow = false, firstNetTry = true;
const char *state = "boot";
unsigned long lastSample = 0, lastPublish = 0, lastNetTry = 0;

void setHeater(float pct) {
  outputPct = constrain(pct, 0.0f, 100.0f);
  analogWrite(PIN_HEATER, (int)(outputPct * 2.55f + 0.5f));
}

void runPid(float t, float dt) {
  float err = setpoint - t;
  pTerm = kp * err;
  float dRaw = isnan(lastTemp) ? 0.0f : (t - lastTemp) / dt;
  lastTemp = t;
  dFilt = 0.7f * dFilt + 0.3f * dRaw;          // smooth 0.0625 C sensor steps
  dTerm = -kd * dFilt;                         // derivative on measurement: no setpoint kick
  float iNext = constrain(iTerm + ki * err * dt, 0.0f, 100.0f);
  float out = pTerm + iNext + dTerm;
  bool saturating = (out > 100.0f && err > 0) || (out < 0.0f && err < 0);
  if (!saturating) iTerm = iNext;              // conditional integration = anti-windup
  setHeater(pTerm + iTerm + dTerm);
}

void controlStep(float dt) {
  float t = sensors.getTempCByIndex(0);        // result of the conversion started last time
  sensors.requestTemperatures();               // start the next one (non-blocking)
  bool valid = t > -40.0f && t < 84.0f;        // -127 = disconnected, 85 = power-on value
  if (valid) { tempC = t; badReads = 0; } else if (badReads < 255) badReads++;

  if (badReads >= 3) { state = "sensor_fault"; iTerm = 0; setHeater(0); return; }
  if (!valid) return;                          // hold output through a single glitch
  if (tempC >= OVERTEMP_C) overtemp = true;
  if (overtemp && tempC <= OVERTEMP_RESET_C) overtemp = false;
  if (overtemp) { state = "overtemp"; iTerm = 0; setHeater(0); return; }
  if (!enabled) { state = "disabled"; iTerm = 0; lastTemp = NAN; setHeater(0); return; }
  state = "run";
  runPid(tempC, constrain(dt, 0.5f, 5.0f));
}

bool parse3(const char *s, float &a, float &b, float &c) {
  char *p;
  a = strtod(s, &p); if (p == s || *p != ',') return false; s = p + 1;
  b = strtod(s, &p); if (p == s || *p != ',') return false; s = p + 1;
  c = strtod(s, &p); return p != s;
}

void onMqttMessage(int size) {
  String topic = mqtt.messageTopic();
  char buf[48];
  size_t n = 0;
  while (mqtt.available()) {
    int ch = mqtt.read();
    if (n < sizeof(buf) - 1) buf[n++] = (char)ch;
  }
  buf[n] = '\0';

  if (topic == tCmd + "setpoint") {
    char *end;
    float v = strtod(buf, &end);
    if (end != buf && v >= SP_MIN && v <= SP_MAX) setpoint = v;
  } else if (topic == tCmd + "enable") {
    enabled = (buf[0] == '1' || strcasecmp(buf, "on") == 0 || strcasecmp(buf, "true") == 0);
  } else if (topic == tCmd + "tunings") {   // payload "kp,ki,kd"
    float a, b, c;
    if (parse3(buf, a, b, c) && a >= 0 && b >= 0 && c >= 0 && a <= 200 && b <= 10 && c <= 500) {
      kp = a; ki = b; kd = c;
    }
  }
  publishNow = true;                          // echo new state from loop()
}

void ensureNetwork() {
  if (WiFi.status() == WL_CONNECTED && mqtt.connected()) return;
  unsigned long now = millis();
  if (!firstNetTry && now - lastNetTry < RECONNECT_MS) return;
  firstNetTry = false;
  lastNetTry = now;
  setHeater(0);                               // the calls below block: fail safe meanwhile

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("WiFi: connecting");
    WiFi.begin(SECRET_SSID, SECRET_PASS);
    for (int i = 0; i < 20 && WiFi.status() != WL_CONNECTED; i++) delay(500);
    if (WiFi.status() != WL_CONNECTED) { Serial.println("WiFi: failed"); return; }
  }

  net.setCACert(SECRET_CA_CERT);              // trust only the lab CA
  mqtt.setId(SECRET_DEVICE_ID);
  mqtt.setUsernamePassword(SECRET_DEVICE_ID, SECRET_MQTT_PASS);
  mqtt.setKeepAliveInterval(30000);
  mqtt.setConnectionTimeout(10000);
  mqtt.beginWill(tStatus.c_str(), true, 1);
  mqtt.print("offline");
  mqtt.endWill();

  if (!mqtt.connect(SECRET_MQTT_HOST, SECRET_MQTT_PORT)) {
    Serial.print("MQTT: connect error ");
    Serial.println(mqtt.connectError());
    return;
  }
  mqtt.subscribe(tCmd + "#", 1);
  mqtt.beginMessage(tStatus, true, 1);
  mqtt.print("online");
  mqtt.endMessage();
  Serial.println("MQTT: connected over TLS");
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  String j = "{\"t\":";
  j += isnan(tempC) ? String("null") : String(tempC, 2);
  j += ",\"sp\":";    j += String(setpoint, 2);
  j += ",\"out\":";   j += String(outputPct, 1);
  j += ",\"p\":";     j += String(pTerm, 2);
  j += ",\"i\":";     j += String(iTerm, 2);
  j += ",\"d\":";     j += String(dTerm, 2);
  j += ",\"kp\":";    j += String(kp, 3);
  j += ",\"ki\":";    j += String(ki, 3);
  j += ",\"kd\":";    j += String(kd, 3);
  j += ",\"state\":\""; j += state; j += "\"";
  j += ",\"rssi\":";  j += String(WiFi.RSSI());
  j += ",\"up\":";    j += String(millis() / 1000UL);
  j += "}";
  mqtt.beginMessage(tTelemetry, false, 0);
  mqtt.print(j);
  mqtt.endMessage();
}

void drawDisplay() {
  if (!displayOk) return;
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(2);
  display.setCursor(0, 0);
  if (isnan(tempC)) display.print("--.-"); else display.print(tempC, 2);
  display.print(" C");
  display.setTextSize(1);
  display.setCursor(0, 20);
  display.print("SP "); display.print(setpoint, 1);
  display.print("  OUT "); display.print(outputPct, 0); display.print("%");
  display.setCursor(0, 32);
  display.print("State: "); display.print(state);
  display.setCursor(0, 44);
  display.print("WiFi "); display.print(WiFi.status() == WL_CONNECTED ? "ok" : "--");
  display.print("  MQTT "); display.print(mqtt.connected() ? "ok" : "--");
  display.setCursor(0, 56);
  display.print("P"); display.print(pTerm, 0);
  display.print(" I"); display.print(iTerm, 0);
  display.print(" D"); display.print(dTerm, 0);
  display.display();
}

void setup() {
  pinMode(PIN_HEATER, OUTPUT);
  analogWrite(PIN_HEATER, 0);
  Serial.begin(115200);

  String base = String("lab/incubator/") + SECRET_DEVICE_ID + "/";
  tTelemetry = base + "telemetry";
  tStatus = base + "status";
  tCmd = base + "cmd/";

  displayOk = display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (!displayOk) Serial.println("SSD1306 not found at 0x3C");

  sensors.begin();
  if (sensors.getDeviceCount() == 0) Serial.println("No DS18B20 found on D2");
  sensors.setResolution(12);
  sensors.setWaitForConversion(false);
  sensors.requestTemperatures();
  lastSample = millis();

  mqtt.onMessage(onMqttMessage);
}

void loop() {
  unsigned long now = millis();
  if (now - lastSample >= SAMPLE_MS) {
    float dt = (now - lastSample) / 1000.0f;
    lastSample = now;
    controlStep(dt);
    drawDisplay();
  }

  ensureNetwork();
  if (mqtt.connected()) mqtt.poll();

  if (publishNow || millis() - lastPublish >= PUBLISH_MS) {
    publishNow = false;
    lastPublish = millis();
    publishTelemetry();
  }
}
