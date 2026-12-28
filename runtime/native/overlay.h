// How objects are marked and labelled in the preview. No DeepStream in here, so it can be tested anywhere.
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <numeric>
#include <string>
#include <vector>

namespace ng {

// The precision of the events, so that the preview and the lists agree about a minimum score.
inline float rounded(float score) { return std::round(score * 1000) / 1000; }

inline bool drawn(float score, float min_score) { return rounded(score) >= min_score - 1e-6f; }

// In points, for a preview that is `height` pixels high and has `columns` tiles in a row. Letters get
// smaller in a grid, but less than the tiles do: 14, 11 and 10 points for 1, 2 and 3 columns at 720.
// Below 10 points nvdsosd draws the letters of 10 points.
inline float font_size(float height, int columns) {
  return std::max(10.f, std::round(height / 50 / std::cbrt(static_cast<float>(columns))));
}

// The width of a label with its background, in pixels of the final picture. Never less than what
// nvdsosd draws, as measured from 10 to 86 points: the font DejaVu Sans, a point being 4/3 pixels.
inline float text_width(const std::string &text, float font_size) {
  // The characters from space to "~", in 1/2048 of the letter size.
  static const short advance[] = {
      651,  821,  942,  1716, 1303, 1946, 1597, 563,  799,  799,  1024, 1716, 651,  739,
      651,  690,  1303, 1303, 1303, 1303, 1303, 1303, 1303, 1303, 1303, 1303, 690,  690,
      1716, 1716, 1716, 1087, 2048, 1401, 1405, 1430, 1577, 1294, 1178, 1587, 1540, 604,
      604,  1343, 1141, 1767, 1532, 1612, 1235, 1612, 1423, 1300, 1251, 1499, 1401, 2025,
      1403, 1251, 1403, 799,  690,  799,  1716, 1024, 1024, 1255, 1300, 1126, 1300, 1260,
      721,  1300, 1298, 569,  569,  1186, 569,  1995, 1298, 1253, 1300, 1300, 842,  1067,
      803,  1298, 1212, 1675, 1212, 1212, 1075, 1303, 690,  1303, 1716};
  const float size = font_size * 4 / 3;
  float width = font_size;  // the background is wider than the text by this, or by one pixel less
  for (const char c : text) {
    const auto byte = static_cast<unsigned char>(c);
    if ((byte & 0xC0) == 0x80) continue;  // characters of more than one byte count once
    // Other letters are at most this wide: Latin, Greek, Cyrillic and Arabic ones.
    const float units = byte >= ' ' && byte <= '~' ? advance[byte - ' '] : 1.43f * 2048;
    width += std::round(units / 2048 * size);  // each letter has whole pixels
  }
  return width;
}

// "bus", 0.94 gives "Bus 94%". When that is wider than `room`, the name is cut: "Fire h… 94%".
inline std::string label_text(std::string name, float score, float font_size, float room) {
  if (!name.empty() && name[0] >= 'a' && name[0] <= 'z') name[0] -= 'a' - 'A';
  const std::string percent = std::to_string(std::lround(rounded(score) * 100)) + '%';
  std::string text = name + ' ' + percent;
  while (text_width(text, font_size) > room) {
    if (name.empty()) return text_width(percent, font_size) > room ? "" : percent;
    while (!name.empty() && (static_cast<unsigned char>(name.back()) & 0xC0) == 0x80)
      name.pop_back();
    if (!name.empty()) name.pop_back();
    text = name + "\xE2\x80\xA6 " + percent;
  }
  return text;
}

// The height of a label with its background, in pixels of the final picture. Measured like the width.
inline float text_height(float font_size) { return font_size * 2.05f + 1.5f; }

struct Point {
  unsigned x, y;
};

struct Line {
  Point from, to;
};

// In pixels of a preview that is `height` high and has `columns` tiles in a row, so that lines are as thin
// in each tile of a grid as in a single picture. The followed object has thicker ones. nvdsosd draws a line
// about one pixel thinner than it is told, so one is added.
inline unsigned line_width(float height, int columns, bool followed) {
  const float thin = std::max(2.f, height / 360) * columns;
  return static_cast<unsigned>(std::lround(followed ? thin * 1.5f : thin)) + 1;
}

// The four corners of a box, two lines each, inside a picture of `width` x `height`. They cover the object
// less than a whole frame does.
inline std::array<Line, 8> corners(float left, float top, float box_width, float box_height,
                                   unsigned line, float width, float height) {
  const auto place = [](float value, float most) {
    return static_cast<unsigned>(std::lround(std::clamp(value, 0.f, std::max(0.f, most - 1))));
  };
  const float right = left + box_width, bottom = top + box_height;
  const float arm = std::min(box_width, box_height) * 0.24f;
  const float half = line / 2.f;  // so that the two lines of a corner meet
  const unsigned x1 = place(left, width), x2 = place(right, width);
  const unsigned y1 = place(top, height), y2 = place(bottom, height);
  const unsigned x1_out = place(left - half, width), x2_out = place(right + half, width);
  const unsigned x1_in = place(left + arm, width), x2_in = place(right - arm, width);
  const unsigned y1_in = place(top + arm, height), y2_in = place(bottom - arm, height);
  return {{
      {{x1_out, y1}, {x1_in, y1}},
      {{x1, y1}, {x1, y1_in}},
      {{x2_in, y1}, {x2_out, y1}},
      {{x2, y1}, {x2, y1_in}},
      {{x1_out, y2}, {x1_in, y2}},
      {{x1, y2_in}, {x1, y2}},
      {{x2_in, y2}, {x2_out, y2}},
      {{x2, y2_in}, {x2, y2}},
  }};
}

enum class Place { none, above, inside, below };

struct Object {
  std::string name;
  float score, left, top, width, height;
  Place last = Place::none;  // of its label in the picture before
};

struct Label {
  std::string text;  // empty: this box gets no label
  Point at;
  Place place = Place::none;
};

// The labels of one camera, in the order of `boxes`. All pixels are those of a picture that is later
// shown at 1/`shrink` of its size, while the letters keep theirs.
//
// No label covers another one, because the order in which nvdsosd draws them is not known. From the
// highest score to the lowest each one takes the first place that is free: above its box, inside at the
// top, or below. When none is, the box stays without a label.
//
// Scores change a little from picture to picture, and labels must not jump or blink with them. So a label
// stays where it was while that place is free, and gives way only to a score that is clearly higher.
inline std::vector<Label> lay_out(const std::vector<Object> &boxes, float font_size, float shrink,
                                  float width, float height) {
  constexpr float clearly = 0.1f;
  std::vector<size_t> order(boxes.size());
  std::iota(order.begin(), order.end(), 0);
  const auto rank = [&](size_t i) {
    return boxes[i].score + (boxes[i].last == Place::none ? 0 : clearly);
  };
  std::stable_sort(order.begin(), order.end(), [&](size_t a, size_t b) { return rank(a) > rank(b); });
  // The highest score always has its label.
  const auto first = std::max_element(order.begin(), order.end(), [&](size_t a, size_t b) {
    return boxes[a].score < boxes[b].score;
  });
  if (first != order.end()) std::rotate(order.begin(), first, first + 1);

  std::vector<Label> labels(boxes.size());
  struct Taken {
    float x, y, width;
  };
  std::vector<Taken> taken;
  const float h = text_height(font_size) * shrink;
  if (h > height) return labels;
  for (const size_t i : order) {
    const Object &box = boxes[i];
    const std::string text = label_text(box.name, box.score, font_size, width / shrink);
    if (text.empty()) continue;
    const float w = text_width(text, font_size) * shrink;
    const float x = std::floor(std::clamp(box.left, 0.f, std::max(0.f, width - w)));
    const bool room_above = box.top >= h;
    const auto take = [&](Place place) {
      float y = box.top - h;
      if (place == Place::inside) {
        // In a small box it would hide the object.
        if (room_above && box.height < 2 * h) return false;
        y = std::clamp(box.top, 0.f, height - h);
      } else if (place == Place::below) {
        y = box.top + box.height;
      }
      y = std::floor(y);
      if (y < 0 || y + h > height) return false;
      for (const Taken &t : taken)
        if (x < t.x + t.width && t.x < x + w && y < t.y + h && t.y < y + h) return false;
      taken.push_back({x, y, w});
      labels[i] = {text, {static_cast<unsigned>(x), static_cast<unsigned>(y)}, place};
      return true;
    };
    if (box.last != Place::none && take(box.last)) continue;
    for (const Place place : {Place::above, Place::inside, Place::below})
      if (take(place)) break;
  }
  return labels;
}

}  // namespace ng
