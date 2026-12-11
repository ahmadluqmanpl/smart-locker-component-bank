#include "locker_controller.h"
#include "config.h"
#include "locker_api.h"
#include "weight.h"
#include <driver/gpio.h>
#include <esp_system.h>
#include <MFRC522.h>
#include <Preferences.h>
#include <SPI.h>
#include <U8g2lib.h>
#include <WiFi.h>
#include <Wire.h>

namespace locker {
namespace {
#if OLED_USE_SSD1306
U8G2_SSD1306_128X64_NONAME_F_HW_I2C display(U8G2_R0, U8X8_PIN_NONE, OLED_SCL, OLED_SDA);
#else
U8G2_SH1106_128X64_NONAME_F_HW_I2C display(U8G2_R0, U8X8_PIN_NONE, OLED_SCL, OLED_SDA);
#endif
MFRC522 reader(SS_PIN, RST_PIN);
Preferences store;
// Separate versioned blob: upgrading must not invalidate existing AccessSession evidence.
struct ReceiptQueue {
  uint32_t version;
  uint8_t count;
  MaintenanceReceipt entries[RECEIPT_CAPACITY];
} receiptQueue{1};
bool receiptsReady, receiptWritesFailed;
// One physical cycle: OPEN and CLOSED. Persist whole snapshot atomically in NVS.
struct Journal {
  uint32_t version;
  bool fault;
  bool halted;
  uint8_t count;
  char pulsedEvent[UUID_SIZE];
  char session[UUID_SIZE];
  Job edges[2];
};
struct Clearance {
  char uid[UID_SIZE];
  char id[UUID_SIZE];
};
struct Snapshot {
  Journal state;
  Clearance clearance;
  bool edgesBlocked;  // Retain terminal/invalid edge evidence without replaying it after inspection.
} snapshot{};
Journal& journal = snapshot.state;
Clearance& clearance = snapshot.clearance;
char staffCache[STAFF_CACHE_SIZE];
constexpr uint32_t MAINTENANCE_MS = 15000;
bool maintenance, maintenanceOpened;
uint32_t maintenanceAt, noticeAt, noticeDuration;
uint16_t noticeTone;
const char* noticeTop;
const char* noticeBottom;
char inspector[UID_SIZE];
uint32_t hazardGeneration, pendingHazardGeneration;
uint8_t activeLocker = NO_LOCK;
bool storageReady, networkReady, busy, retryPending, bootPending = true;
bool sampled, unlocked, switchReady, relayOn, sessionOpen, breach;
bool breachStatusPending, readerReady, displayReady, awaitingSessionReconciliation;
uint32_t changedAt, relayAt, authorizedAt, openedAt, lastHeartbeat;
uint32_t lastWifi, lastRfid, lastDisplay, submittedAt, scanAt, retryAt;
uint32_t retryDelay = RETRY_FIRST_MS;
uint32_t retryWait;
uint16_t buzzerFrequency;
Request pending{};
Request breachStatus{};
// Ordered physical observations; receipt durability is independent of these RAM snapshots.
constexpr uint8_t MAINTENANCE_STATUS_CAPACITY = 2 * RECEIPT_CAPACITY;
Request maintenanceStatuses[MAINTENANCE_STATUS_CAPACITY];
uint8_t maintenanceStatusHead, maintenanceStatusCount;
char anytimeId[UUID_SIZE];
bool anytimeOpened, onlineCyclePending, ambiguousScan, serverUnreachable;
bool lastWeightWarning;
bool serverStateKnown;
uint8_t serverActiveMask, serverFaultMask, serverFaultKnownMask;
BayState serverBayState;
uint32_t anytimeAt, serverStateAt;
Purpose purpose = Purpose::None;
char line1[22] = "Present RFID";
char line2[22] = "L01 bench";

bool save() {
  if (storageReady && store.putBytes("journal", &snapshot, sizeof(snapshot)) == sizeof(snapshot)) return true;
  journal.fault = true;
  journal.halted = true;
  Serial.println("NVS write failed; inspection required");
  return false;
}

void fault(const char* reason) {
  ++hazardGeneration;
  clearance = {};  // A previous inspection does not cover a new fault.
  journal.fault = true;
  Serial.println(reason);
  save();
}

Job makeJob(Kind kind) {
  Job job{};
  job.kind = kind;
  newUuid(job.event);
  strlcpy(job.device, DEVICE_ID, sizeof(job.device));
  return job;
}

Request statusRequest(bool boot) {
  Job job = makeJob(Kind::Status);
  job.boot = boot;
  for (uint8_t i = 0; i < LOCK_COUNT; ++i) job.doors[i] = Door::Unknown;
  if (activeLocker != NO_LOCK) job.doors[activeLocker] = unlocked ? Door::Open : Door::Closed;
  Request request{job, journal.fault, journal.halted};
  request.weightWarning = weight::warning();
  if (unlocked && anytimeId[0]) strlcpy(request.maintenanceAccessId, anytimeId, sizeof(request.maintenanceAccessId));
  if (receiptsReady) {
    request.receiptCount = receiptQueue.count;
    memcpy(request.receipts, receiptQueue.entries, request.receiptCount * sizeof(MaintenanceReceipt));
  }
  if (!journal.fault && !journal.halted && !unlocked && clearance.uid[0]) {
    strlcpy(request.maintenanceUid, clearance.uid, sizeof(request.maintenanceUid));
    strlcpy(request.maintenanceId, clearance.id, sizeof(request.maintenanceId));
  }
  return request;
}

bool saveReceipts(const ReceiptQueue& next) {
  if (receiptsReady && store.putBytes("maint-receipts", &next, sizeof(next)) == sizeof(next)) {
    receiptQueue = next;
    receiptWritesFailed = false;
    return true;
  }
  receiptWritesFailed = true;
  Serial.println("Maintenance receipt storage unavailable");
  return false;
}

void acknowledgeReceipts(const Reply& reply) {
  if (!receiptsReady || !reply.receiptAckMask) return;
  ReceiptQueue next{1};
  for (uint8_t i = 0; i < receiptQueue.count; ++i) {
    bool acknowledged = false;
    for (uint8_t j = 0; j < pending.receiptCount; ++j) {
      if ((reply.receiptAckMask & (1U << j)) && !strcmp(receiptQueue.entries[i].id, pending.receipts[j].id)) {
        acknowledged = true;
        break;
      }
    }
    if (!acknowledged) next.entries[next.count++] = receiptQueue.entries[i];
  }
  if (next.count != receiptQueue.count) saveReceipts(next);
}

void queueMaintenanceStatus() {
  // A pulse reserves room for both OPEN and CLOSED before energizing.
  uint8_t tail = (maintenanceStatusHead + maintenanceStatusCount) % MAINTENANCE_STATUS_CAPACITY;
  Request& request = maintenanceStatuses[tail];
  request = statusRequest(false);
  strlcpy(request.maintenanceAccessId, anytimeId, sizeof(request.maintenanceAccessId));
  ++maintenanceStatusCount;
}

void reportBreach(const char* reason) {
  breach = true;
  fault(reason);
  if (!breachStatusPending) {
    breachStatus = statusRequest(false);
    breachStatusPending = true;
  }
}

void relay(bool on) {
  digitalWrite(RELAY_PIN, on == RELAY_ACTIVE_LOW ? LOW : HIGH);
  relayOn = on;
}

bool physicallyLocked() {
  return switchReady && !unlocked && !sampled && millis() - changedAt >= LOCK_DEBOUNCE_MS &&
      ((digitalRead(LOCK_STATUS_PIN) == LOW) != UNLOCKED_IS_LOW);
}

void notice(uint32_t now, const char* top, const char* bottom, uint16_t hz, uint32_t ms) {
  noticeAt = now;
  noticeTop = top;
  noticeBottom = bottom;
  noticeTone = hz;
  noticeDuration = ms;
}

bool clearInspection(const char* uid, uint32_t now) {
  if (!physicallyLocked() || !storageReady || sessionOpen) return false;
  relay(false);
  if (snapshot.edgesBlocked && journal.count) {
    // Keep the last rejected journal for supervised reconciliation, not retransmission.
    if (store.putBytes("rejected", &journal, sizeof(journal)) != sizeof(journal)) return false;
    journal.count = 0;
  }
  snapshot.edgesBlocked = false;
  journal.fault = journal.halted = false;
  if (uid) {
    strlcpy(clearance.uid, uid, sizeof(clearance.uid));
    newUuid(clearance.id);
  }
  // Do not synthesize edges, erase rejected evidence, or replay a prior unlock.
  journal.session[0] = '\0';
  if (!save()) return false;
  ++hazardGeneration;
  maintenance = breach = breachStatusPending = retryPending = false;
  lastHeartbeat = now - HEARTBEAT_MS;
  strlcpy(line1, "Present RFID", sizeof(line1));
  strlcpy(line2, "L01 bench", sizeof(line2));
  notice(now, nullptr, nullptr, 1800, 300);
  Serial.println(uid ? "Staff maintenance completed" : "Supervised controller clearance applied");
  return true;
}

void queueEdge(uint8_t sequence) {
  if (journal.count == 2) {
    fault("Edge journal full; inspection required");
    return;
  }
  Job job = makeJob(Kind::Edge);
  job.locker = activeLocker;
  job.sequence = sequence;
  strlcpy(job.session, journal.session, sizeof(job.session));
  journal.edges[journal.count++] = job;
  save();
}

void transition(uint32_t now) {
  ++hazardGeneration;
  if (maintenance) {
    if (unlocked) {
      maintenanceOpened = true;
      relay(false);
      weight::open(Purpose::None);
    } else {
      weight::close();
      if (maintenanceOpened && now - maintenanceAt < MAINTENANCE_MS) clearInspection(inspector, now);
    }
    lastHeartbeat = now - HEARTBEAT_MS;
    return;
  }
  if (anytimeId[0] && !anytimeOpened && unlocked && now - anytimeAt >= AUTHORIZATION_WINDOW_MS) {
    anytimeId[0] = '\0';
    onlineCyclePending = false;
  }
  if (anytimeId[0]) {
    if (unlocked) {
      anytimeOpened = true;
      openedAt = now;
      relay(false);
      weight::open(Purpose::None);
      queueMaintenanceStatus();
    } else if (anytimeOpened) {
      weight::close();
      queueMaintenanceStatus();
      anytimeId[0] = '\0';  // Both immutable observations now own the ID until acknowledged.
    }
    lastHeartbeat = now - HEARTBEAT_MS;
    return;
  }
  if (unlocked) {
    openedAt = now;
    if (journal.session[0] && !journal.fault && now - authorizedAt < AUTHORIZATION_WINDOW_MS) {
      sessionOpen = true;
      queueEdge(1);
      weight::open(purpose);
    } else {
      reportBreach("Unsessioned opening; inspection required");
      weight::open(Purpose::None);
    }
  } else {
    weight::close();
    if (sessionOpen) {
      queueEdge(2);
      sessionOpen = false;
      journal.session[0] = '\0';
      save();
    }
  }
  // Status is observational only, never a substitute for sequenced edges.
  lastHeartbeat = now - HEARTBEAT_MS;
}

void monitorLock(uint32_t now) {
  bool observed = (digitalRead(LOCK_STATUS_PIN) == LOW) == UNLOCKED_IS_LOW;
  if (observed != sampled) { sampled = observed; changedAt = now; }
  if (now - changedAt < LOCK_DEBOUNCE_MS) return;
  if (!switchReady) {
    unlocked = sampled;
    switchReady = true;
    if (unlocked) {
      reportBreach("Boot unlocked; inspection required");
    }
    return;
  }
  if (sampled != unlocked) { unlocked = sampled; transition(now); }
}

bool isMaintenanceStatus(const Job& job) {
  return job.kind == Kind::Status && maintenanceStatusCount &&
      !strcmp(job.event, maintenanceStatuses[maintenanceStatusHead].job.event);
}

bool maintenanceCard(const char* uid);
bool startAnytime(const char* uid, const char* onlineEvent, uint32_t now, uint32_t pulseMs);

void handleReply(const Reply& reply, uint32_t now) {
  const Job& job = pending.job;
  serverUnreachable = reply.outcome == Outcome::Unsent;
  if (job.kind == Kind::Scan) {
    if (reply.outcome == Outcome::Unsent && !ambiguousScan && pendingHazardGeneration == hazardGeneration &&
        now - scanAt < SCAN_MAX_AGE_MS && maintenanceCard(job.uid)) {
      startAnytime(job.uid, nullptr, now, MAX_UNLOCK_MS);
      return;
    }
    if (reply.outcome == Outcome::Retry || reply.outcome == Outcome::Error || reply.outcome == Outcome::Terminal) {
      // The server could already have granted a normal access session. A later
      // connect failure for the same event is not evidence that it was unsent.
      ambiguousScan = true;
      lastHeartbeat = now - HEARTBEAT_MS;
    } else if (reply.outcome != Outcome::Unsent) {
      ambiguousScan = false;
      if (reply.outcome == Outcome::Grant && reply.locker != NO_LOCK) {
        serverActiveMask |= 1U << reply.locker;
        lastHeartbeat = now - HEARTBEAT_MS;
      }
    }
  }
  if (reply.outcome == Outcome::Retry || reply.outcome == Outcome::Error || reply.outcome == Outcome::Unsent) {
    if (job.kind != Kind::Edge && !isMaintenanceStatus(job) && pendingHazardGeneration != hazardGeneration) return;
    if (job.kind == Kind::Scan && now - scanAt >= SCAN_MAX_AGE_MS) return;
    retryPending = true;
    retryAt = now;
    retryWait = retryDelay;
    retryDelay = min(retryDelay * 2, RETRY_MAX_MS);
    return;
  }
  retryDelay = RETRY_FIRST_MS;
  if (job.kind == Kind::Edge) {
    if (reply.outcome == Outcome::Edge) {
      --journal.count;
      if (journal.count) journal.edges[0] = journal.edges[1];
      save();
    } else {
      snapshot.edgesBlocked = true;
      journal.halted = true;
      Serial.printf("Edge rejected HTTP %d event=%s\n", reply.status, job.event);
      fault("Edge delivery halted; inspect journal and server");
    }
  } else if (job.kind == Kind::Status) {
    if (reply.outcome == Outcome::Status) {
      if (job.boot) bootPending = false;
      const bool cycleStatus = isMaintenanceStatus(job);
      acknowledgeReceipts(reply);
      if (cycleStatus) {
        maintenanceStatusHead = (maintenanceStatusHead + 1) % MAINTENANCE_STATUS_CAPACITY;
        --maintenanceStatusCount;
        if (job.doors[activeLocker] == Door::Closed) onlineCyclePending = false;
        lastHeartbeat = now - HEARTBEAT_MS;
      }
      if (reply.hasStaffUids && strcmp(reply.staffUids, staffCache)) {
        size_t size = strlen(reply.staffUids) + 1;
        if (!storageReady || store.putBytes("staff-uids", reply.staffUids, size) != size) {
          Serial.println("Could not persist staff UID cache");
        }
        memcpy(staffCache, reply.staffUids, size);
      }
      if (reply.maintenanceId[0] && !strcmp(reply.maintenanceId, clearance.id)) {
        clearance = {};
        save();
      }
      if (cycleStatus && (maintenanceStatusCount || job.doors[activeLocker] != (unlocked ? Door::Open : Door::Closed))) return;
      if (pendingHazardGeneration != hazardGeneration) return;  // No commands from stale snapshots.
      serverStateKnown = true;
      serverActiveMask = reply.activeMask;
      serverFaultMask = reply.serverFaultMask;
      serverFaultKnownMask = reply.serverFaultKnownMask;
      serverBayState = reply.bayStates[activeLocker];
      serverStateAt = now;
      ambiguousScan = false;
      if (reply.clearFaultToken[0] && reply.clearFaultLocker == activeLocker &&
          (pending.fault || pending.halted) && (journal.fault || journal.halted) &&
          job.doors[activeLocker] == Door::Closed && !(reply.activeMask & (1U << activeLocker)) &&
          !maintenance && !relayOn && !journal.session[0] && (!journal.count || snapshot.edgesBlocked) &&
          now - submittedAt < HEARTBEAT_MS) {
        if (clearInspection(nullptr, now)) return;
      }
      awaitingSessionReconciliation = clearance.uid[0] && (reply.activeMask & (1U << activeLocker));
      if (!journal.fault && !awaitingSessionReconciliation && (reply.inspectMask & (1U << activeLocker))) {
        fault("Server requests inspection");
      }
      if (!journal.fault && !awaitingSessionReconciliation && (reply.activeMask & (1U << activeLocker)) &&
          strcmp(reply.activeSession[activeLocker], journal.session) && (!journal.count || snapshot.edgesBlocked)) {
        fault("Unreconciled server session; inspection required");
      }
    } else {
      if (isMaintenanceStatus(job)) {
        // Do not send a matching CLOSED if its predecessor was rejected.
        maintenanceStatusCount = 0;
        onlineCyclePending = false;
        anytimeId[0] = '\0';
        relay(false);
      }
      if (!journal.fault) fault("Status rejected; inspect device configuration");
      // Stop retrying this terminal payload; later heartbeats use fresh UUIDs.
      lastHeartbeat = now;
    }
  } else {
    if (pendingHazardGeneration != hazardGeneration || journal.fault || journal.halted) return;
    if (reply.line1[0]) strlcpy(line1, reply.line1, sizeof(line1));
    if (reply.line2[0]) strlcpy(line2, reply.line2, sizeof(line2));
    if (reply.locker != activeLocker || now - scanAt >= SCAN_MAX_AGE_MS) return;
    if (reply.outcome == Outcome::Maintenance) {
      startAnytime(job.uid, job.event, now, reply.unlockMs);
      return;
    }
    if (reply.outcome != Outcome::Grant) return;
    if (!physicallyLocked() || relayOn || anytimeId[0] || maintenanceStatusCount || journal.count || journal.session[0] ||
        now - submittedAt >= AUTHORIZATION_WINDOW_MS ||
        !strcmp(journal.pulsedEvent, job.event)) return;
    // Commit replay guard and uncertain-cycle marker BEFORE energizing relay.
    strlcpy(journal.pulsedEvent, job.event, sizeof(journal.pulsedEvent));
    strlcpy(journal.session, reply.session, sizeof(journal.session));
    if (!save()) return;
    purpose = reply.purpose;
    authorizedAt = scanAt;
    relay(true);
    // Store duration separately from transport state, which the next job replaces.
    relayAt = now + reply.unlockMs;
  }
}

void send(const Request& request, uint32_t now) {
  if (!submit(request)) return;
  pending = request;
  pendingHazardGeneration = hazardGeneration;
  submittedAt = now;
  busy = true;
  retryPending = false;
}

bool maintenanceCard(const char* uid) {
  size_t size = strlen(uid);
  if (!size) return false;
  for (const char* allowed : MAINTENANCE_STAFF_UIDS) if (!strcmp(allowed, uid)) return true;
  for (const char* p = staffCache; *p;) {
    const char* end = strchr(p, '\n');
    if (!end) break;
    if (static_cast<size_t>(end - p) == size && !memcmp(p, uid, size)) return true;
    p = end + 1;
  }
  return false;
}

bool startAnytime(const char* uid, const char* onlineEvent, uint32_t now, uint32_t pulseMs) {
  const uint8_t bayBit = 1U << activeLocker;
  if (strcmp(ACTIVE_LOCKER_ID, "L01") || !serverStateKnown || bootPending || ambiguousScan ||
      onlineCyclePending || (serverActiveMask & bayBit) ||
      (!onlineEvent && (!(serverFaultKnownMask & bayBit) || (serverFaultMask & bayBit))) ||
      journal.fault || journal.halted || maintenance || awaitingSessionReconciliation ||
      !physicallyLocked() || relayOn || anytimeId[0] || journal.session[0] || journal.count ||
      maintenanceStatusCount > MAINTENANCE_STATUS_CAPACITY - 2) return false;

  if (onlineEvent) {
    if (maintenanceStatusCount || !strcmp(journal.pulsedEvent, onlineEvent)) return false;
    strlcpy(journal.pulsedEvent, onlineEvent, sizeof(journal.pulsedEvent));
    if (!save()) return false;
    strlcpy(anytimeId, onlineEvent, sizeof(anytimeId));
    onlineCyclePending = true;
  } else {
    if (!receiptsReady || receiptWritesFailed || receiptQueue.count >= RECEIPT_CAPACITY) {
      notice(now, "Offline unlock denied", "Receipt queue blocked", 3000, 1500);
      return false;
    }
    ReceiptQueue next = receiptQueue;
    auto& receipt = next.entries[next.count++];
    newUuid(receipt.id);
    strlcpy(receipt.uid, uid, sizeof(receipt.uid));
    receipt.locker = activeLocker;
    // The server owns assignment state; a previous snapshot can be stale offline.
    receipt.state = now - serverStateAt < HEARTBEAT_MS ? serverBayState : BayState::Unknown;
    if (!saveReceipts(next)) {
      notice(now, "Offline unlock denied", "Receipt write failed", 3000, 1500);
      return false;
    }
    strlcpy(anytimeId, receipt.id, sizeof(anytimeId));
  }
  ++hazardGeneration;
  if (retryPending && !isMaintenanceStatus(pending.job)) retryPending = false;
  anytimeOpened = false;
  anytimeAt = now;
  relayAt = millis() + pulseMs;
  relay(true);
  notice(now, "Staff maintenance", "Open locker", 1800, 300);
  lastHeartbeat = now - HEARTBEAT_MS;
  return true;
}

void tapMaintenance(const char* uid, uint32_t now) {
  if (!maintenanceCard(uid)) {
    notice(now, "Access denied", "Staff required", 3000, 850);
  } else if (!physicallyLocked()) {
    notice(now, "Close door first", "Tap staff card", 3000, 1200);
  } else if (!storageReady || activeLocker == NO_LOCK || sessionOpen) {
    notice(now, "Inspection required", "Check controller", 3000, 1200);
  } else if (maintenance) {
    if (!relayOn) clearInspection(uid, now);
  } else if (!relayOn) {
    // A maintenance pulse has no access session and must survive reset fail-closed.
    if (!save()) return;
    ++hazardGeneration;
    if (retryPending && pending.job.kind != Kind::Edge) retryPending = false;
    maintenanceAt = now;
    maintenanceOpened = false;
    maintenance = true;
    noticeDuration = 0;
    strlcpy(inspector, uid, sizeof(inspector));
    relayAt = now + MAX_UNLOCK_MS;
    relay(true);
  }
}

void pollCard(uint32_t now, bool recovering) {
  if (!readerReady || now - lastRfid < RFID_POLL_MS) return;
  lastRfid = now;
  if (!reader.PICC_IsNewCardPresent() || !reader.PICC_ReadCardSerial()) return;
  char uid[UID_SIZE]{};
  if (reader.uid.size == 4 || reader.uid.size == 7 || reader.uid.size == 10) {
    for (uint8_t i = 0; i < reader.uid.size; ++i) snprintf(uid + i * 2, 3, "%02X", reader.uid.uidByte[i]);
  }
  reader.PICC_HaltA();
  reader.PCD_StopCrypto1();
  if (recovering) {
    tapMaintenance(uid, now);
  } else if (uid[0] && (WiFi.status() != WL_CONNECTED || (maintenanceStatusCount && serverUnreachable))) {
    if (maintenanceCard(uid)) startAnytime(uid, nullptr, now, MAX_UNLOCK_MS);
    else notice(now, "Access denied", "Server offline", 3000, 1200);
  } else if (uid[0]) {
    Job job = makeJob(Kind::Scan);
    strlcpy(job.uid, uid, sizeof(job.uid));
    scanAt = now;
    send({job}, now);
  }
}

bool canScan() {
  return !bootPending && !maintenance && !anytimeId[0] && !awaitingSessionReconciliation &&
      !journal.fault && !journal.halted && physicallyLocked() && !relayOn &&
      !journal.session[0] && !journal.count && !ambiguousScan;
}

void schedule(uint32_t now) {
  if (busy || !networkReady || !switchReady) return;
  if (WiFi.status() != WL_CONNECTED || (maintenanceStatusCount && serverUnreachable)) {
    if (!onlineCyclePending && canScan()) pollCard(now, false);
    if (WiFi.status() != WL_CONNECTED || anytimeId[0]) return;
  }
  if (retryPending) {
    const Kind kind = pending.job.kind;
    if ((kind == Kind::Scan && now - scanAt >= SCAN_MAX_AGE_MS) ||
        (kind != Kind::Edge && !isMaintenanceStatus(pending.job) && pendingHazardGeneration != hazardGeneration) ||
        (kind == Kind::Edge && (maintenance || journal.halted || snapshot.edgesBlocked))) retryPending = false;
    else {
      if (now - retryAt >= retryWait) {
        send(pending, now);
        return;
      }
      // An unsent heartbeat must not monopolize the worker while a staff tap
      // could independently establish whether its scan can reach the server.
      if (kind != Kind::Status || !serverUnreachable || bootPending || maintenanceStatusCount) return;
      if (canScan()) pollCard(now, false);
      return;
    }
  }
  if (!bootPending && journal.count && !journal.halted && !snapshot.edgesBlocked && !maintenance) {
    send({journal.edges[0]}, now);
    return;
  }
  if (breachStatusPending && !bootPending) {
    send(breachStatus, now);
    if (busy) breachStatusPending = false;
    return;
  }
  if (!bootPending && maintenanceStatusCount) {
    send(maintenanceStatuses[maintenanceStatusHead], now);
    return;
  }
  if (now - lastHeartbeat >= HEARTBEAT_MS) {
    send(statusRequest(bootPending), now);
    if (busy) lastHeartbeat = now;
    return;
  }
  if (canScan()) pollCard(now, false);
}

void screenAndSound(uint32_t now) {
  bool alarm = (breach && !maintenance) || weight::warning();
  bool showingNotice = now - noticeAt < noticeDuration;
  bool timedDoor = unlocked && (sessionOpen || anytimeOpened && anytimeId[0]);
  bool ajar = timedDoor && now - openedAt >= DOOR_AJAR_MS;
  uint16_t frequency = 0;
  if (showingNotice) frequency = noticeTone;
  else if (alarm) frequency = 4000;
  else if (ajar && (now - openedAt - DOOR_AJAR_MS) % AJAR_REPEAT_MS < 1000) frequency = 2700;
  if (frequency != buzzerFrequency) {
    if (frequency) tone(BUZZER_PIN, frequency);
    else noTone(BUZZER_PIN);
    buzzerFrequency = frequency;
  }
  if (!displayReady || now - lastDisplay < 200) return;
  lastDisplay = now;
  display.clearBuffer();
  display.setFont(u8g2_font_6x10_tf);
  display.drawStr(0, 10, WiFi.status() == WL_CONNECTED ? "Wi-Fi connected" : "Wi-Fi offline");
  if (showingNotice && noticeTop) {
    display.drawStr(0, 26, noticeTop);
    if (noticeBottom) display.drawStr(0, 40, noticeBottom);
  } else if (maintenance) {
    display.drawStr(0, 26, "Staff maintenance");
    display.drawStr(0, 40, maintenanceOpened ? "Close to confirm" : "Inspect or tap again");
    char remaining[22];
    snprintf(remaining, sizeof(remaining), "%lu s remaining", static_cast<unsigned long>((MAINTENANCE_MS - (now - maintenanceAt) + 999) / 1000));
    display.drawStr(0, 60, remaining);
  } else if (anytimeId[0]) {
    display.drawStr(0, 26, "Staff Maintenance");
    display.drawStr(0, 40, weight::warning() ? "WEIGHT WARNING!" : anytimeOpened ? "Close door" : "Open locker");
  } else if (awaitingSessionReconciliation) {
    display.drawStr(0, 26, "Inspection required");
    display.drawStr(0, 40, "Check server session");
  } else if (breach) {
    if ((now / 500) % 2 == 0) display.drawStr(0, 30, "BREACH!");
    display.drawStr(0, 45, "Staff tap to clear");
  } else if (weight::warning()) display.drawStr(0, 30, "WEIGHT WARNING!");
  else if (journal.fault || journal.halted) {
    display.drawStr(0, 26, "Inspection required");
    display.drawStr(0, 40, "Tap staff card");
  }
  else {
    display.drawStr(0, 26, line1);
    display.drawStr(0, 40, line2);
  }
  if (timedDoor) {
    char text[22];
    uint32_t elapsed = now - openedAt;
    snprintf(text, sizeof(text), "Close in %lu s", static_cast<unsigned long>(elapsed >= DOOR_AJAR_MS ? 0 : (DOOR_AJAR_MS - elapsed + 999) / 1000));
    display.drawStr(0, 60, ajar ? "LOCK AJAR!" : text);
  }
  display.sendBuffer();
}
}  // namespace

void start() {
  Serial.begin(115200);
  Serial.printf("[BOOT] reset_reason=%d\n", static_cast<int>(esp_reset_reason()));
  Serial.println("[BOOT] 1/5 GPIO");
  Serial.flush();
  // Arduino-ESP32 3.x digitalWrite requires pinMode first. Preload the latch directly.
  gpio_set_level(static_cast<gpio_num_t>(RELAY_PIN), RELAY_ACTIVE_LOW ? HIGH : LOW);
  pinMode(RELAY_PIN, OUTPUT);
  pinMode(LOCK_STATUS_PIN, INPUT_PULLUP);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);

