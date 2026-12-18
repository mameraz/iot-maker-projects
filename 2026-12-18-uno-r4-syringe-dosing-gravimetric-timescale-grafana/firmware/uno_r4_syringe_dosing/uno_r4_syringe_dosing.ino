/*
 * Arduino UNO R4 WiFi — Benchtop Syringe/Peristaltic Dosing Prototype
 * with Gravimetric Feedback (HX711) & MQTT over TLS
 *
 * EDUCATIONAL / BENCHTOP LAB PROTOTYPE ONLY — NOT A CERTIFIED MEDICAL DEVICE.
 * NEVER USE FOR HUMAN OR ANIMAL INFUSION OR CLINICAL DOSING.
 * Not tested on hardware.
 *
 * Board: Arduino UNO R4 WiFi (arduino:renesas_uno:unor4wifi)
 * Libraries:
 *   - WiFiS3 (built-in)
 *   - PubSubClient 2.8 (Nick O'Leary)
 *   - ArduinoJson 7.x (Benoit Blanchon)
 *   - Adafruit GFX + Adafruit SSD1306
 *   - HX711 (Bogdan Necula)
 */

#include <WiFiS3.h>
#include <WiFiSSLClient.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <HX711.h>
#include "arduino_secrets.h"

// ---------- Pinout ----------
constexpr uint8_t PIN_STEP   = 2;
constexpr uint8_t PIN_DIR    = 3;
constexpr uint8_t PIN_ENABLE = 4;  // Active LOW on A4988 / TMC2209
constexpr uint8_t PIN_HX_DT  = 5;
constexpr uint8_t PIN_HX_SCK = 6;
constexpr uint8_t PIN_LIMIT  = 7;  // NC endstop switch to GND (HIGH = fault/open)
constexpr uint8_t PIN_ESTOP  = 8;  // NC E-stop button to GND (HIGH = fault/open)
constexpr uint8_t PIN_ALARM  = 9;  // Fault LED / buzzer (active HIGH)

// ---------- Mechanics & Safety Hard Caps (enforced in firmware) ----------
// Example: 10 mL syringe, 1/16 microstepping NEMA 17, T8 leadscrew (~4000 steps/mL)
constexpr float STEPS_PER_ML         = 4000.0f;
constexpr float FLUID_DENSITY_G_ML   = 1.0f;     // Water = 1.0 g/mL
constexpr float HX711_CAL_FACTOR     = 420.0f;   // Calibrate with known mass (grams)
constexpr float MAX_RATE_ML_H        = 60.0f;    // Hard ceiling regardless of MQTT config
constexpr float MAX_TARGET_VOL_ML    = 50.0f;    // Per-run hard ceiling
constexpr float MAX_HOURLY_VOL_ML    = 100.0f;   // Rolling 1-hour hard cap
constexpr float OCCLUSION_ERR_PCT    = -15.0f;   // Under-delivery fault threshold
constexpr float OVERDOSE_ERR_PCT     = 15.0f;    // Over-delivery / free-flow threshold
constexpr float MIN_VOL_FOR_ERR_ML   = 0.25f;    // Avoid division noise at start of run

// ---------- State Machine ----------
enum class PumpState : uint8_t {
  IDLE,
  DOSING,
  PAUSED,
  FAULT_OCCLUSION,
  FAULT_OVERDOSE,
  FAULT_LIMIT_SWITCH,
  FAULT_ESTOP,
  FAULT_CAP_EXCEEDED
};

const char* stateName(PumpState s) {
  switch (s) {
    case PumpState::IDLE:               return "IDLE";
    case PumpState::DOSING:             return "DOSING";
    case PumpState::PAUSED:             return "PAUSED";
    case PumpState::FAULT_OCCLUSION:    return "FAULT_OCCLUSION";
    case PumpState::FAULT_OVERDOSE:     return "FAULT_OVERDOSE";
    case PumpState::FAULT_LIMIT_SWITCH: return "FAULT_LIMIT_SWITCH";
    case PumpState::FAULT_ESTOP:        return "FAULT_ESTOP";
    case PumpState::FAULT_CAP_EXCEEDED: return "FAULT_CAP_EXCEEDED";
  }
  return "IDLE";
}

// ---------- Peripherals & Networking ----------
Adafruit_SSD1306 display(128, 64, &Wire, -1);
HX711 scale;
WiFiSSLClient sslClient;
PubSubClient mqtt(sslClient);

// ---------- Runtime Variables ----------
PumpState state = PumpState::IDLE;
float targetRateMlH = 10.0f;
float targetVolumeMl = 5.0f;
uint32_t stepsDelivered = 0;
float tareGrams = 0.0f;
float lastScaleGrams = 0.0f;
float actualRateMlH = 0.0f;
float hourlyVolumeMl = 0.0f;
unsigned long hourWindowStartMs = 0;
unsigned long lastStepUs = 0;
unsigned long lastTelemetryMs = 0;
unsigned long lastOledMs = 0;
unsigned long lastScaleMs = 0;
float prevGravVolMl = 0.0f;

String topicTelemetry;
String topicFault;
String topicStatus;
String topicConfig;

