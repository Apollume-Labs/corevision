// How boxes are labelled in the preview. No DeepStream in here, so it can be tested anywhere.
#pragma once
#include <algorithm>
#include <cmath>
#include <string>

namespace ng {

// The precision of the events, so that the preview and the lists agree about a minimum score.
inline float rounded(float score) { return std::round(score * 1000) / 1000; }

inline bool drawn(float score, float min_score) { return rounded(score) >= min_score - 1e-6f; }

// "bus", 0.94 gives "Bus 94%".
inline std::string label_text(std::string name, float score) {
  if (!name.empty() && name[0] >= 'a' && name[0] <= 'z') name[0] -= 'a' - 'A';
  return name + ' ' + std::to_string(std::lround(rounded(score) * 100)) + '%';
}

struct Point {
  unsigned x, y;
};

// Where the label goes, in pixels of a picture that is later shown at 1/`shrink` of its size: above
// the box, or into its top when there is no room above, and never beyond the right edge.
inline Point place_label(const std::string &text, float left, float top, float font_size,
                         float shrink, float width, float height) {
  // Characters of more than one byte count once.
  const auto length = std::count_if(text.begin(), text.end(), [](char c) {
    return (static_cast<unsigned char>(c) & 0xC0) != 0x80;
  });
  const float text_width = length * font_size * 0.8f * shrink;  // a little more than it needs
  const float text_height = font_size * 1.7f * shrink;
  const float x = std::clamp(left, 0.f, std::max(0.f, width - text_width));
  const float y = top >= text_height ? top - text_height : top;
  return {static_cast<unsigned>(x),
          static_cast<unsigned>(std::clamp(y, 0.f, std::max(0.f, height - text_height)))};
}

}  // namespace ng
