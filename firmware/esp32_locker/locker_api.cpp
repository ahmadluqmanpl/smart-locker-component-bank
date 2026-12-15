#include "locker_api.h"
#include "config.h"
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <esp_random.h>
#include <memory>

namespace locker {
const char* const codes[LOCK_COUNT] = {"L01", "L02", "L03", "L04"};
namespace {
QueueHandle_t requests;
QueueHandle_t results;

uint8_t lockerIndex(const char* code) {
  if (code) for (uint8_t i = 0; i < LOCK_COUNT; ++i) if (!strcmp(code, codes[i])) return i;
  return NO_LOCK;
}

bool token(JsonVariantConst value, const char* expected) {
  JsonString text = value.as<JsonString>();
  return text && text.size() == strlen(expected) && !memcmp(text.c_str(), expected, text.size());
}

bool sessionId(JsonVariantConst value, char (&out)[UUID_SIZE]) {
  JsonString text = value.as<JsonString>();
  if (!text || text.size() != UUID_SIZE - 1 || !validUuid(text.c_str())) return false;
  memcpy(out, text.c_str(), UUID_SIZE);
  return true;
}

bool displayLine(JsonVariantConst value, char (&out)[22]) {
  JsonString text = value.as<JsonString>();
  if (!text || text.size() == 0) return false;
  size_t n = min(text.size(), sizeof(out) - 1);
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = text.c_str()[i];
    out[i] = c >= 32 && c <= 126 ? c : '?';
  }
  out[n] = '\0';
  return true;
}

void staffUids(JsonArrayConst list, Reply& reply) {
  if (list.isNull()) return;  // Older servers leave the cache untouched.
  size_t used = 0;
  for (JsonVariantConst item : list) {
    JsonString uid = item.as<JsonString>();
    if (!uid || (uid.size() != 8 && uid.size() != 14 && uid.size() != 20) ||
        strspn(uid.c_str(), "0123456789ABCDEF") != uid.size() ||
        used + uid.size() + 1 >= sizeof(reply.staffUids)) return;
    memcpy(reply.staffUids + used, uid.c_str(), uid.size());
    used += uid.size();
    reply.staffUids[used++] = '\n';
  }
  reply.staffUids[used] = '\0';
  reply.hasStaffUids = true;
}

constexpr const char* bayTokens[] = {"UNKNOWN", "AVAILABLE", "RESERVED_FOR_LOADING", "OCCUPIED", "OCCUPIED_EXPIRED"};

BayState bayState(JsonVariantConst value) {
  for (uint8_t i = 1; i < sizeof(bayTokens) / sizeof(bayTokens[0]); ++i) {
    if (token(value, bayTokens[i])) return static_cast<BayState>(i);
  }
  return BayState::Unknown;
}

bool statusReply(JsonDocument& doc, const Request& request, Reply& reply) {
  JsonArrayConst lockers = doc["lockers"].as<JsonArrayConst>();
  if (lockers.size() != LOCK_COUNT) return false;
  uint8_t seen = 0;
  for (JsonObjectConst entry : lockers) {
    uint8_t idx = lockerIndex(entry["locker_id"].as<const char*>());
    if (idx == NO_LOCK || (seen & (1U << idx)) || !entry["inspection_required"].is<bool>() ||
        !entry["sessions"].is<JsonArrayConst>()) return false;
    seen |= 1U << idx;
    reply.bayStates[idx] = bayState(entry["bay_state"]);
    if (entry["inspection_fault"].is<bool>()) {
      reply.serverFaultKnownMask |= 1U << idx;
      if (entry["inspection_fault"].as<bool>()) reply.serverFaultMask |= 1U << idx;
    }
    if (entry["weight_check_enabled"].is<bool>()) {
      reply.weightCheckKnownMask |= 1U << idx;
      if (entry["weight_check_enabled"].as<bool>()) reply.weightCheckMask |= 1U << idx;
    }
    if (entry["inspection_required"].as<bool>()) reply.inspectMask |= 1U << idx;
    JsonArrayConst sessions = entry["sessions"].as<JsonArrayConst>();
    if (sessions.size() > 1) return false;
    if (sessions.size() == 1) {
      if (!sessionId(sessions[0]["access_session_id"], reply.activeSession[idx]) ||
          (!token(sessions[0]["state"], "AUTHORIZED") && !token(sessions[0]["state"], "OPENED"))) return false;
      reply.activeMask |= 1U << idx;
    }
  }
  if (seen != (1U << LOCK_COUNT) - 1) return false;
  staffUids(doc["staff_uids"].as<JsonArrayConst>(), reply);
  const char* command = doc["command_token"].as<const char*>();
  if (command && validUuid(command)) {
    strlcpy(reply.commandToken, command, sizeof(reply.commandToken));
    const char* kind = doc["command_kind"].as<const char*>();
    if (kind) strlcpy(reply.commandKind, kind, sizeof(reply.commandKind));
    const char* target = doc["command_locker_id"].as<const char*>();
    if (target) strlcpy(reply.commandLocker, target, sizeof(reply.commandLocker));
    reply.commandGrams = doc["command_grams"].as<float>();
    reply.hasCommand = true;
  }
  sessionId(doc["maintenance_clearance_id"], reply.maintenanceId);
  reply.clearFaultLocker = lockerIndex(doc["clear_fault_locker_id"].as<const char*>());
  sessionId(doc["clear_fault_token"], reply.clearFaultToken);
  for (JsonVariantConst id : doc["acknowledged_maintenance_receipts"].as<JsonArrayConst>()) {
    for (uint8_t i = 0; i < request.receiptCount; ++i) {
      if (token(id, request.receipts[i].id)) reply.receiptAckMask |= 1U << i;
    }
  }
  return true;
}

void post(const Request& request, Reply& result) {
  const Job& job = request.job;
  result = {};
  result.outcome = Outcome::Retry;
  if (WiFi.status() != WL_CONNECTED) {
    result.outcome = Outcome::Unsent;
    return;
  }
  JsonDocument payload;
  payload["event_id"] = job.event;
  payload["device_id"] = job.device;
  const char* path;
  switch (job.kind) {
    case Kind::Status: {
      path = "status";
      payload["boot"] = job.boot;
      payload["fault"] = request.fault;
      payload["halted"] = request.halted;
      payload["weight_warning"] = request.weightWarning;
      if (request.maintenanceAccessId[0]) payload["maintenance_access_id"] = request.maintenanceAccessId;
      JsonArray receipts = payload["offline_maintenance_receipts"].to<JsonArray>();
      for (uint8_t i = 0; i < request.receiptCount; ++i) {
        const auto& receipt = request.receipts[i];
        JsonObject entry = receipts.add<JsonObject>();
        entry["receipt_id"] = receipt.id;
        entry["uid"] = receipt.uid;
        entry["locker_id"] = codes[receipt.locker];
        entry["state"] = bayTokens[static_cast<uint8_t>(receipt.state)];
      }
      if (request.maintenanceUid[0]) {
        payload["maintenance_cleared_uid"] = request.maintenanceUid;
        payload["maintenance_clearance_id"] = request.maintenanceId;
      }
      JsonObject doors = payload["doors"].to<JsonObject>();
      for (uint8_t i = 0; i < LOCK_COUNT; ++i) {
        doors[codes[i]] = job.doors[i] == Door::Closed ? "CLOSED" : job.doors[i] == Door::Open ? "OPEN" : "UNKNOWN";
      }
      if (request.commandToken[0]) {
        payload["command_token"] = request.commandToken;
        payload["command_kind"] = request.commandKind;
        payload["command_ok"] = request.commandOk;
        if (request.calFactor != 0) payload["cal_factor"] = request.calFactor;
      }
      break;
    }
    case Kind::Scan:
      path = "rfid-scan";
      payload["uid"] = job.uid;
      break;
    default:
      path = "door-event";
      payload["access_session_id"] = job.session;
      payload["locker_id"] = codes[job.locker];
      payload["state"] = job.sequence == 1 ? "OPEN" : "CLOSED";
      payload["sequence"] = job.sequence;
  }
  String body;
  serializeJson(payload, body);
  WiFiClient client;
  HTTPClient http;
  if (!http.begin(client, String(SERVER_BASE_URL) + "/api/esp32/" + path)) {
    result.outcome = Outcome::Error;
    return;
  }
  http.setReuse(false);
  http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  client.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("X-API-Key", ESP32_API_KEY);
  http.addHeader("Content-Type", "application/json");
  result.status = http.POST(body);
  // A new, non-reused client returns this only when connect() fails before sending headers.
  if (result.status == HTTPC_ERROR_CONNECTION_REFUSED) {
    result.outcome = Outcome::Unsent;
  } else if (result.status == 200) {
    // Direct Gunicorn replies have a Content-Length. Reject unknown or oversized
    // bodies and read exactly that length before trusting an authorization.
    int maxResponse = job.kind == Kind::Status ? 8192 : 2048;
    int length = http.getSize();
    JsonDocument doc;
    auto* stream = http.getStreamPtr();
    std::unique_ptr<char[]> buffer;
    if (stream && length > 0 && length <= maxResponse) buffer.reset(new (std::nothrow) char[length + 1]);
    char* response = buffer.get();
    if (!response) {
      result.outcome = Outcome::Retry;
    } else if (stream->readBytes(response, length) != static_cast<size_t>(length)) {
      result.outcome = Outcome::Retry;
    } else {
      response[length] = '\0';
      // ArduinoJson accepts trailing data after an object. Reject embedded NULs;
      // require the top-level value to be an object with a real boolean ok.
       result.outcome = Outcome::Retry;
      if (!memchr(response, '\0', length) && !deserializeJson(doc, response, length, DeserializationOption::NestingLimit(8)) &&
          doc.is<JsonObject>() && doc["ok"].is<bool>() && doc["ok"].as<bool>()) {
        if (job.kind == Kind::Status && statusReply(doc, request, result)) result.outcome = Outcome::Status;
        if (job.kind == Kind::Scan && token(doc["action"], "staff_maintenance_unlock") &&
            doc["staff_id"].is<uint32_t>() && doc["staff_id"].as<uint32_t>() > 0 &&
            bayState(doc["state"]) != BayState::Unknown &&
            (result.locker = lockerIndex(doc["locker_id"].as<const char*>())) != NO_LOCK &&
            token(doc["decision"], "ALLOW") && doc["unlock_ms"].is<uint32_t>()) {
          result.unlockMs = doc["unlock_ms"].as<uint32_t>();
          if (result.unlockMs && result.unlockMs <= MAX_UNLOCK_MS) result.outcome = Outcome::Maintenance;
        }
        if (job.kind == Kind::Edge && doc["accepted"].is<bool>() && doc["accepted"].as<bool>() &&
            token(doc["session_state"], job.sequence == 1 ? "OPENED" : "COMPLETED")) result.outcome = Outcome::Edge;
        if (job.kind == Kind::Scan && displayLine(doc["lcd"]["line1"], result.line1) &&
            displayLine(doc["lcd"]["line2"], result.line2)) {
          if (token(doc["decision"], "DENY") && token(doc["action"], "NONE")) result.outcome = Outcome::Deny;
          else if (token(doc["decision"], "ALLOW") && token(doc["action"], "UNLOCK")) {
             result.locker = lockerIndex(doc["locker_id"].as<const char*>());
             if (token(doc["purpose"], "LOAD")) result.purpose = Purpose::Load;
             else if (token(doc["purpose"], "COLLECT")) result.purpose = Purpose::Collect;
             else if (token(doc["purpose"], "CLEAR_EXPIRED")) result.purpose = Purpose::ClearExpired;
            if (result.locker != NO_LOCK && sessionId(doc["access_session_id"], result.session) &&
                doc["unlock_ms"].is<uint32_t>()) {
              result.unlockMs = doc["unlock_ms"].as<uint32_t>();
               if (result.unlockMs && result.unlockMs <= MAX_UNLOCK_MS && result.purpose != Purpose::None) result.outcome = Outcome::Grant;
            }
          }
        }
      }
    }
  } else if (result.status >= 400 && result.status < 500 && result.status != 408 && result.status != 429) {
    result.outcome = Outcome::Terminal;
  }
  http.end();
}

void networkTask(void*) {
  Request request;
  static Reply reply;
  for (;;) {
    if (xQueueReceive(requests, &request, portMAX_DELAY) != pdTRUE) continue;
    post(request, reply);
    xQueueSend(results, &reply, portMAX_DELAY);
  }
}
}  // namespace