void disableMotor() {
  digitalWrite(PIN_ENABLE, HIGH);  // Active-LOW enable -> HIGH disables driver
}

void enableMotor() {
  digitalWrite(PIN_ENABLE, LOW);
}

void publishFault(const char* code, const char* detail) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["fault"] = code;
  doc["detail"] = detail;
  char buf[256];
  size_t n = serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(topicFault.c_str(), buf, n);
}

void enterFault(PumpState faultState, const char* detail) {
  if (state == faultState) return;
  disableMotor();
  digitalWrite(PIN_ALARM, HIGH);
  state = faultState;
  publishFault(stateName(faultState), detail);
}

void resetRun() {
  disableMotor();
  stepsDelivered = 0;
  prevGravVolMl = 0.0f;
  actualRateMlH = 0.0f;
  if (scale.is_ready()) {
    tareGrams = scale.get_units(5);
  }
  digitalWrite(PIN_ALARM, LOW);
  state = PumpState::IDLE;
}

void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  if (String(topic) != topicConfig) return;

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, payload, length);
  if (err) return;

  // Firmware clamps all remote values to hard safety limits
  if (doc["target_rate_ml_h"].is<float>()) {
    float r = doc["target_rate_ml_h"].as<float>();
    if (r >= 0.5f && r <= MAX_RATE_ML_H) targetRateMlH = r;
  }
  if (doc["target_volume_ml"].is<float>()) {
    float v = doc["target_volume_ml"].as<float>();
    if (v >= 0.5f && v <= MAX_TARGET_VOL_ML) targetVolumeMl = v;
  }

  const char* cmd = doc["command"] | "";
  if (strcmp(cmd, "START") == 0) {
    if (digitalRead(PIN_ESTOP) == LOW && digitalRead(PIN_LIMIT) == LOW) {
      if (state == PumpState::IDLE || state == PumpState::PAUSED) {
        if (state == PumpState::IDLE && scale.is_ready()) {
          tareGrams = scale.get_units(5);
          stepsDelivered = 0;
          prevGravVolMl = 0.0f;
        }
        digitalWrite(PIN_ALARM, LOW);
        enableMotor();
        state = PumpState::DOSING;
      }
    }
  } else if (strcmp(cmd, "PAUSE") == 0) {
    disableMotor();
    if (state == PumpState::DOSING) state = PumpState::PAUSED;
  } else if (strcmp(cmd, "RESET") == 0) {
    resetRun();
  }
}

void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.begin(SECRET_WIFI_SSID, SECRET_WIFI_PASS);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(250);
  }
}

void ensureMqtt() {
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  sslClient.setCACert(CA_CERT_PEM);
  mqtt.setServer(SECRET_MQTT_HOST, SECRET_MQTT_PORT);
  mqtt.setBufferSize(1024);
  mqtt.setCallback(onMqttMessage);

  if (mqtt.connect(
        SECRET_MQTT_USER,
        SECRET_MQTT_USER,
        SECRET_MQTT_PASS,
        topicStatus.c_str(),
        1,
        true,
        "offline")) {
    mqtt.publish(topicStatus.c_str(), "online", true);
    mqtt.subscribe(topicConfig.c_str(), 1);
  }
}

void checkSafetyInterlocks() {
  // NC switches wired to GND: LOW = healthy, HIGH = triggered or wire disconnected
  if (digitalRead(PIN_ESTOP) == HIGH) {
    enterFault(PumpState::FAULT_ESTOP, "Emergency stop pressed or NC loop open");
    return;
  }
  if (digitalRead(PIN_LIMIT) == HIGH) {
    enterFault(PumpState::FAULT_LIMIT_SWITCH, "Plunger endstop reached or NC loop open");
    return;
  }
  if (hourlyVolumeMl >= MAX_HOURLY_VOL_ML) {
    enterFault(PumpState::FAULT_CAP_EXCEEDED, "Hourly hard volume cap reached");
    return;
  }
}

void stepPumpNonBlocking() {
  if (state != PumpState::DOSING) return;

  float cmdVolMl = static_cast<float>(stepsDelivered) / STEPS_PER_ML;
  if (cmdVolMl >= targetVolumeMl) {
    disableMotor();
    state = PumpState::IDLE;
    return;
  }

  float stepsPerSec = (targetRateMlH * STEPS_PER_ML) / 3600.0f;
  if (stepsPerSec < 0.1f) return;
  unsigned long intervalUs = static_cast<unsigned long>(1000000.0f / stepsPerSec);
  unsigned long nowUs = micros();
  if (nowUs - lastStepUs >= intervalUs) {
    lastStepUs = nowUs;
    digitalWrite(PIN_STEP, HIGH);
    delayMicroseconds(5);
    digitalWrite(PIN_STEP, LOW);
    stepsDelivered++;
  }
}

