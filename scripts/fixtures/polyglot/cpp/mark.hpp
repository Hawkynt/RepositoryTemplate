#pragma once
#include <cstdlib>
#include <fstream>
#include <string>

inline std::string tier() {
  const char* t = std::getenv("TEST_TIER");
  return t ? t : "";
}

inline bool markRan(const char* name) {
  const char* dir = std::getenv("TEST_RESULTS_DIR");
  if (!dir) return false;
  std::ofstream(std::string(dir) + "/" + name) << "ran\n";
  return true;
}
