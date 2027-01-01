// thermal_cycler.ino - Educational thermal-cycler PID controller for Arduino UNO R4 WiFi.
// MAX6675 + K-type thermocouple, heater MOSFET, Peltier cooler MOSFET, lid switch,
// SSD1306 status, MQTT over TLS telemetry. Local START only; remote ABORT allowed.
// EDUCATIONAL ONLY: not a certified medical device or validated thermal cycler.
// Do not use the output for diagnostic PCR or for any clinical decision.
#include <WiFiS3.h>
#include <ArduinoMqttClient.h>
#include <SPI.h>
#include <Adafruit_MAX6675.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <math.h>
#include "arduino_secrets.h"   // copy arduino_secrets.h.example -> arduino_secrets.h (gitignored)

// ---- Pins ----
const uint8_t PIN_TC_SCK  = 13;  // MAX6675 SCK
const uint8_t PIN_TC_CS   = 10;  // MAX6675 CS
const uint8_t PIN_TC_SO   = 12;  // MAX6675 SO (MISO)
const uint8_t PIN_HEATER  = 5;   // PWM -> heater MOSFET gate, 220 ohm series, 10k pull-down
const uint8_t PIN_COOLER  = 6;   // PWM -> Peltier MOSFET gate, 220 ohm series, 10k pull-down
const uint8_t PIN_FAN     = 7;   // fan MOSFET or logic-level fan enable
const uint8_t PIN_BUZZER  = 8;   // active buzzer
const uint8_t PIN_START   = 2;   // START button to GND, INPUT_PULLUP
const uint8_t PIN_STOP    = 4;   // STOP button to GND, INPUT_PULLUP
const uint8_t PIN_LID     = 9;   // lid switch to GND, closed when the lid is shut, INPUT_PULLUP

// ---- Limits ----
const float OVERTEMP_C = 100.0f;
const float OVERTEMP_CLEAR_C = 90.0f;
const float BAND_C = 1.0f;
const unsigned long SAMPLE_MS = 500;
const unsigned long PUBLISH_MS = 2000;
const unsigned long RECONNECT_MS = 30000;
const unsigned long RAMP_TIMEOUT_MS = 180000;
const uint8_t MAX_CYCLES = 30;
const uint8_t DEFAULT_CYCLES = 3;

Adafruit_MAX6675 thermocouple(PIN_TC_SCK, PIN_TC_CS, PIN_TC_SO);
Adafruit_SSD1306 display(128, 64, &Wire, -1);
WiFiSSLClient net;
MqttClient mqtt(net);

struct Phase {
  const char *name;
  float target;
  uint16_t holdS;
  uint8_t cycle;
};

Phase phases[2 + 3 * MAX_CYCLES + 2];
int phaseCount = 0;
int phaseIndex = 0;
uint8_t cycles = DEFAULT_CYCLES;

float kp = 4.0f, ki = 0.08f, kd = 8.0f;
float tempC = NAN, lastTemp = NAN, dFilt = 0.0f;
float setpoint = 25.0f;
float heatPct = 0.0f, coolPct = 0.0f;
float iTerm = 0.0f;
uint8_t badReads = 0;
uint8_t inBandCount = 0;
bool overtemp = false;
bool displayOk = false;
bool running = false;
bool publishNow = false;
bool firstNetTry = true;
const char *state = "idle";
const char *pausedFrom = "ramp";

unsigned long lastSample = 0, lastPublish = 0, lastNetTry = 0;
unsigned long phaseStarted = 0, holdStarted = 0, holdAccum = 0;
unsigned long lidPausedAt = 0;

String tTelemetry, tStatus, tEvent, tCmd;

bool lidClosed() { return digitalRead(PIN_LID) == LOW; }

void outputsOff() {
  heatPct = 0;
  coolPct = 0;
  analogWrite(PIN_HEATER, 0);
  analogWrite(PIN_COOLER, 0);
}

void applyOutput(float out) {
  out = constrain(out, -100.0f, 100.0f);
  if (out >= 0) {
    heatPct = out;
    coolPct = 0;
  } else {
    heatPct = 0;
    coolPct = -out;
  }
  analogWrite(PIN_HEATER, (int)(heatPct * 2.55f + 0.5f));
  analogWrite(PIN_COOLER, (int)(coolPct * 2.55f + 0.5f));
}

