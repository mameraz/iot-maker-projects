#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#define TRIG 9
#define ECHO 10
Adafruit_SSD1306 display(128, 64, &Wire, -1);

void setup() {
  Serial.begin(115200);
  pinMode(TRIG, OUTPUT);
  pinMode(ECHO, INPUT);
  if (!display.begin(SSD1306_SWITCHCAPVCC, 0x3C)) {
    Serial.println("OLED not found (try address 0x3D)");
    while (true);
  }
  display.setTextColor(SSD1306_WHITE);
}

float readCm() {
  digitalWrite(TRIG, LOW);  delayMicroseconds(2);
  digitalWrite(TRIG, HIGH); delayMicroseconds(10);
  digitalWrite(TRIG, LOW);
  long us = pulseIn(ECHO, HIGH, 30000);
  return us == 0 ? -1 : us * 0.0343 / 2;
}

void loop() {
  float cm = readCm();
  display.clearDisplay();
  display.setTextSize(1);
  display.setCursor(0, 0);
  display.println("Distance");
  display.setTextSize(2);
  display.setCursor(0, 20);
  if (cm < 0) display.println("No echo");
  else { display.print(cm, 1); display.println(" cm"); }
  display.display();
  Serial.println(cm);
  delay(200);
}
