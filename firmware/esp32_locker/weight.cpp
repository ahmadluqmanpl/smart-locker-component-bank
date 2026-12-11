#include "weight.h"
#include "config.h"
#include <HX711.h>
#include <Preferences.h>

namespace locker::weight {
namespace {
HX711 sensor;
Preferences store;
struct Inventory { uint8_t count; float grams[MAX_WEIGHT_ITEMS]; } items{};
float baseline = NAN, cycleBaseline = NAN, anchor = NAN;
uint32_t stableSince, closedAt, lastSample;
bool settling, alarm;
Purpose cyclePurpose;

void save() {
  if (store.putBytes("items", &items, sizeof(items)) != sizeof(items)) alarm = true;
}
void verify(float delta) {
  if (!isfinite(delta)) { alarm = true; return; }
  if (cyclePurpose == Purpose::None) {
    if (delta <= -WEIGHT_MIN_CHANGE_GRAMS) alarm = true;
  } else if (cyclePurpose == Purpose::Load) {
    if (delta < WEIGHT_MIN_CHANGE_GRAMS || items.count == MAX_WEIGHT_ITEMS) alarm = true;
    else { items.grams[items.count++] = delta; save(); }
  } else {
    // The API grants collection/clearance of the entire assigned order.
    float expected = 0;
    for (uint8_t i = 0; i < items.count; ++i) expected += items.grams[i];
    if (!items.count || delta > -WEIGHT_MIN_CHANGE_GRAMS || fabsf(delta + expected) > WEIGHT_TOLERANCE_GRAMS) alarm = true;
    else { items = {}; save(); }
  }
}
}
void start() {
  if (!ENABLE_WEIGHT_CHECK) return;
  // HX711 0.6.4's default reset waits for a conversion. Reset the chip
  // without reading it; tick() only samples after DOUT signals ready.
  sensor.begin(HX711_DAT_PIN, HX711_CLK_PIN, false, false);
  sensor.power_down();
  sensor.power_up();
  if (!store.begin("bench-weight", false)) { alarm = true; return; }
  if (store.isKey("items") && (store.getBytes("items", &items, sizeof(items)) != sizeof(items) || items.count > MAX_WEIGHT_ITEMS)) {
    items = {}; alarm = true;
  }
}
void open(Purpose purpose) {
  if (!ENABLE_WEIGHT_CHECK) return;
  if (settling) alarm = true;
  cyclePurpose = purpose; cycleBaseline = baseline; settling = false; anchor = NAN;
}
void close() {
  if (!ENABLE_WEIGHT_CHECK) return;
  settling = true; closedAt = millis(); anchor = NAN;
}
void tick(bool locked) {
  if (!ENABLE_WEIGHT_CHECK) return;
  uint32_t now = millis();
  if (settling && now - closedAt >= WEIGHT_TIMEOUT_MS) { alarm = true; settling = false; }
  if (!sensor.is_ready()) return;
  float grams = sensor.read() / CAL_FACTOR; // Only differences matter; no boot tare of a loaded locker.
  if (!locked || (settling && now - closedAt < WEIGHT_SETTLE_MS)) return;
  if (now - lastSample > WEIGHT_STABLE_MS) anchor = NAN;
  lastSample = now;
  if (!isfinite(anchor) || fabsf(grams - anchor) > WEIGHT_STABLE_GRAMS) {
    anchor = grams; stableSince = now; return;
  }
  if (now - stableSince < WEIGHT_STABLE_MS) return;
  if (settling) { verify(grams - cycleBaseline); settling = false; }
  else if (isfinite(baseline) && baseline - grams >= WEIGHT_MIN_CHANGE_GRAMS) alarm = true;
  baseline = grams;
}
bool warning() { return alarm; }
bool ready() { return !ENABLE_WEIGHT_CHECK || (!settling && !alarm && isfinite(baseline) && millis() - lastSample < WEIGHT_STABLE_MS); }
void clear() { if (ENABLE_WEIGHT_CHECK) { items = {}; alarm = false; save(); } }
void print() { Serial.printf("weightEnabled=%d baseline=%.1f cycleBaseline=%.1f batches=%u warning=%d\n", ENABLE_WEIGHT_CHECK, baseline, cycleBaseline, items.count, alarm); }
}
