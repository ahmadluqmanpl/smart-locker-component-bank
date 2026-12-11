#pragma once
#include "locker_api.h"

namespace locker::weight {
void start();
void tick(bool locked);
void open(Purpose purpose);
void close();
bool warning();
bool ready();
void clear();
void print();
}
