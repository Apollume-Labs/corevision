// How boxes are labelled in the preview. No DeepStream in here, so it can be tested anywhere.
#pragma once
#include <algorithm>
#include <cmath>
#include <string>

namespace ng {

// The precision of the events, so that the preview and the lists agree about a minimum score.
inline float rounded(float score) { return std::round(score * 1000) / 1000; }

inline bool drawn(float score, float min_score) { return rounded(score) >= min_score - 1e-6f; }

// In points, for a preview that is `height` pixels high and has `columns` tiles in a row. Letters get
// smaller in a grid, but less than the tiles do: 14, 11 and 10 points for 1, 2 and 3 columns at 720.
inline float font_size(float height, int columns) {
  return std::max(8.f, std::round(height / 50 / std::cbrt(static_cast<float>(columns))));
}

// The width of a label with its background, in pixels of the final picture. Never less than what
// nvdsosd draws, which uses the font DejaVu Sans at `font_size` points of 4/3 pixels.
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
  float width = font_size + 6;  // the background is wider than the text, by a little less than this
  for (const char c : text) {
    const auto byte = static_cast<unsigned char>(c);
    if ((byte & 0xC0) == 0x80) continue;  // characters of more than one byte count once
    // Other letters are at most this wide: Latin, Greek, Cyrillic and Arabic ones.
    const float units = byte >= ' ' && byte <= '~' ? advance[byte - ' '] : 1.43f * 2048;
    width += std::ceil(units / 2048 * size);  // the drawing can round each letter to whole pixels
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

struct Point {
  unsigned x, y;
};

// Where the label goes, in pixels of a picture that is later shown at 1/`shrink` of its size: above
// the box, or into its top when there is no room above, and never beyond the right or lower edge.
inline Point place_label(const std::string &text, float left, float top, float font_size,
                         float shrink, float width, float height) {
  // Measured with its background: 28 pixels for 14 points, 44 for 22.
  const float text_height = (font_size * 1.7f + 7) * shrink;
  const float x = std::clamp(left, 0.f, std::max(0.f, width - text_width(text, font_size) * shrink));
  const float y = top >= text_height ? top - text_height : top;
  return {static_cast<unsigned>(x),
          static_cast<unsigned>(std::clamp(y, 0.f, std::max(0.f, height - text_height)))};
}

}  // namespace ng
