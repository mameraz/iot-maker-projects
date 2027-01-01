/*
  EMG muscle-activity node: ESP32 + MyoWare 2.0 Muscle Sensor
  - 1 kHz sampling of ENV + RAW on ADC1 in a FreeRTOS task
  - 100 ms windows -> envelope mean/peak, raw RMS, % of MVC
  - Rest/MVC calibration (BOOT button or MQTT "calibrate"), stored in NVS
  - Contraction (rep) detection with hysteresis
  - MQTT over TLS (CA-pinned), username/password, LWT, retained status

  EDUCATIONAL ONLY. Not a certified medical device. Run on battery power only
  while electrodes are on skin (see README electrical-safety note).
*/
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Preferences.h>
#include <math.h>
#include "secrets.h"   // copy secrets.h.example -> secrets.h (gitignored)

constexpr int PIN_ENV = 34;                 // MyoWare ENV -> ADC1_CH6
constexpr int PIN_RAW = 35;                 // MyoWare RAW -> ADC1_CH7
constexpr int PIN_BTN = 0;                  // BOOT button, active LOW
constexpr int PIN_LED = 2;                  // on-board LED (most DevKitC boards)
constexpr uint16_t WINDOW_SAMPLES = 100;    // 100 x 1 ms = 100 ms window
constexpr float ON_PCT = 20.0f;             // contraction onset, % MVC
constexpr float OFF_PCT = 10.0f;            // contraction offset, % MVC
constexpr float MIN_SPAN_MV = 50.0f;        // MVC must exceed rest by this much
constexpr uint32_t CAL_PHASE_MS = 3000;

struct WindowStats { uint32_t ms; float envMean; float envPeak; float rawRms; };

QueueHandle_t winQueue;
WiFiClientSecure tls;
PubSubClient mqtt(tls);
Preferences prefs;

char tMetrics[64], tEvents[64], tStatus[64], tCmd[64];

float baselineMv = 0, mvcMv = 0;
bool calibrated = false;
enum CalPhase { CAL_IDLE, CAL_REST, CAL_MVC };
CalPhase calPhase = CAL_IDLE;
uint32_t calPhaseStart = 0;
double calSum = 0;
uint32_t calCount = 0;
float calBase = 0, calMax = 0;

bool active = false;
uint32_t onsetMs = 0;
float burstPeak = 0;
uint32_t reps = 0;
volatile bool calRequested = false;
uint32_t lastMqttTry = 0;

void publishStatus(const char* state) {
  Serial.printf("[status] %s\n", state);
  if (!mqtt.connected()) return;
  char b[160];
  snprintf(b, sizeof b,
           "{\"state\":\"%s\",\"calibrated\":%s,\"baseline_mv\":%.1f,\"mvc_mv\":%.1f}",
           state, calibrated ? "true" : "false", baselineMv, mvcMv);
  mqtt.publish(tStatus, b, true);
}

// Runs on core 1 at higher priority than loop(); only this task touches the ADC.
void samplerTask(void*) {
  TickType_t last = xTaskGetTickCount();
  double envSum = 0, rawSum = 0, rawSq = 0;
  float envPeak = 0;
  uint16_t n = 0;
  for (;;) {
    vTaskDelayUntil(&last, pdMS_TO_TICKS(1));
    float env = (float)analogReadMilliVolts(PIN_ENV);
    float raw = (float)analogReadMilliVolts(PIN_RAW);
    envSum += env;
    if (env > envPeak) envPeak = env;
    rawSum += raw;
    rawSq += (double)raw * raw;
    if (++n >= WINDOW_SAMPLES) {
      WindowStats w;
      w.ms = millis();
      w.envMean = envSum / n;
      w.envPeak = envPeak;
      double mean = rawSum / n;
      double var = rawSq / n - mean * mean;      // RAW is centred at Vs/2: RMS of AC part
      w.rawRms = var > 0 ? sqrt(var) : 0;
      xQueueSend(winQueue, &w, 0);               // drop the window if loop() is busy
      envSum = rawSum = rawSq = 0;
      envPeak = 0;
      n = 0;
    }
  }
}

void startCalibration() {
  calPhase = CAL_REST;
  calPhaseStart = millis();
  calSum = 0;
  calCount = 0;
  calMax = 0;
  active = false;
  digitalWrite(PIN_LED, LOW);
  Serial.println("Calibration: RELAX the muscle for 3 s");
  publishStatus("cal_rest");
}

void runCalibration(const WindowStats& w) {
  if (calPhase == CAL_REST) {
    calSum += w.envMean;
    calCount++;
    if (w.ms - calPhaseStart >= CAL_PHASE_MS) {
      calBase = calCount ? calSum / calCount : 0;
      calPhase = CAL_MVC;
      calPhaseStart = w.ms;
      calMax = 0;
      Serial.println("Calibration: CONTRACT as hard as you comfortably can for 3 s");
      publishStatus("cal_mvc");
    }
  } else if (calPhase == CAL_MVC) {
    if (w.envMean > calMax) calMax = w.envMean;
    if (w.ms - calPhaseStart >= CAL_PHASE_MS) {
      calPhase = CAL_IDLE;
      if (calMax > calBase + MIN_SPAN_MV) {
        baselineMv = calBase;
        mvcMv = calMax;
        calibrated = true;
        prefs.putFloat("base", baselineMv);
        prefs.putFloat("mvc", mvcMv);
        publishStatus("calibrated");
      } else {
        publishStatus("cal_failed");   // keep previous calibration, if any
      }
    }
  }
}

