#pragma once
#include "locker_api.h"

namespace locker::weight {
void start();
void setEnabled(bool on);
bool requestTare();
bool requestCalibrate(float grams);
bool takeResult(bool& ok, float& factorOut);
void tick(bool locked);
void open(Purpose purpose);
void close();
bool warning();
bool ready();
void clear();
void print();
}
