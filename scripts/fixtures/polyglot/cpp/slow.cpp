#include <iostream>
#include "mark.hpp"

int main() {
  if (tier() == "fast") {
    std::cerr << "a slow test ran in the fast tier\n";
    return 1;
  }
  return markRan("slow-ran") ? 0 : 1;
}