void beep(uint16_t ms) {
  digitalWrite(PIN_BUZZER, HIGH);
  delay(ms);
  digitalWrite(PIN_BUZZER, LOW);
}

void buildProfile() {
  phaseCount = 0;
  phases[phaseCount++] = {"init_denature", 95.0f, 20, 0};
  for (uint8_t c = 1; c <= cycles; c++) {
    phases[phaseCount++] = {"denature", 95.0f, 10, c};
    phases[phaseCount++] = {"anneal", 55.0f, 15, c};
    phases[phaseCount++] = {"extend", 72.0f, 20, c};
  }
  phases[phaseCount++] = {"final_extend", 72.0f, 30, 0};
  phases[phaseCount++] = {"cool_hold", 15.0f, 60, 0};
}

void publishEvent(const char *eventName) {
  if (!mqtt.connected()) return;
  String j = "{\"event\":\"";
  j += eventName;
  j += "\",\"step\":\"";
  j += (phaseIndex < phaseCount) ? phases[phaseIndex].name : "-";
  j += "\",\"state\":\"";
  j += state;
  j += "\",\"cycle\":";
  j += String((phaseIndex < phaseCount) ? phases[phaseIndex].cycle : 0);
  j += "}";
  mqtt.beginMessage(tEvent, false, 1);
  mqtt.print(j);
  mqtt.endMessage();
}

void stopRun(const char *why) {
  running = false;
  outputsOff();
  iTerm = 0;
  digitalWrite(PIN_FAN, HIGH);  // keep the fan on while the block is hot
  state = why;
  publishEvent(why);
  publishNow = true;
}

void startRun() {
  if (running) return;
  if (overtemp || badReads >= 3) return;
  if (!lidClosed()) { state = "lid_open"; publishNow = true; return; }
  if (isnan(tempC)) return;
  buildProfile();
  phaseIndex = 0;
  setpoint = phases[0].target;
  iTerm = 0;
  lastTemp = NAN;
  dFilt = 0;
  inBandCount = 0;
  holdAccum = 0;
  phaseStarted = millis();
  running = true;
  state = "ramp";
  digitalWrite(PIN_FAN, HIGH);
  beep(80);
  publishEvent("start");
  publishNow = true;
}

void advancePhase() {
  phaseIndex++;
  iTerm = 0;
  inBandCount = 0;
  holdAccum = 0;
  phaseStarted = millis();
  if (phaseIndex >= phaseCount) {
    running = false;
    outputsOff();
    state = "done";
    beep(200);
    publishEvent("done");
    publishNow = true;
    return;
  }
  setpoint = phases[phaseIndex].target;
  state = "ramp";
  beep(40);
  publishEvent("step");
  publishNow = true;
}

void runPid(float dt) {
  float err = setpoint - tempC;
  float dRaw = isnan(lastTemp) ? 0.0f : (tempC - lastTemp) / dt;
  lastTemp = tempC;
  dFilt = 0.7f * dFilt + 0.3f * dRaw;
  float dTerm = -kd * dFilt;
  float iNext = constrain(iTerm + ki * err * dt, -100.0f, 100.0f);
  float out = kp * err + iNext + dTerm;
  bool saturating = (out > 100.0f && err > 0) || (out < -100.0f && err < 0);
  if (!saturating) iTerm = iNext;
  applyOutput(kp * err + iTerm + dTerm);
}

bool readTemp() {
  float t = thermocouple.readCelsius();
  bool valid = !isnan(t) && t > -20.0f && t < 200.0f;
  if (valid) { tempC = t; badReads = 0; }
  else if (badReads < 255) badReads++;
  return valid;
}

