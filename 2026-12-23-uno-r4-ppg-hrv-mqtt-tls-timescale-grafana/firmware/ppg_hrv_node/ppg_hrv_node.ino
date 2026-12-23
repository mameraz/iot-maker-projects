/*
 * Optical PPG Pulse-Wave & HRV Monitor — Arduino UNO R4 WiFi + MAX30102 + SSD1306
 *
 * Educational only — not a certified medical device. Do not use for clinical
 * diagnosis, patient monitoring, or treatment decisions.
 *
 * Libraries (Arduino Library Manager):
 *   - WiFiS3 (bundled with Arduino UNO R4 Boards core >= 1.2.0)
 *   - PubSubClient by Nick O'Leary
 *   - SparkFun MAX3010x Pulse and Proximity Sensor Library
 *   - Adafruit GFX Library
 *   - Adafruit SSD1306
 */

#include <Wire.h>
#include <WiFiS3.h>
#include <PubSubClient.h>
#include <MAX30105.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <math.h>
#include "arduino_secrets.h"

// ---------- Hardware & OLED ----------
constexpr int OLED_WIDTH  = 128;
constexpr int OLED_HEIGHT = 64;
constexpr uint8_t OLED_ADDR = 0x3C;

Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
MAX30105 particleSensor;

// ---------- Network & MQTT ----------
WiFiSSLClient net;
PubSubClient mqtt(net);

static const char* TOPIC_SUMMARY = "biomed/ppg/" DEVICE_ID "/summary";
static const char* TOPIC_STATUS  = "biomed/ppg/" DEVICE_ID "/status";

// ---------- PPG Signal Processing (100 Hz effective FIFO) ----------
constexpr uint32_t FINGER_IR_THRESHOLD = 45000;
constexpr uint16_t IBI_MIN_MS = 300;   // 200 BPM upper physiological bound
constexpr uint16_t IBI_MAX_MS = 2000;  // 30 BPM lower physiological bound
constexpr size_t   IBI_WINDOW = 30;    // rolling 30-beat HRV window

float dcEstimate = 0.0f;
float acFiltered = 0.0f;
float acPrev     = 0.0f;
float acPrev2    = 0.0f;
float acEnvelope = 100.0f;

float acMinWindow =  1e9f;
float acMaxWindow = -1e9f;
float dcSumWindow =  0.0f;
uint32_t sampleCountWindow = 0;

unsigned long lastBeatMs = 0;
uint16_t ibiRing[IBI_WINDOW];
size_t ibiCount = 0;
size_t ibiHead  = 0;

// Scrolling OLED sparkline (last 128 downsampled AC samples)
int8_t waveBuf[OLED_WIDTH];
uint8_t waveIdx = 0;
uint8_t waveDecim = 0;

// Latest computed metrics
bool  fingerPresent = false;
float latestBpm     = 0.0f;
float latestIbiMs   = 0.0f;
float latestRmssd   = 0.0f;
float latestSdnn    = 0.0f;
float latestPnn50   = 0.0f;
float latestPiPct   = 0.0f;

unsigned long lastPublishMs = 0;
unsigned long lastDisplayMs = 0;
unsigned long lastMqttRetry = 0;

void resetFingerState() {
  fingerPresent = false;
  ibiCount = 0;
  ibiHead = 0;
  lastBeatMs = 0;
  latestBpm = 0.0f;
  latestIbiMs = 0.0f;
  latestRmssd = 0.0f;
  latestSdnn = 0.0f;
  latestPnn50 = 0.0f;
  latestPiPct = 0.0f;
  acMinWindow = 1e9f;
  acMaxWindow = -1e9f;
  dcSumWindow = 0.0f;
  sampleCountWindow = 0;
}

uint16_t medianRecentIbi() {
  if (ibiCount == 0) return 0;
  size_t n = ibiCount < 5 ? ibiCount : 5;
  uint16_t tmp[5];
  for (size_t i = 0; i < n; ++i) {
    size_t idx = (ibiHead + IBI_WINDOW - 1 - i) % IBI_WINDOW;
    tmp[i] = ibiRing[idx];
  }
  for (size_t i = 1; i < n; ++i) {
    uint16_t key = tmp[i];
    int j = (int)i - 1;
    while (j >= 0 && tmp[j] > key) {
      tmp[j + 1] = tmp[j];
      --j;
    }
    tmp[j + 1] = key;
  }
  return tmp[n / 2];
}