void newUuid(char (&out)[UUID_SIZE]) {
  uint8_t bytes[16];
  esp_fill_random(bytes, sizeof(bytes));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  constexpr char hex[] = "0123456789abcdef";
  size_t p = 0;
  for (size_t i = 0; i < sizeof(bytes); ++i) {
    if (i == 4 || i == 6 || i == 8 || i == 10) out[p++] = '-';
    out[p++] = hex[bytes[i] >> 4];
    out[p++] = hex[bytes[i] & 15];
  }
  out[p] = '\0';
}

bool validUuid(const char* text) {
  if (!text || strnlen(text, UUID_SIZE) != UUID_SIZE - 1) return false;
  for (size_t i = 0; i < UUID_SIZE - 1; ++i) {
    char c = text[i];
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (c != '-') return false;
    } else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'))) {
      return false;
    }
  }
  return true;
}

bool startNetwork() {
  requests = xQueueCreate(1, sizeof(Request));
  results = xQueueCreate(1, sizeof(Reply));
  return requests && results && xTaskCreate(networkTask, "locker-http", 12288, nullptr, 1, nullptr) == pdPASS;
}

bool submit(const Request& request) { return requests && xQueueSend(requests, &request, 0) == pdTRUE; }
bool receive(Reply& reply) { return results && xQueueReceive(results, &reply, 0) == pdTRUE; }
}  // namespace locker