void updateScaleAndCheckGravimetric() {
  unsigned long now = millis();
  if (now - lastScaleMs < 1000) return;
  float dtHours = (now - lastScaleMs) / 3600000.0f;
  lastScaleMs = now;

  if (!scale.is_ready()) return;
  float rawG = scale.get_units(3);
  lastScaleGrams = max(0.0f, rawG - tareGrams);
  float gravVolMl = lastScaleGrams / FLUID_DENSITY_G_ML;

  float deltaMl = max(0.0f, gravVolMl - prevGravVolMl);
  actualRateMlH = (dtHours > 0.0f) ? (deltaMl / dtHours) : 0.0f;
  hourlyVolumeMl += deltaMl;
  prevGravVolMl = gravVolMl;

  if (now - hourWindowStartMs >= 3600000UL) {
    hourWindowStartMs = now;
    hourlyVolumeMl = 0.0f;
  }

  if (state == PumpState::DOSING) {
    float cmdVolMl = static_cast<float>(stepsDelivered) / STEPS_PER_ML;
    if (cmdVolMl >= MIN_VOL_FOR_ERR_ML) {
      float errPct = ((gravVolMl - cmdVolMl) / cmdVolMl) * 100.0f;
      if (errPct <= OCCLUSION_ERR_PCT) {
        enterFault(PumpState::FAULT_OCCLUSION, "Gravimetric under-delivery >15%");
      } else if (errPct >= OVERDOSE_ERR_PCT) {
        enterFault(PumpState::FAULT_OVERDOSE, "Gravimetric over-delivery >15%");
      }
    }
  }
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  float cmdVolMl = static_cast<float>(stepsDelivered) / STEPS_PER_ML;
  float gravVolMl = lastScaleGrams / FLUID_DENSITY_G_ML;
  float errPct = (cmdVolMl >= MIN_VOL_FOR_ERR_ML)
                     ? ((gravVolMl - cmdVolMl) / cmdVolMl) * 100.0f
                     : 0.0f;

  JsonDocument doc;
  doc["state"]            = stateName(state);
  doc["target_rate_ml_h"] = targetRateMlH;
  doc["actual_rate_ml_h"] = actualRateMlH;
  doc["cmd_volume_ml"]    = cmdVolMl;
  doc["grav_volume_ml"]   = gravVolMl;
  doc["grav_error_pct"]   = errPct;
  doc["hourly_volume_ml"] = hourlyVolumeMl;
  doc["scale_grams"]      = lastScaleGrams;
  doc["limit_ok"]         = (digitalRead(PIN_LIMIT) == LOW);
  doc["estop_ok"]         = (digitalRead(PIN_ESTOP) == LOW);

  char buf[512];
  size_t n = serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(topicTelemetry.c_str(), buf, n);
}

void updateOled() {
  float cmdVolMl = static_cast<float>(stepsDelivered) / STEPS_PER_ML;
  float gravVolMl = lastScaleGrams / FLUID_DENSITY_G_ML;
  float errPct = (cmdVolMl >= MIN_VOL_FOR_ERR_ML)
                     ? ((gravVolMl - cmdVolMl) / cmdVolMl) * 100.0f
                     : 0.0f;

  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println("LAB DOSING (EDU ONLY)");
  display.print("State: ");
  display.println(stateName(state));
  display.print("Rate : ");
  display.print(actualRateMlH, 1);
  display.print("/");
  display.print(targetRateMlH, 1);
  display.println(" mL/h");
  display.print("Cmd  : ");
  display.print(cmdVolMl, 2);
  display.println(" mL");
  display.print("Grav : ");
  display.print(gravVolMl, 2);
  display.println(" mL");
  display.print("Err  : ");
  display.print(errPct, 1);
  display.println(" %");
  display.display();
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_STEP, OUTPUT);
  pinMode(PIN_DIR, OUTPUT);
  pinMode(PIN_ENABLE, OUTPUT);
  pinMode(PIN_ALARM, OUTPUT);
  pinMode(PIN_LIMIT, INPUT_PULLUP);
  pinMode(PIN_ESTOP, INPUT_PULLUP);

  disableMotor();
  digitalWrite(PIN_DIR, HIGH);
  digitalWrite(PIN_ALARM, LOW);

  topicTelemetry = String("dosing/") + SECRET_MQTT_USER + "/telemetry";
  topicFault     = String("dosing/") + SECRET_MQTT_USER + "/fault";
  topicStatus    = String("dosing/") + SECRET_MQTT_USER + "/status";
  topicConfig    = String("dosing/") + SECRET_MQTT_USER + "/config";

  Wire.begin();
  display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  display.clearDisplay();
  display.display();

  scale.begin(PIN_HX_DT, PIN_HX_SCK);
  scale.set_scale(HX711_CAL_FACTOR);
  scale.tare();
  tareGrams = 0.0f;

  hourWindowStartMs = millis();
  ensureWifi();
  ensureMqtt();
}

void loop() {
  checkSafetyInterlocks();
  stepPumpNonBlocking();
  updateScaleAndCheckGravimetric();

  ensureWifi();
  ensureMqtt();
  mqtt.loop();

  unsigned long now = millis();
  if (now - lastTelemetryMs >= 2000) {
    lastTelemetryMs = now;
    publishTelemetry();
  }
  if (now - lastOledMs >= 500) {
    lastOledMs = now;
    updateOled();
  }
}