void controlStep(float dt) {
  bool valid = readTemp();
  if (badReads >= 3) {
    if (running || strcmp(state, "sensor_fault") != 0) stopRun("sensor_fault");
    else { outputsOff(); state = "sensor_fault"; }
    return;
  }
  if (!valid) return;

  if (tempC >= OVERTEMP_C) overtemp = true;
  if (overtemp) {
    outputsOff();
    if (running) stopRun("overtemp");
    else state = "overtemp";
    return;
  }

  if (!running) {
    outputsOff();
    if (strcmp(state, "done") != 0 && strcmp(state, "aborted") != 0 &&
        strcmp(state, "ramp_timeout") != 0 && strcmp(state, "sensor_fault") != 0) {
      state = lidClosed() ? "idle" : "lid_open";
    }
    if (!lidClosed() && strcmp(state, "idle") == 0) state = "lid_open";
    digitalWrite(PIN_FAN, tempC > 40.0f ? HIGH : LOW);
    return;
  }

  if (!lidClosed()) {
    if (strcmp(state, "lid_open") != 0) {
      pausedFrom = state;
      lidPausedAt = millis();
      state = "lid_open";
      outputsOff();
      publishEvent("lid_open");
      publishNow = true;
    }
    return;
  }
  if (strcmp(state, "lid_open") == 0) {
    unsigned long paused = millis() - lidPausedAt;
    phaseStarted += paused;
    if (strcmp(pausedFrom, "hold") == 0) holdStarted += paused;
    state = pausedFrom;
    publishEvent("lid_closed");
  }

  digitalWrite(PIN_FAN, HIGH);
  runPid(constrain(dt, 0.2f, 2.0f));

  if (strcmp(state, "ramp") == 0) {
    if (fabs(tempC - setpoint) <= BAND_C) inBandCount++;
    else inBandCount = 0;
    if (inBandCount >= 2) {
      state = "hold";
      holdStarted = millis();
      holdAccum = 0;
      publishEvent("hold");
      publishNow = true;
    } else if (millis() - phaseStarted > RAMP_TIMEOUT_MS) {
      stopRun("ramp_timeout");
    }
  } else if (strcmp(state, "hold") == 0) {
    if (millis() - holdStarted >= (unsigned long)phases[phaseIndex].holdS * 1000UL) {
      advancePhase();
    }
  }
}

bool pressed(uint8_t pin, bool &prev) {
  bool down = digitalRead(pin) == LOW;
  bool edge = down && !prev;
  prev = down;
  return edge;
}

void onMqttMessage(int size) {
  (void)size;
  String topic = mqtt.messageTopic();
  char buf[32];
  size_t n = 0;
  while (mqtt.available()) {
    int ch = mqtt.read();
    if (n < sizeof(buf) - 1) buf[n++] = (char)ch;
  }
  buf[n] = '\0';

  if (topic == tCmd + "abort") {
    if (running) stopRun("aborted");
  } else if (topic == tCmd + "cycles") {
    if (!running) {
      long v = strtol(buf, nullptr, 10);
      if (v >= 1 && v <= MAX_CYCLES) cycles = (uint8_t)v;
    }
  } else if (topic == tCmd + "tunings") {
    char *p;
    float a = strtod(buf, &p);
    if (p != buf && *p == ',') {
      const char *s2 = p + 1;
      float b = strtod(s2, &p);
      if (p != s2 && *p == ',') {
        const char *s3 = p + 1;
        float c = strtod(s3, &p);
        if (p != s3 && a >= 0 && b >= 0 && c >= 0 && a <= 40 && b <= 5 && c <= 80) {
          kp = a; ki = b; kd = c;
        }
      }
    }
  }
  publishNow = true;
}

