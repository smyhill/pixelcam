#include "../camera_bench/walk_button.h"

#include <cassert>

int main() {
  WalkButton button;
  assert(!button.update(true, 0));
  assert(!button.update(true, 1500));  // Held at boot.
  assert(!button.update(false, 1510));
  assert(!button.update(false, 1550));

  assert(!button.update(true, 1600));
  assert(!button.update(false, 1610));  // Contact bounce.
  assert(!button.update(true, 1620));
  assert(!button.update(true, 1660));
  assert(!button.update(false, 1750));
  assert(!button.update(false, 1790));  // Short tap.

  assert(!button.update(true, 1810));
  assert(!button.update(true, 1850));
  assert(!button.update(true, 3000));  // A hold alone has no side effects.
  assert(!button.update(false, 3010));
  assert(button.update(false, 3050));
  assert(!button.update(false, 3200));

  assert(!button.update(true, 3400));
  assert(!button.update(true, 3440));
  assert(!button.update(false, 4500));
  assert(button.update(false, 4540));  // Next deliberate press is a new gesture.
}