void computeHrvMetrics() {
  if (ibiCount < 4) return;

  // Chronological copy of valid IBIs
  uint16_t vals[IBI_WINDOW];
  size_t start = (ibiCount == IBI_WINDOW) ? ibiHead : 0;
  double sum = 0.0;
  for (size_t i = 0; i < ibiCount; ++i) {
    vals[i] = ibiRing[(start + i) % IBI_WINDOW];
    sum += vals[i];
  }
  double meanIbi = sum / (double)ibiCount;
  latestBpm = (meanIbi > 0.0) ? (float)(60000.0 / meanIbi) : 0.0f;

  // SDNN (sample standard deviation of NN intervals)
  double varSum = 0.0;
  for (size_t i = 0; i < ibiCount; ++i) {
    double d = (double)vals[i] - meanIbi;
    varSum += d * d;
  }
  latestSdnn = (float)sqrt(varSum / (double)(ibiCount - 1));

  // RMSSD and pNN50 (successive differences)
  double sqDiffSum = 0.0;
  size_t nn50 = 0;
  size_t diffCount = ibiCount - 1;
  for (size_t i = 1; i < ibiCount; ++i) {
    double diff = (double)vals[i] - (double)vals[i - 1];
    sqDiffSum += diff * diff;
    if (fabs(diff) > 50.0) ++nn50;
  }
  latestRmssd = (float)sqrt(sqDiffSum / (double)diffCount);
  latestPnn50 = (float)(100.0 * (double)nn50 / (double)diffCount);
}

void processIrSample(uint32_t irRaw, unsigned long nowMs) {
  if (irRaw < FINGER_IR_THRESHOLD) {
    if (fingerPresent) resetFingerState();
    return;
  }

  if (!fingerPresent) {
    fingerPresent = true;
    dcEstimate = (float)irRaw;
    acFiltered = 0.0f;
    acPrev = 0.0f;
    acPrev2 = 0.0f;
    acEnvelope = 150.0f;
    lastBeatMs = 0;
  }

  // Exponential DC removal (alpha = 0.02 at 100 Hz -> ~0.32 Hz high-pass)
  dcEstimate = 0.98f * dcEstimate + 0.02f * (float)irRaw;
  // Invert AC so systolic peak points upward (more blood absorbs more IR)
  float acRaw = dcEstimate - (float)irRaw;
  // Simple low-pass smoothing (alpha = 0.25 -> ~4.5 Hz cutoff)
  acPrev2 = acPrev;
  acPrev  = acFiltered;
  acFiltered = 0.75f * acFiltered + 0.25f * acRaw;

  // Track peak-to-peak AC and DC for Perfusion Index
  if (acFiltered < acMinWindow) acMinWindow = acFiltered;
  if (acFiltered > acMaxWindow) acMaxWindow = acFiltered;
  dcSumWindow += dcEstimate;
  sampleCountWindow++;

  // Adaptive threshold envelope
  float absAc = fabsf(acFiltered);
  acEnvelope = (absAc > acEnvelope) ? (0.85f * acEnvelope + 0.15f * absAc)
                                    : (0.995f * acEnvelope + 0.005f * absAc);
  if (acEnvelope < 40.0f) acEnvelope = 40.0f;

  // Downsample 1:2 (50 Hz) for 128-px OLED sparkline (~2.5 s visible)
  if (++waveDecim >= 2) {
    waveDecim = 0;
    float norm = acFiltered / (acEnvelope * 1.4f);
    if (norm > 1.0f) norm = 1.0f;
    if (norm < -1.0f) norm = -1.0f;
    waveBuf[waveIdx] = (int8_t)(norm * 14.0f);
    waveIdx = (waveIdx + 1) % OLED_WIDTH;
  }

  // Local maximum peak detection with physiological refractory gating
  bool isPeak = (acPrev > acPrev2) && (acPrev >= acFiltered) && (acPrev > 0.55f * acEnvelope);
  if (isPeak) {
    if (lastBeatMs == 0) {
      lastBeatMs = nowMs;
    } else {
      unsigned long ibi = nowMs - lastBeatMs;
      if (ibi >= IBI_MIN_MS && ibi <= IBI_MAX_MS) {
        uint16_t med = medianRecentIbi();
        bool plausible = (med == 0) || (ibi >= (unsigned long)(med * 0.75f) && ibi <= (unsigned long)(med * 1.25f));
        if (plausible) {
          ibiRing[ibiHead] = (uint16_t)ibi;
          ibiHead = (ibiHead + 1) % IBI_WINDOW;
          if (ibiCount < IBI_WINDOW) ibiCount++;
          latestIbiMs = (float)ibi;
          computeHrvMetrics();
        }
        lastBeatMs = nowMs;
      } else if (ibi > IBI_MAX_MS) {
        lastBeatMs = nowMs;
      }
    }
  }
}

