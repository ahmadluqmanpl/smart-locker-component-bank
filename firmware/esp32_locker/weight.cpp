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
// Runtime switch driven by the server; ENABLE_WEIGHT_CHECK is only the boot default.
bool enabled = ENABLE_WEIGHT_CHECK;
// NVS-backed calibration: raw counts at zero load, and counts per gram.
float zeroCounts = 0, factor = CAL_FACTOR;
Purpose cyclePurpose;
// Portal calibration is queued and sampled on a later tick: the HX711 conversion
// may have been consumed by tick() just before the command reply arrived.
enum class Request : uint8_t { None, Tare, Calibrate };
Request request = Request::None;
float requestGrams = 0, requestFactor = 0;
bool requestDone = false, requestOk = false;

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
  // Initialise the sensor and persisted state regardless of the sampling switch:
  // the server may enable weight checking later via setEnabled(true).
  // HX711 0.6.4's default reset waits for a conversion. Reset the chip
  // without reading it; tick() only samples after DOUT signals ready.
  sensor.begin(HX711_DAT_PIN, HX711_CLK_PIN, false, false);
  sensor.power_down();
  sensor.power_up();
  if (!store.begin("bench-weight", false)) { alarm = true; return; }
  zeroCounts = store.getFloat("zero", 0);
  factor = store.getFloat("cal", CAL_FACTOR);
  // Signed counts per gram are valid: valid wiring can invert the raw counts.
  if (!isfinite(factor) || factor == 0) factor = CAL_FACTOR;
  if (store.isKey("items") && (store.getBytes("items", &items, sizeof(items)) != sizeof(items) || items.count > MAX_WEIGHT_ITEMS)) {
    items = {}; alarm = true;
  }
}
void open(Purpose purpose) {
  if (!enabled) return;
  if (settling) alarm = true;
  cyclePurpose = purpose; cycleBaseline = baseline; settling = false; anchor = NAN;
}
void close() {
  if (!enabled) return;
  settling = true; closedAt = millis(); anchor = NAN;
}
// A queued tare/calibrate is sampled once the HX711 signals a ready conversion.
// It runs before the sampling switch check so calibration also works while the
// advisory weight check is off.
void serviceRequest() {
  if (request == Request::None || requestDone || !sensor.is_ready()) return;
  if (request == Request::Tare) {
    zeroCounts = sensor.read_average(10);
    store.putFloat("zero", zeroCounts);
    baseline = anchor = NAN;
    settling = false;
    alarm = false;
    requestOk = true;
  } else {
    float raw = sensor.read_average(10);
    float candidate = (raw - zeroCounts) / requestGrams;
    // Validate the candidate before replacing the current factor.
    if (fabsf(raw - zeroCounts) >= 1.0f && isfinite(candidate) && candidate != 0) {
      factor = candidate;
      store.putFloat("cal", factor);
      baseline = anchor = NAN;
      settling = false;
      alarm = false;
      requestOk = true;
      requestFactor = factor;
    } else {
      requestOk = false;
    }
  }
  requestDone = true;
}

void tick(bool locked) {
  serviceRequest();
  if (!enabled) return;
  uint32_t now = millis();
  if (settling && now - closedAt >= WEIGHT_TIMEOUT_MS) { alarm = true; settling = false; }
  if (!sensor.is_ready()) return;
  float grams = (sensor.read() - zeroCounts) / factor; // Only differences matter; no boot tare of a loaded locker.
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
// Called from the status reply: the portal owns this switch per bay.
void setEnabled(bool on) {
  if (on == enabled) return;
  enabled = on;
  settling = false;
  alarm = false;
  baseline = anchor = NAN;
  Serial.printf("weight check %s\n", on ? "enabled" : "disabled");
}

// Portal-driven calibration: queue the request here and sample it on a later
// tick (see serviceRequest()), so a conversion already consumed by tick() does
// not make a healthy sensor look unavailable. Results are read via takeResult().
bool requestTare() {
  if (request != Request::None) return false;
  request = Request::Tare;
  requestGrams = 0;
  requestDone = requestOk = false;
  requestFactor = 0;
  return true;
}

bool requestCalibrate(float grams) {
  if (request != Request::None || !(grams > 0) || !isfinite(grams)) return false;
  request = Request::Calibrate;
  requestGrams = grams;
  requestDone = requestOk = false;
  requestFactor = 0;
  return true;
}

bool takeResult(bool& ok, float& factorOut) {
  if (request == Request::None || !requestDone) return false;
  ok = requestOk;
  factorOut = requestFactor;
  request = Request::None;
  requestDone = requestOk = false;
  requestFactor = 0;
  return true;
}

bool warning() { return enabled && alarm; }
bool ready() { return !enabled || (!settling && !alarm && isfinite(baseline) && millis() - lastSample < WEIGHT_STABLE_MS); }
void clear() { if (enabled) { items = {}; alarm = false; save(); } }
void print() { Serial.printf("weightEnabled=%d baseline=%.1f cycleBaseline=%.1f batches=%u warning=%d\n", (int)enabled, baseline, cycleBaseline, items.count, alarm); }
}
