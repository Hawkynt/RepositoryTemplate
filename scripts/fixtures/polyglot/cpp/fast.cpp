#include "mark.hpp"

int main() {
  const std::string t = tier();
  if (t != "fast" && t != "full") return 1;
  return markRan("fast-ran") ? 0 : 1;
}