void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 10000) {
    delay(250);
  }
}

void ensureMqtt() {
  if (mqtt.connected()) return;
  unsigned long now = millis();
  if (now - lastMqttRetry < 5000) return;
  lastMqttRetry = now;

  if (WiFi.status() != WL_CONNECTED) return;

  String clientId = String("ppg-") + DEVICE_ID;
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASS, TOPIC_STATUS, 1, true, "offline")) {
    mqtt.publish(TOPIC_STATUS, "online", true);
    Serial.println("MQTT TLS connected");
  } else {
    Serial.print("MQTT connect failed, rc=");
    Serial.println(mqtt.state());
  }
}

void publishSummary() {
  if (!mqtt.connected()) return;

  if (fingerPresent && sampleCountWindow > 20) {
    float dcMean = dcSumWindow / (float)sampleCountWindow;
    float acP2P = acMaxWindow - acMinWindow;
    latestPiPct = (dcMean > 1.0f && acP2P > 0.0f) ? (100.0f * acP2P / dcMean) : 0.0f;
  } else if (!fingerPresent) {
    latestPiPct = 0.0f;
  }
  acMinWindow = 1e9f;
  acMaxWindow = -1e9f;
  dcSumWindow = 0.0f;
  sampleCountWindow = 0;

  char payload[320];
  snprintf(
    payload, sizeof(payload),
    "{\"device_id\":\"%s\",\"finger\":%s,\"bpm\":%.1f,\"ibi_ms\":%.1f,"
    "\"rmssd_ms\":%.1f,\"sdnn_ms\":%.1f,\"pnn50_pct\":%.1f,"
    "\"perfusion_index_pct\":%.2f,\"beats_in_window\":%u,\"rssi_dbm\":%d}",
    DEVICE_ID,
    fingerPresent ? "true" : "false",
    latestBpm,
    latestIbiMs,
    latestRmssd,
    latestSdnn,
    latestPnn50,
    latestPiPct,
    (unsigned)ibiCount,
    (int)WiFi.RSSI()
  );

  mqtt.publish(TOPIC_SUMMARY, payload, false);
}

void drawOled() {
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(1);

  display.setCursor(0, 0);
  if (!fingerPresent) {
    display.println("PPG/HRV (EDU ONLY)");
    display.setCursor(0, 14);
    display.println("Place finger gently");
    display.setCursor(0, 26);
    display.println("on MAX30102 sensor");
  } else {
    display.print("HR:");
    display.print(latestBpm, 0);
    display.print("bpm  PI:");
    display.print(latestPiPct, 1);
    display.println("%");

    display.setCursor(0, 11);
    display.print("RMSSD:");
    display.print(latestRmssd, 0);
    display.print(" SDNN:");
    display.print(latestSdnn, 0);

    // Draw scrolling PPG sparkline in bottom half (y = 32..62)
    const int baseY = 47;
    for (int x = 1; x < OLED_WIDTH; ++x) {
      int i0 = (waveIdx + x - 1) % OLED_WIDTH;
      int i1 = (waveIdx + x) % OLED_WIDTH;
      int y0 = constrain(baseY - waveBuf[i0], 26, 62);
      int y1 = constrain(baseY - waveBuf[i1], 26, 62);
      display.drawLine(x - 1, y0, x, y1, SSD1306_WHITE);
    }
  }

  display.display();
}

void setup() {
  Serial.begin(115200);
  Wire.begin();

  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    Serial.println("SSD1306 init failed");
  } else {
    display.clearDisplay();
    display.setTextSize(1);
    display.setTextColor(SSD1306_WHITE);
    display.setCursor(0, 0);
    display.println("Booting PPG/HRV...");
    display.display();
  }

  if (!particleSensor.begin(Wire, I2C_SPEED_FAST)) {
    Serial.println("MAX30102 not found on I2C (0x57)");
    while (true) delay(1000);
  }

  // 400 Hz internal / 4-sample average = 100 Hz FIFO rate, Red+IR mode
  particleSensor.setup(0x24, 4, 2, 400, 411, 4096);

  ensureWifi();
  net.setCACert(MQTT_CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
}

void loop() {
  ensureWifi();
  ensureMqtt();
  mqtt.loop();

  particleSensor.check();
  unsigned long now = millis();
  while (particleSensor.available()) {
    uint32_t ir = particleSensor.getFIFOIR();
    particleSensor.nextSample();
    processIrSample(ir, now);
  }

  if (now - lastDisplayMs >= 100) {
    lastDisplayMs = now;
    drawOled();
  }

  if (now - lastPublishMs >= 2000) {
    lastPublishMs = now;
    publishSummary();
  }
}
