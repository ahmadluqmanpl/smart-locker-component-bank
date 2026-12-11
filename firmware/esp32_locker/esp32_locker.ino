/*
 * FTKEK Smart Locker — classic ESP32 DevKit V1 (30/38 pin)
 * Libraries: MFRC522, U8g2, HX711, ArduinoJson 7. Arduino-ESP32 3.x.
 * Signal                 GPIO / connection
 * MFRC522 SCK/MISO/MOSI  18 / 19 / 23 (VSPI)
 * MFRC522 CS (SDA)/RST   5 / 4; VCC 3.3 V, GND; IRQ unused
 * SH1106 OLED SDA/SCL    22 / 21 (bench swap); VCC 3.3 V, GND, 0x3C
 * Single relay IN       13; default active HIGH; 3.3 V-compatible input
 * Lock built-in switch  14; INPUT_PULLUP, LOW locked, HIGH unlocked
 * Passive buzzer        27; tone/noTone, suitable driver if needed
 * HX711 DAT/CLK         32 / 33; 3.3 V-compatible logic, load cell to HX711
 *
 * One 12 V fail-secure lock: fused +12 V to relay COM, NO to coil positive,
 * coil negative to 12 V return. Flyback diode cathode to coil positive.
 * Feedback pair is a dry contact to GPIO14/GND, isolated from coil wiring.
 * Set relay OFF before OUTPUT; external inactive bias required during reset.
 * Never wire 12 V or 5 V logic to GPIO. Bench tests and Pi deployment pending.
 */
#include "locker_controller.h"

void setup() {
  locker::start();
}

void loop() {
  locker::tick();
}