void detectContraction(uint32_t ms, float pct) {
  if (!active && pct >= ON_PCT) {
    active = true;
    onsetMs = ms;
    burstPeak = pct;
    digitalWrite(PIN_LED, HIGH);
  } else if (active) {
    if (pct > burstPeak) burstPeak = pct;
    if (pct <= OFF_PCT) {
      active = false;
      digitalWrite(PIN_LED, LOW);
      reps++;
      if (mqtt.connected()) {
        char b[120];
        snprintf(b, sizeof b, "{\"rep\":%lu,\"duration_ms\":%lu,\"peak_pct\":%.1f}",
                 (unsigned long)reps, (unsigned long)(ms - onsetMs), burstPeak);
        mqtt.publish(tEvents, b);
      }
    }
  }
}

void handleWindow(const WindowStats& w) {
  if (calPhase != CAL_IDLE) runCalibration(w);
  float pct = NAN;
  if (calibrated) {
    pct = 100.0f * (w.envMean - baselineMv) / (mvcMv - baselineMv);
    if (pct < 0) pct = 0;
    if (calPhase == CAL_IDLE) detectContraction(w.ms, pct);
  }
  if (!mqtt.connected()) return;
  char b[220];
  int len = snprintf(b, sizeof b,
                     "{\"env_mv\":%.1f,\"env_peak_mv\":%.1f,\"raw_rms_mv\":%.1f,"
                     "\"active\":%d,\"reps\":%lu,\"rssi\":%d",
                     w.envMean, w.envPeak, w.rawRms, active ? 1 : 0,
                     (unsigned long)reps, (int)WiFi.RSSI());
  if (!isnan(pct)) len += snprintf(b + len, sizeof b - len, ",\"pct_mvc\":%.1f", pct);
  snprintf(b + len, sizeof b - len, "}");
  mqtt.publish(tMetrics, b);
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  String cmd;
  for (unsigned int i = 0; i < len; i++) cmd += (char)payload[i];
  cmd.trim();
  if (cmd == "calibrate") calRequested = true;
  else if (cmd == "reset_reps") reps = 0;
}

void maintainLinks() {
  if (WiFi.status() != WL_CONNECTED) return;          // WiFi auto-reconnects
  if (!mqtt.connected() && millis() - lastMqttTry > 5000) {
    lastMqttTry = millis();
    if (mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS, tStatus, 1, true, "{\"state\":\"offline\"}")) {
      mqtt.subscribe(tCmd);
      publishStatus(calibrated ? "online_calibrated" : "online_uncalibrated");
    } else {
      Serial.printf("MQTT connect failed, rc=%d\n", mqtt.state());
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_BTN, INPUT_PULLUP);
  pinMode(PIN_LED, OUTPUT);
  analogReadResolution(12);

  snprintf(tMetrics, sizeof tMetrics, "emg/%s/metrics", DEVICE_ID);
  snprintf(tEvents, sizeof tEvents, "emg/%s/events", DEVICE_ID);
  snprintf(tStatus, sizeof tStatus, "emg/%s/status", DEVICE_ID);
  snprintf(tCmd, sizeof tCmd, "emg/%s/cmd", DEVICE_ID);

  prefs.begin("emg", false);
  baselineMv = prefs.getFloat("base", 0);
  mvcMv = prefs.getFloat("mvc", 0);
  calibrated = mvcMv > baselineMv + MIN_SPAN_MV;

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);

  tls.setCACert(MQTT_CA_CERT);                         // verify broker cert + hostname
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMessage);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(30);

  winQueue = xQueueCreate(32, sizeof(WindowStats));   // ~3 s of slack during TLS handshakes
  xTaskCreatePinnedToCore(samplerTask, "emg-sampler", 4096, nullptr, 5, nullptr, 1);
  Serial.println(calibrated ? "Loaded calibration from NVS" : "Not calibrated: press BOOT");
}

void loop() {
  maintainLinks();
  mqtt.loop();

  static bool lastBtn = HIGH;
  static uint32_t lastEdge = 0;
  bool btn = digitalRead(PIN_BTN);
  if (lastBtn == HIGH && btn == LOW && millis() - lastEdge > 300) {
    lastEdge = millis();
    calRequested = true;
  }
  lastBtn = btn;

  if (calRequested && calPhase == CAL_IDLE) {
    calRequested = false;
    startCalibration();
  }

  WindowStats w;
  while (xQueueReceive(winQueue, &w, pdMS_TO_TICKS(5)) == pdTRUE) handleWindow(w);
}
