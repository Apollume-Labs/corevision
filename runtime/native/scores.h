// The scores of tracked objects. No DeepStream in here, so it can be tested anywhere.
#pragma once
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <iterator>
#include <map>

namespace ng {

// Remembers for each track of one camera what the model said last.
//
// Between the pictures that the model sees, and when it misses an object, only the tracker finds it.
// DeepStream then gives the object a confidence of -0.1, and the tracker has a number of its own: how
// well it can follow, near 1 most of the time. That says nothing about what the object is, so it is
// never used as a score.
class Scores {
 public:
  static constexpr uint64_t untracked = ~uint64_t{0};
  // In pictures of the camera. Longer than the default tracker follows an object that it cannot see.
  static constexpr int forget_after = 100;

  // Call it first for each picture. `number` is counted by nvstreammux for each camera.
  void next_picture(int number) {
    if (number < now_) tracks_.clear();  // the camera starts again, and its tracks may too
    now_ = number;
    for (auto i = tracks_.begin(); i != tracks_.end();)
      i = now_ - i->second.seen > forget_after ? tracks_.erase(i) : std::next(i);
  }

  // The score of an object in this picture, from 0 to 1, or -1 when the model has not given any yet.
  float score(uint64_t track, float confidence) {
    const bool from_model = confidence >= 0;  // false also for NaN
    confidence = std::min(confidence, 1.f);
    if (track == untracked) return from_model ? confidence : -1;
    if (from_model) {
      tracks_[track] = {confidence, now_};
      return confidence;
    }
    const auto known = tracks_.find(track);
    if (known == tracks_.end()) return -1;
    known->second.seen = now_;
    return known->second.score;
  }

  std::size_t size() const { return tracks_.size(); }

 private:
  struct Track {
    float score;
    int seen;
  };
  std::map<uint64_t, Track> tracks_;
  int now_ = 0;
};

}  // namespace ng