  Serial.println("[BOOT] 2/5 NVS journal");
  Serial.flush();
  for (uint8_t i = 0; i < LOCK_COUNT; ++i) if (!strcmp(ACTIVE_LOCKER_ID, codes[i])) activeLocker = i;
  storageReady = store.begin("bench-lock", false);
  receiptsReady = storageReady;
  if (receiptsReady && store.isKey("maint-receipts")) {
    ReceiptQueue loaded{};
    receiptsReady = store.getBytes("maint-receipts", &loaded, sizeof(loaded)) == sizeof(loaded) &&
        loaded.version == 1 && loaded.count <= RECEIPT_CAPACITY;
    for (uint8_t i = 0; receiptsReady && i < loaded.count; ++i) {
      const auto& entry = loaded.entries[i];
      size_t uidLength = strnlen(entry.uid, sizeof(entry.uid));
      receiptsReady = validUuid(entry.id) && entry.locker == activeLocker && activeLocker != NO_LOCK &&
          static_cast<uint8_t>(entry.state) <= static_cast<uint8_t>(BayState::OccupiedExpired) &&
          (uidLength == 8 || uidLength == 14 || uidLength == 20) &&
          strspn(entry.uid, "0123456789ABCDEF") == uidLength;
      for (uint8_t j = 0; receiptsReady && j < i; ++j) receiptsReady = strcmp(entry.id, loaded.entries[j].id) != 0;
    }
    if (receiptsReady) receiptQueue = loaded;
    else Serial.println("Invalid maintenance receipt queue; offline unlock disabled");
  }
  if (storageReady && store.isKey("journal")) {
    size_t size = store.getBytesLength("journal");
    bool loaded = false;
    if (size == sizeof(snapshot)) {
      loaded = store.getBytes("journal", &snapshot, size) == size && journal.version == 2;
    } else if (size == sizeof(journal)) {
      loaded = store.getBytes("journal", &journal, size) == size && journal.version == 1;
      snapshot.edgesBlocked = journal.halted;
    }
    if (!loaded || journal.count > 2) {
      snapshot = {};
      journal.fault = journal.halted = true;
    }
  }
  journal.version = 2;
  size_t cacheSize = storageReady && store.isKey("staff-uids") ? store.getBytesLength("staff-uids") : 0;
  if (cacheSize && cacheSize <= sizeof(staffCache)) {
    if (store.getBytes("staff-uids", staffCache, cacheSize) != cacheSize || staffCache[cacheSize - 1] != '\0') {
      staffCache[0] = '\0';
    }
  }
  if ((journal.session[0] && !validUuid(journal.session)) ||
      (journal.pulsedEvent[0] && !validUuid(journal.pulsedEvent))) {
    journal.fault = true;
    journal.halted = true;
  }
  for (uint8_t i = 0; i < journal.count; ++i) {
    const Job& edge = journal.edges[i];
    if (edge.kind != Kind::Edge || edge.locker != activeLocker ||
        (edge.sequence != 1 && edge.sequence != 2) || !validUuid(edge.event) ||
        !validUuid(edge.session) || strncmp(edge.device, DEVICE_ID, sizeof(edge.device))) {
      snapshot.edgesBlocked = true;
      journal.fault = true;
      journal.halted = true;
    }
  }
  if (!storageReady || activeLocker == NO_LOCK || journal.session[0]) journal.fault = true;
  // Never resume an authorization or infer a close from a boot-time switch level.
  save();

