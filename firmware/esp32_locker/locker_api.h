#pragma once
#include <Arduino.h>

namespace locker {
constexpr size_t LOCK_COUNT = 4;
constexpr uint8_t NO_LOCK = LOCK_COUNT;
constexpr size_t UUID_SIZE = 37;
constexpr size_t UID_SIZE = 21;
constexpr size_t STAFF_CACHE_SIZE = 3400;  // Packed, newline-delimited UIDs below the NVS string limit.
extern const char* const codes[LOCK_COUNT];

enum class Door : uint8_t { Unknown, Closed, Open };
enum class Kind : uint8_t { Status, Scan, Edge };
enum class Outcome : uint8_t { Retry, Unsent, Error, Terminal, Status, Deny, Grant, Edge, Maintenance };
enum class Purpose : uint8_t { None, Load, Collect, ClearExpired };
enum class BayState : uint8_t { Unknown, Available, ReservedForLoading, Occupied, OccupiedExpired };
constexpr uint8_t RECEIPT_CAPACITY = 8;

struct MaintenanceReceipt {
  char id[UUID_SIZE];
  char uid[UID_SIZE];
  uint8_t locker;
  BayState state;
};

struct Job {
  Kind kind;
  char event[UUID_SIZE];
  char device[65];
  bool boot;
  Door doors[LOCK_COUNT];
  char uid[21];
  char session[UUID_SIZE];
  uint8_t locker;
  uint8_t sequence;
};

// In-memory transport envelope; Job is part of the versioned NVS journal.
struct Request {
  Job job;
  bool fault = false;
  bool halted = false;
  char maintenanceUid[UID_SIZE]{};
  char maintenanceId[UUID_SIZE]{};
  bool weightWarning = false;
  char maintenanceAccessId[UUID_SIZE]{};
  // Result of a staff command, reported on the next status only.
  char commandToken[UUID_SIZE]{};
  char commandKind[16]{};
  bool commandOk = false;
  float calFactor = 0;
  uint8_t receiptCount = 0;
  MaintenanceReceipt receipts[RECEIPT_CAPACITY]{};
};

struct Reply {
  Outcome outcome;
  uint8_t locker;
  uint32_t unlockMs;
  Purpose purpose;
  char session[UUID_SIZE];
  char line1[22];
  char line2[22];
  uint8_t inspectMask;
  uint8_t serverFaultMask;
  uint8_t serverFaultKnownMask;
  uint8_t weightCheckMask;
  uint8_t weightCheckKnownMask;
  uint8_t activeMask;
  char activeSession[LOCK_COUNT][UUID_SIZE];
  int status;
  bool hasStaffUids;
  char staffUids[STAFF_CACHE_SIZE];
  char maintenanceId[UUID_SIZE];
  char clearFaultToken[UUID_SIZE];
  uint8_t clearFaultLocker;
  BayState bayStates[LOCK_COUNT];
  uint8_t receiptAckMask;
  // Staff command delivered with this status reply, if any.
  bool hasCommand;
  char commandToken[UUID_SIZE];
  char commandKind[16];
  char commandLocker[8];
  float commandGrams;
};

void newUuid(char (&out)[UUID_SIZE]);
bool validUuid(const char* text);
bool startNetwork();
bool submit(const Request& request);
bool receive(Reply& reply);
}