void ensureNetwork() {
  if (WiFi.status() == WL_CONNECTED && mqtt.connected()) return;
  unsigned long now = millis();
  if (!firstNetTry && now - lastNetTry < RECONNECT_MS) return;
  firstNetTry = false;
  lastNetTry = now;

  // Blocking network calls: drop the heaters/coolers while we wait, then resume.
  float savedHeat = heatPct, savedCool = coolPct;
  outputsOff();

  if (WiFi.status() != WL_CONNECTED) {
    WiFi.begin(SECRET_SSID, SECRET_PASS);
    for (int i = 0; i < 16 && WiFi.status() != WL_CONNECTED; i++) delay(250);
    if (WiFi.status() != WL_CONNECTED) return;
  }

  net.setCACert(SECRET_CA_CERT);
  mqtt.setId(SECRET_DEVICE_ID);
  mqtt.setUsernamePassword(SECRET_DEVICE_ID, SECRET_MQTT_PASS);
  mqtt.setKeepAliveInterval(30000);
  mqtt.setConnectionTimeout(8000);
  mqtt.beginWill(tStatus.c_str(), true, 1);
  mqtt.print("offline");
  mqtt.endWill();
  if (!mqtt.connect(SECRET_MQTT_HOST, SECRET_MQTT_PORT)) return;
  mqtt.subscribe(tCmd + "#", 1);
  mqtt.beginMessage(tStatus, true, 1);
  mqtt.print("online");
  mqtt.endMessage();
  if (running && lidClosed() && strcmp(state, "lid_open") != 0) {
    heatPct = savedHeat;
    coolPct = savedCool;
    analogWrite(PIN_HEATER, (int)(heatPct * 2.55f + 0.5f));
    analogWrite(PIN_COOLER, (int)(coolPct * 2.55f + 0.5f));
  }
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  const char *step = (running && phaseIndex < phaseCount) ? phases[phaseIndex].name : "-";
  uint8_t cycle = (running && phaseIndex < phaseCount) ? phases[phaseIndex].cycle : 0;
  String j = "{\"t\":";
  j += isnan(tempC) ? String("null") : String(tempC, 2);
  j += ",\"sp\":"; j += String(setpoint, 2);
  j += ",\"heat\":"; j += String(heatPct, 1);
  j += ",\"cool\":"; j += String(coolPct, 1);
  j += ",\"cycle\":"; j += String(cycle);
  j += ",\"cycles\":"; j += String(cycles);
  j += ",\"lid\":"; j += lidClosed() ? "1" : "0";
  j += ",\"step\":\""; j += step; j += "\"";
  j += ",\"state\":\""; j += state; j += "\"";
  j += ",\"rssi\":"; j += String(WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0);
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
  if (isnan(tempC)) display.print("--.-");
  else display.print(tempC, 1);
  display.print(" C");
  display.setTextSize(1);
  display.setCursor(0, 20);
  display.print("SP "); display.print(setpoint, 1);
  display.print(" H"); display.print(heatPct, 0);
  display.print(" C"); display.print(coolPct, 0);
  display.setCursor(0, 32);
  display.print((running && phaseIndex < phaseCount) ? phases[phaseIndex].name : state);
  display.print(" ");
  display.print((running && phaseIndex < phaseCount) ? phases[phaseIndex].cycle : 0);
  display.print("/");
  display.print(cycles);
  display.setCursor(0, 44);
  display.print("State: "); display.print(state);
  display.setCursor(0, 56);
  display.print(lidClosed() ? "lid shut" : "lid open");
  display.print(mqtt.connected() ? "  mqtt" : "  ----");
  display.display();
}

void setup() {
  pinMode(PIN_HEATER, OUTPUT);
  pinMode(PIN_COOLER, OUTPUT);
  pinMode(PIN_FAN, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  outputsOff();
  digitalWrite(PIN_FAN, LOW);
  digitalWrite(PIN_BUZZER, LOW);
  pinMode(PIN_START, INPUT_PULLUP);
  pinMode(PIN_STOP, INPUT_PULLUP);
  pinMode(PIN_LID, INPUT_PULLUP);
  Serial.begin(115200);

  String base = String("lab/cycler/") + SECRET_DEVICE_ID + "/";
  tTelemetry = base + "telemetry";
  tStatus = base + "status";
  tEvent = base + "event";
  tCmd = base + "cmd/";

  displayOk = display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  SPI.begin();
  mqtt.onMessage(onMqttMessage);
  lastSample = millis();
}

void loop() {
  static bool prevStart = false, prevStop = false;
  if (pressed(PIN_STOP, prevStop)) {
    if (overtemp && !isnan(tempC) && tempC <= OVERTEMP_CLEAR_C) overtemp = false;
    if (running) stopRun("aborted");
    else if (!overtemp) { state = "idle"; outputsOff(); publishNow = true; }
  }
  if (pressed(PIN_START, prevStart)) startRun();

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