  Serial.println("[BOOT] 3/5 peripherals: MFRC522");
  Serial.flush();
  if (SPI.begin(18, 19, 23, SS_PIN)) {
    reader.PCD_Init();  // MFRC522 1.4.12 bounds the reset wait to 150 ms.
    uint8_t version = reader.PCD_ReadRegister(MFRC522::VersionReg);
    readerReady = version != 0x00 && version != 0xff;
  }
  if (!readerReady) Serial.println("[BOOT] MFRC522 unavailable; skipping card polls");

  Serial.println("[BOOT] peripherals: OLED");
  Serial.flush();
  Wire.setTimeOut(50);
  if (Wire.begin(OLED_SDA, OLED_SCL)) {
    Wire.beginTransmission(OLED_I2C_ADDR);
    displayReady = Wire.endTransmission() == 0;
  }
  if (displayReady) {
    display.setI2CAddress(OLED_I2C_ADDR << 1);
    display.begin();
  } else Serial.println("[BOOT] OLED unavailable; skipping display updates");

  Serial.println("[BOOT] peripherals: HX711");
  Serial.flush();
  weight::start();

  Serial.println("[BOOT] 4/5 network worker and Wi-Fi");
  Serial.flush();
  networkReady = startNetwork();
  if (!networkReady) fault("Network worker unavailable");
  sampled = (digitalRead(LOCK_STATUS_PIN) == LOW) == UNLOCKED_IS_LOW;
  changedAt = millis();
  lastHeartbeat = changedAt - HEARTBEAT_MS;
  delay(500);
  Serial.println("[BOOT] starting Wi-Fi STA");
  Serial.flush();
  // Start the radio without connecting so the cap applies to the first scan/association.
  if (WiFi.STA.begin(false)) {
    WiFi.setAutoReconnect(false);
    if (!WiFi.setTxPower(WIFI_POWER_15dBm)) Serial.println("[BOOT] Wi-Fi TX power cap failed");
    Serial.println("[BOOT] requesting Wi-Fi connection");
    Serial.flush();
    if (WiFi.begin(WIFI_SSID, WIFI_PASSWORD) == WL_CONNECT_FAILED) {
      Serial.println("[BOOT] Wi-Fi connection start failed");
    }
  } else Serial.println("[BOOT] Wi-Fi STA start failed");
  lastWifi = millis();
  Serial.println("[BOOT] 5/5 setup complete");
  Serial.flush();
}

