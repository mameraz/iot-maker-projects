#include <WiFiS3.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "arduino_secrets.h"

const uint8_t TRIG_PIN = 9;
const uint8_t ECHO_PIN = 10;
const uint16_t METRICS_PORT = 9100;

Adafruit_SSD1306 display(128, 64, &Wire, -1);
WiFiServer server(METRICS_PORT);

float lastDistance = -1;
bool lastValid = false;
unsigned long readErrors = 0;
unsigned long scrapes = 0;
unsigned long authFailures = 0;
unsigned long lastReadMs = 0;

float pingOnceCm() {
  digitalWrite(TRIG_PIN, LOW);  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long us = pulseIn(ECHO_PIN, HIGH, 30000UL); // ~5 m max
  if (us == 0) return -1;
  return us * 0.0343f / 2.0f;
}

// Median of 5 pings to reject outliers
float readDistanceCm() {
  float v[5]; int n = 0;
  for (int i = 0; i < 5; i++) {
    float d = pingOnceCm();
    if (d > 2 && d < 400) v[n++] = d;
    delay(60); // let echoes die out
  }
  if (n == 0) return -1;
  for (int i = 1; i < n; i++) {           // insertion sort
    float k = v[i]; int j = i - 1;
    while (j >= 0 && v[j] > k) { v[j + 1] = v[j]; j--; }
    v[j + 1] = k;
  }
  return v[n / 2];
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("Connecting to "); Serial.println(SECRET_SSID);
  while (WiFi.begin(SECRET_SSID, SECRET_PASS) != WL_CONNECTED) {
    Serial.println("retrying in 5 s...");
    delay(5000);
  }
  // R4 can report 0.0.0.0 briefly after connecting
  unsigned long t0 = millis();
  while (WiFi.localIP() == IPAddress(0, 0, 0, 0) && millis() - t0 < 10000) delay(200);
  Serial.print("IP: "); Serial.println(WiFi.localIP());
}

void drawDisplay() {
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(1);
  display.setCursor(0, 0);
  display.print("Distance");
  display.setTextSize(3);
  display.setCursor(0, 14);
  if (lastValid) { display.print(lastDistance, 1); }
  else           { display.print("---"); }
  display.setTextSize(1);
  display.setCursor(104, 28); display.print("cm");
  display.setCursor(0, 46); display.print(WiFi.localIP());
  display.print(":"); display.print(METRICS_PORT);
  display.setCursor(0, 56); display.print("RSSI "); display.print(WiFi.RSSI()); display.print(" dBm");
  display.display();
}

String buildMetrics() {
  String m;
  m.reserve(900);
  m += "# HELP iot_distance_cm Median HC-SR04 distance in centimeters.\n# TYPE iot_distance_cm gauge\n";
  m += "iot_distance_cm " + String(lastValid ? lastDistance : 0.0f, 1) + "\n";
  m += "# HELP iot_distance_valid 1 if the last reading was valid.\n# TYPE iot_distance_valid gauge\n";
  m += "iot_distance_valid " + String(lastValid ? 1 : 0) + "\n";
  m += "# HELP iot_read_errors_total Failed sensor readings.\n# TYPE iot_read_errors_total counter\n";
  m += "iot_read_errors_total " + String(readErrors) + "\n";
  m += "# HELP iot_wifi_rssi_dbm Wi-Fi signal strength.\n# TYPE iot_wifi_rssi_dbm gauge\n";
  m += "iot_wifi_rssi_dbm " + String(WiFi.RSSI()) + "\n";
  m += "# HELP iot_uptime_seconds Seconds since boot.\n# TYPE iot_uptime_seconds gauge\n";
  m += "iot_uptime_seconds " + String(millis() / 1000UL) + "\n";
  m += "# HELP iot_scrapes_total Successful scrapes served.\n# TYPE iot_scrapes_total counter\n";
  m += "iot_scrapes_total " + String(scrapes) + "\n";
  m += "# HELP iot_auth_failures_total Rejected requests.\n# TYPE iot_auth_failures_total counter\n";
  m += "iot_auth_failures_total " + String(authFailures) + "\n";
  return m;
}

void handleClient(WiFiClient &client) {
  client.setTimeout(1000);
  String requestLine = client.readStringUntil('\n');
  bool authorized = false;
  const String expected = String("Authorization: Basic ") + SECRET_METRICS_BASIC;

  // Read headers until blank line
  while (client.connected()) {
    String h = client.readStringUntil('\n');
    h.trim();
    if (h.length() == 0) break;
    if (h.equalsIgnoreCase(expected) || h == expected) authorized = true;
  }

  if (!requestLine.startsWith("GET /metrics")) {
    client.println("HTTP/1.1 404 Not Found");
    client.println("Connection: close");
    client.println();
  } else if (!authorized) {
    authFailures++;
    client.println("HTTP/1.1 401 Unauthorized");
    client.println("WWW-Authenticate: Basic realm=\"metrics\"");
    client.println("Connection: close");
    client.println();
  } else {
    scrapes++;
    String body = buildMetrics();
    client.println("HTTP/1.1 200 OK");
    client.println("Content-Type: text/plain; version=0.0.4");
    client.print("Content-Length: "); client.println(body.length());
    client.println("Connection: close");
    client.println();
    client.print(body);
  }
  delay(5);
  client.stop();
}

void setup() {
  Serial.begin(115200);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  if (!display.begin(SSD1306_SWITCHCAPVCC, 0x3C)) {
    Serial.println("SSD1306 not found (try 0x3D)");
  }
  display.clearDisplay(); display.display();
  connectWiFi();
  server.begin();
}

void loop() {
  connectWiFi(); // reconnects if dropped

  if (millis() - lastReadMs >= 1000) {
    lastReadMs = millis();
    float d = readDistanceCm();
    if (d < 0) { lastValid = false; readErrors++; }
    else       { lastValid = true; lastDistance = d; }
    drawDisplay();
  }

  WiFiClient client = server.available();
  if (client) handleClient(client);
}
