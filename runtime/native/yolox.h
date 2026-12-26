// Decodes the raw output of YOLOX. No DeepStream in here, so it can be tested anywhere.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <vector>

namespace ng {

struct Box {
  unsigned class_id;
  float score, left, top, width, height;
};

// `p` holds rows of `row` values: x, y, w, h, objectness, one score per class. x and y are offsets
// in the grids of strides 8, 16 and 32; w and h are logarithms. `thresholds` has one value per class.
inline std::vector<Box> decode_yolox(const float *p, size_t rows, unsigned row, unsigned net_width,
                                     unsigned net_height, const std::vector<float> &thresholds) {
  std::vector<Box> out;
  if (row < 6 || thresholds.empty()) return out;
  const unsigned classes = std::min<size_t>(row - 5, thresholds.size());
  // A score is never above the objectness, so most rows can be left out early.
  const float lowest = *std::min_element(thresholds.begin(), thresholds.begin() + classes);
  size_t i = 0;
  for (unsigned stride : {8u, 16u, 32u}) {
    for (unsigned y = 0; y < net_height / stride; ++y) {
      for (unsigned x = 0; x < net_width / stride && i < rows; ++x, ++i) {
        const float *r = p + i * row;
        if (!(r[4] >= lowest)) continue;  // also when it is not a number
        const unsigned c = std::max_element(r + 5, r + 5 + classes) - (r + 5);
        const float score = r[4] * r[5 + c];
        if (!(score >= thresholds[c])) continue;
        const float cx = (r[0] + x) * stride, cy = (r[1] + y) * stride;
        const float w = std::exp(r[2]) * stride, h = std::exp(r[3]) * stride;
        if (!std::isfinite(score + cx + cy + w + h)) continue;
        const float left = std::clamp(cx - w / 2, 0.f, net_width - 1.f);
        const float top = std::clamp(cy - h / 2, 0.f, net_height - 1.f);
        const float right = std::clamp(cx + w / 2, 0.f, static_cast<float>(net_width));
        const float bottom = std::clamp(cy + h / 2, 0.f, static_cast<float>(net_height));
        if (right <= left || bottom <= top) continue;
        out.push_back({c, score, left, top, right - left, bottom - top});
      }
    }
  }
  return out;
}

}  // namespace ng