void tick() {
  uint32_t now = millis();
  if (relayOn && static_cast<int32_t>(now - relayAt) >= 0) relay(false);
  if (maintenance && now - maintenanceAt >= MAINTENANCE_MS) {
    maintenance = false;
    relay(false);
    if (maintenanceOpened) reportBreach("Inspection timed out with lock open");
    notice(now, "Inspection required", "Tap staff card", 3000, 800);
  }
  monitorLock(now);
  if (anytimeId[0] && !anytimeOpened && now - anytimeAt >= AUTHORIZATION_WINDOW_MS && physicallyLocked()) {
    anytimeId[0] = '\0';
    onlineCyclePending = false;
    lastHeartbeat = now - HEARTBEAT_MS;
  }
  weight::tick(switchReady && !unlocked);
  if (!anytimeId[0] && (journal.fault || journal.halted || maintenance)) pollCard(now, true);
  if (journal.session[0] && !sessionOpen && !journal.fault && now - authorizedAt >= AUTHORIZATION_WINDOW_MS) {
    journal.session[0] = '\0';
    save();
  }
  if (Serial.available()) {
    char command = Serial.read();
    if (command == 'p') {
      Serial.printf("locker=%s unlocked=%d pending=%u fault=%d halted=%d\n", ACTIVE_LOCKER_ID, unlocked, journal.count, journal.fault, journal.halted);
      weight::print();
    } else if (command == 'c' && switchReady && !unlocked && !journal.session[0]) weight::clear();
  }
  if (WiFi.status() != WL_CONNECTED && now - lastWifi >= WIFI_RECONNECT_MS) {
    lastWifi = now;
    WiFi.reconnect();
  }
  if (weight::warning() != lastWeightWarning) {
    lastWeightWarning = weight::warning();
    lastHeartbeat = now - HEARTBEAT_MS;
  }
  static Reply reply;
  if (busy && receive(reply)) { busy = false; handleReply(reply, now); }
  if (activeLocker != NO_LOCK) schedule(now);
  screenAndSound(now);
}
}  // namespace locker
