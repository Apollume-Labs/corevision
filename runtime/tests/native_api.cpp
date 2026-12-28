// Makes the headers in native/ callable from test_native.py.
#include <cstdint>
#include <cstring>
#include <map>
#include <vector>

#include "../native/overlay.h"
#include "../native/scores.h"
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

extern "C" unsigned test_line_width(float height, int columns, int followed) {
  return ng::line_width(height, columns, followed);
}

// Gives 8 lines of x1, y1, x2, y2.
extern "C" void test_corners(float left, float top, float box_width, float box_height, unsigned line,
                             float width, float height, unsigned *out) {
  for (const auto &l : ng::corners(left, top, box_width, box_height, line, width, height))
    for (const unsigned value : {l.from.x, l.from.y, l.to.x, l.to.y}) *out++ = value;
}

extern "C" float test_font_size(float height, int columns) { return ng::font_size(height, columns); }

extern "C" void test_label(const char *name, float score, float left, float top, float font_size,
                           float shrink, float width, float height, char *text, unsigned *at) {
  const auto label = ng::lay_out({{name, score, left, top, 10, 10}}, font_size, shrink, width, height)[0];
  std::strcpy(text, label.text.c_str());
  at[0] = label.at.x;
  at[1] = label.at.y;
}

// `boxes` holds score, left, top, width and height of each. Gives the place and the size of each label,
// in pixels of the tile, and a width of 0 where a box gets none. `places` are those of the picture before,
// 0 for none, and become those of this one.
extern "C" void test_layout(const char *const *names, const float *boxes, int count, int *places,
                            float font_size, float shrink, float width, float height, float *out) {
  std::vector<ng::Object> all;
  for (int i = 0; i < count; i++) {
    const float *b = boxes + 5 * i;
    all.push_back({names[i], b[0], b[1], b[2], b[3], b[4], static_cast<ng::Place>(places[i])});
  }
  for (const auto &label : ng::lay_out(all, font_size, shrink, width, height)) {
    const bool shown = !label.text.empty();
    const float values[] = {label.at.x / shrink, label.at.y / shrink,
                            shown ? ng::text_width(label.text, font_size) : 0,
                            shown ? ng::text_height(font_size) : 0};
    std::memcpy(out, values, sizeof values);
    out += 4;
    *places++ = static_cast<int>(label.place);
  }
}

// Objects one after the other. Gives the score of each, below 0 for none, and returns how many tracks
// are remembered at the end.
extern "C" int test_scores(const unsigned *cameras, const int *pictures, const uint64_t *tracks,
                           const float *confidences, int count, float *out) {
  std::map<unsigned, ng::Scores> scores;
  for (int i = 0; i < count; i++) {
    auto &camera = scores[cameras[i]];
    camera.next_picture(pictures[i]);
    out[i] = camera.score(tracks[i], confidences[i]);
  }
  size_t kept = 0;
  for (const auto &camera : scores) kept += camera.second.size();
  return static_cast<int>(kept);
}
