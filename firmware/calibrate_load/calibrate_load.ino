#include <Arduino.h>
#include <HX711.h>

constexpr byte HX711_DAT_PIN = 32, HX711_CLK_PIN = 33;
HX711 scale;
float zeroCounts;
bool tared;
void help() { Serial.println("Empty platform: t. Add known mass: enter grams. h: help. Use newline."); }
void setup() {
  Serial.begin(115200);
  scale.begin(HX711_DAT_PIN, HX711_CLK_PIN);
  help();
}
void loop() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  if (cmd == "h") { help(); return; }
  if (!scale.wait_ready_timeout(1000)) { Serial.println("HX711 not ready"); return; }
  if (cmd == "t") {
    zeroCounts = scale.read_average(10);
    tared = true;
    Serial.println("Tared. Add known mass and enter grams.");
    return;
  }
  char* end;
  float grams = strtof(cmd.c_str(), &end);
  if (!tared || *end || !isfinite(grams) || grams <= 0) { help(); return; }
  Serial.printf("CAL_FACTOR = %.4f counts/gram\n", (scale.read_average(10) - zeroCounts) / grams);
}
