// Makes the headers in native/ callable from test_native.py.
#include <cstring>

#include "../native/overlay.h"
#include "../native/yolox.h"

extern "C" int test_decode(const float *p, int rows, int row, int width, int height,
                           const float *thresholds, int classes, float *out, int room) {
  const auto boxes = ng::decode_yolox(p, rows, row, width, height, {thresholds, thresholds + classes});
  int n = 0;
  for (const auto &b : boxes) {
    if (n == room) break;
    const float values[] = {static_cast<float>(b.class_id), b.score, b.left, b.top, b.width, b.height};
    std::memcpy(out + 6 * n++, values, sizeof values);
  }
  return n;
}

extern "C" int test_drawn(float score, float min_score) { return ng::drawn(score, min_score); }

extern "C" float test_font_size(float height, int columns) { return ng::font_size(height, columns); }

extern "C" void test_label(const char *name, float score, float left, float top, float font_size,
                           float shrink, float width, float height, char *text, unsigned *at) {
  const auto label = ng::label_text(name, score, font_size, width / shrink);
  std::strcpy(text, label.c_str());
  const auto point = ng::place_label(label, left, top, font_size, shrink, width, height);
  at[0] = point.x;
  at[1] = point.y;
}
