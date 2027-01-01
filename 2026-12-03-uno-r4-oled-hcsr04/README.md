# Arduino UNO R4 WiFi distance display (SSD1306 + HC-SR04)


> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.

I see an Arduino UNO R4 WiFi with a small I2C OLED display and an HC-SR04 ultrasonic distance sensor on a breadboard. The R4 WiFi has built-in Wi-Fi, so it can send readings to MQTT or InfluxDB without extra hardware. Here's a copy-and-paste sketch that shows the distance on the OLED.

Standard wiring, which you should check against yours:
- OLED: VCC to 5V (or 3.3V), GND to GND, SDA to A4 (SDA), SCL to A5 (SCL)
- HC-SR04: VCC to 5V, GND to GND, TRIG to D9, ECHO to D10

Install the libraries `Adafruit SSD1306` and `Adafruit GFX` from the Library Manager, then upload:

See [`distance_oled/distance_oled.ino`](distance_oled/distance_oled.ino).

If you like, I can add Wi-Fi and MQTT next so it feeds Grafana. The sensor could also become a contactless patient-distance or room-occupancy monitor.
