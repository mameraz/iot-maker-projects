#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <sys/time.h>
#include <time.h>
#include "secrets.h"

constexpr int PIN_ECG = 34, PIN_LOP = 32, PIN_LOM = 33;
constexpr int FS = 250;          // Hz
constexpr int N  = FS;           // 1 s per batch

struct Batch { int64_t t0_ms; uint8_t leadsOff; uint16_t s[N]; };
static Batch bufs[2], local;
static QueueHandle_t q;

WiFiClientSecure net;
PubSubClient mqtt(net);
char rawTopic[48], statusTopic[48];
static char payload[2048];

int64_t nowMs() {
  struct timeval tv; gettimeofday(&tv, nullptr);
  return (int64_t)tv.tv_sec * 1000 + tv.tv_usec / 1000;
}

// Sampler on core 1 with drift-free 4 ms ticks (Arduino-ESP32 tick = 1 ms)
void samplerTask(void*) {
  int b = 0, i = 0; uint8_t lo = 0;
  TickType_t last = xTaskGetTickCount();
  for (;;) {
    vTaskDelayUntil(&last, pdMS_TO_TICKS(1000 / FS));
    if (i == 0) { bufs[b].t0_ms = nowMs(); lo = 0; }
    bool off = digitalRead(PIN_LOP) || digitalRead(PIN_LOM);
    lo |= off;
    bufs[b].s[i++] = off ? 0 : analogRead(PIN_ECG);
    if (i == N) { bufs[b].leadsOff = lo; xQueueSend(q, &b, 0); b ^= 1; i = 0; }
  }
}

void connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) { delay(300); Serial.print('.'); }
  Serial.printf("\nWi-Fi OK %s\n", WiFi.localIP().toString().c_str());
}

void ensureMqtt() {
  while (!mqtt.connected()) {
    Serial.print("MQTT TLS connect... ");
    if (mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS, statusTopic, 1, true, "offline")) {
      mqtt.publish(statusTopic, "online", true);
      Serial.println("ok");
    } else {
      Serial.printf("failed rc=%d\n", mqtt.state());
      delay(2000);
    }
  }
}

void publishBatch(const Batch& b) {
  int n = snprintf(payload, sizeof(payload), "{\"t0\":%lld,\"fs\":%d,\"lo\":%u,\"s\":[",
                   (long long)b.t0_ms, FS, b.leadsOff);
  for (int i = 0; i < N && n < (int)sizeof(payload) - 8; i++)
    n += snprintf(payload + n, sizeof(payload) - n, i ? ",%u" : "%u", b.s[i]);
  n += snprintf(payload + n, sizeof(payload) - n, "]}");
  if (!mqtt.publish(rawTopic, (const uint8_t*)payload, n, false)) Serial.println("publish failed");
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_LOP, INPUT); pinMode(PIN_LOM, INPUT);
  analogReadResolution(12);
  snprintf(rawTopic, sizeof(rawTopic), "ecg/%s/raw", DEVICE_ID);
  snprintf(statusTopic, sizeof(statusTopic), "ecg/%s/status", DEVICE_ID);

  connectWiFi();
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");   // UTC; TLS also needs valid time
  while (time(nullptr) < 1700000000) delay(200);

  net.setCACert(CA_CERT);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(2200);   // default 256 is too small for a 1 s batch
  mqtt.setKeepAlive(30);

  q = xQueueCreate(2, sizeof(int));
  xTaskCreatePinnedToCore(samplerTask, "ecg", 4096, nullptr, 3, nullptr, 1);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWiFi();
  ensureMqtt();
  mqtt.loop();
  int idx;
  if (xQueueReceive(q, &idx, pdMS_TO_TICKS(10)) == pdTRUE) {
    memcpy(&local, &bufs[idx], sizeof(Batch));  // copy within the 1 s before the sampler reuses it
    publishBatch(local);
  }
}
