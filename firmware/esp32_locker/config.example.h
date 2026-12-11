#pragma once
#include <stdint.h>

// Copy to config.h (Git-ignored) and replace all placeholders.
constexpr char WIFI_SSID[] = "YOUR_2_4_GHZ_WIFI_SSID";
constexpr char WIFI_PASSWORD[] = "YOUR_WIFI_PASSWORD";
// Use the Pi's URL on the trusted locker network; no trailing slash.
constexpr char SERVER_BASE_URL[] = "http://<PI_LOCAL_IP>:5000";
constexpr char DEVICE_ID[] = "FTKEK-ESP32-01";  // Match server ESP32_DEVICE_ID
constexpr char ESP32_API_KEY[] = "replace-with-random-device-key";  // Match server ESP32_API_KEY

// Offline maintenance fallback: add uppercase hex staff UIDs only if needed.
// The empty string matches no card. Remove retired cards from this list as well as the portal.
constexpr const char* MAINTENANCE_STAFF_UIDS[] = {""};

constexpr uint8_t OLED_I2C_ADDR = 0x3C;
// 0: bench SH1106; 1: alternative SSD1306, same 128x64 I2C wiring.
#define OLED_USE_SSD1306 0
constexpr uint8_t SS_PIN = 5;
constexpr uint8_t RST_PIN = 4;
constexpr uint8_t OLED_SDA = 22;
constexpr uint8_t OLED_SCL = 21;
constexpr uint8_t RELAY_PIN = 13;
constexpr bool RELAY_ACTIVE_LOW = false;
constexpr uint8_t LOCK_STATUS_PIN = 14;
constexpr bool UNLOCKED_IS_LOW = false;
constexpr uint8_t BUZZER_PIN = 27;
constexpr uint8_t HX711_DAT_PIN = 32;
constexpr uint8_t HX711_CLK_PIN = 33;
// Match server ESP32_READER_LOCKER_ID and include this wired bay in COMMISSIONED_LOCKERS.
constexpr char ACTIVE_LOCKER_ID[] = "L01";
constexpr bool ENABLE_WEIGHT_CHECK = true;
constexpr float CAL_FACTOR = 1198.072f; // Raw counts per gram; calibrate before use.
constexpr float WEIGHT_STABLE_GRAMS = 2.0f;
constexpr float WEIGHT_MIN_CHANGE_GRAMS = 5.0f;
constexpr float WEIGHT_TOLERANCE_GRAMS = 5.0f;
constexpr uint32_t WEIGHT_STABLE_MS = 1500;
constexpr uint32_t WEIGHT_SETTLE_MS = 2500;
constexpr uint32_t WEIGHT_TIMEOUT_MS = 10000;
constexpr uint8_t MAX_WEIGHT_ITEMS = 16; // Local load-batch weights, not catalogue SKUs.

constexpr uint32_t HTTP_TIMEOUT_MS = 5000;       // Both connect and read
constexpr uint32_t HEARTBEAT_MS = 15000;
constexpr uint32_t WIFI_RECONNECT_MS = 10000;
constexpr uint32_t LOCK_DEBOUNCE_MS = 250;
constexpr uint32_t DOOR_AJAR_MS = 30000;
constexpr uint32_t AJAR_REPEAT_MS = 10000;
constexpr uint32_t RFID_POLL_MS = 80;
constexpr uint32_t RETRY_FIRST_MS = 1000;
constexpr uint32_t RETRY_MAX_MS = 15000;
constexpr uint32_t AUTHORIZATION_WINDOW_MS = 30000;  // Match server AUTHORIZATION_WINDOW_SECONDS
constexpr uint32_t SCAN_MAX_AGE_MS = 12000;
constexpr uint32_t MAX_UNLOCK_MS = 3000;         // Reject larger grants; verify hardware rating
