// The parts around DeepStream that have to be in C++:
//  * NvDsInferParseYolox: box parser that nvinferserver calls for every frame.
//  * ng_batch: turns the metadata of a batched buffer into JSON and prepares what nvdsosd draws.
//  * ng_batch_inferred: whether a batch has been through inference.
#include <gst/gst.h>

#include <algorithm>
#include <cstdio>
#include <map>
#include <string>
#include <vector>

#include "gstnvdsmeta.h"
#include "nvdsinfer_custom_impl.h"
#include "nvdstracker.h"
#include "overlay.h"
#include "scores.h"
#include "yolox.h"

static_assert(ng::Scores::untracked == UNTRACKED_OBJECT_ID);

extern "C" bool NvDsInferParseYolox(std::vector<NvDsInferLayerInfo> const &layers,
                                    NvDsInferNetworkInfo const &net,
                                    NvDsInferParseDetectionParams const &params,
                                    std::vector<NvDsInferObjectDetectionInfo> &out) {
  if (layers.empty() || !layers[0].buffer) return false;
  const auto &layer = layers[0];
  const auto &dims = layer.inferDims;
  const unsigned row = dims.numDims ? dims.d[dims.numDims - 1] : 0;
  if (layer.dataType != FLOAT || row < 6) {
    fprintf(stderr, "The model's output is not the float32 output of YOLOX (type %d, last size %u)\n",
            static_cast<int>(layer.dataType), row);
    return false;
  }
  for (const auto &box :
       ng::decode_yolox(static_cast<const float *>(layer.buffer), dims.numElements / row, row,
                        net.width, net.height, params.perClassPreclusterThreshold)) {
    NvDsInferObjectDetectionInfo o{};
    o.classId = box.class_id;
    o.detectionConfidence = box.score;
    o.left = box.left;
    o.top = box.top;
    o.width = box.width;
    o.height = box.height;
    out.push_back(o);
  }
  return true;
}
CHECK_CUSTOM_PARSE_FUNC_PROTOTYPE(NvDsInferParseYolox);

static void quote(std::string &s, const char *v) {
  s += '"';
  for (; *v; ++v) {
    if (*v == '"' || *v == '\\') s += '\\';
    if (static_cast<unsigned char>(*v) >= 0x20) s += *v;
  }
  s += '"';
}

static void style(NvDsObjectMeta *o, const ng::Label &placed, float font_size) {
  static char font[] = "Sans";
  const NvOSD_ColorParams accent{0xff / 255.0, 0x84 / 255.0, 0x69 / 255.0, 1.0};
  o->rect_params.border_color = accent;
  o->rect_params.border_width = 2;
  auto &label = o->text_params;
  g_free(label.display_text);
  label.display_text = placed.text.empty() ? nullptr : g_strdup(placed.text.c_str());
  label.x_offset = placed.at.x;
  label.y_offset = placed.at.y;
  label.font_params.font_name = font;
  label.font_params.font_size = static_cast<unsigned>(font_size);
  label.font_params.font_color = NvOSD_ColorParams{0.08, 0.06, 0.06, 1.0};  // readable on the accent
  label.set_bg_clr = !placed.text.empty();
  label.text_bg_clr = accent;
}

extern "C" int ng_batch_inferred(GstBuffer *buf) {
  NvDsBatchMeta *batch = gst_buffer_get_nvds_batch_meta(buf);
  for (NvDsMetaList *l = batch ? batch->frame_meta_list : nullptr; l; l = l->next)
    if (static_cast<NvDsFrameMeta *>(l->data)->bInferDone) return 1;
  return 0;
}

// Writes [{"source":0,"frame_id":1,"pts":0,"inferred":true,"frame_width":1920,"frame_height":1080,
// "detections":[...]}, ...] with all boxes, in pixels of the camera's own frame. Boxes below
// `min_score` are then taken out of the picture, and only there: the tracker is already done.
// An object that only the tracker found has the last score of the model. Without one it is left out.
// `columns` is the number of tiles in a row of the preview.
// Returns nullptr if there is nothing. The text is valid until the same thread calls this again.
extern "C" const char *ng_batch(GstBuffer *buf, float out_w, float out_h, float min_score,
                                int columns) {
  NvDsBatchMeta *batch = gst_buffer_get_nvds_batch_meta(buf);
  if (!batch) return nullptr;
  const float font_size = ng::font_size(out_h, columns);
  static thread_local std::string s;
  // By camera and track: where the labels of the last picture are. A pipeline has a thread of its own here.
  static thread_local std::map<unsigned, std::map<guint64, ng::Place>> places;
  static thread_local std::map<unsigned, ng::Scores> scores;
  s = "[";
  char t[256];
  for (NvDsMetaList *l = batch->frame_meta_list; l; l = l->next) {
    auto *f = static_cast<NvDsFrameMeta *>(l->data);
    const float sw = f->source_frame_width, sh = f->source_frame_height;
    if (sw <= 0 || sh <= 0) continue;
    // nvstreammux scales the frame to the output size and centres it between black bars.
    const float scale = std::min(out_w / sw, out_h / sh);
    const float ox = (out_w - sw * scale) / 2, oy = (out_h - sh * scale) / 2;
    if (s.size() > 1) s += ',';
    snprintf(t, sizeof t,
             "{\"source\":%u,\"frame_id\":%d,\"pts\":%lu,\"inferred\":%s,\"frame_width\":%.0f,"
             "\"frame_height\":%.0f,\"detections\":[",
             f->pad_index, f->frame_num, static_cast<unsigned long>(f->buf_pts),
             f->bInferDone ? "true" : "false", sw, sh);
    s += t;
    bool first = true;
    std::vector<NvDsObjectMeta *> shown, hidden;
    std::vector<ng::Object> objects;
    auto &last = places[f->pad_index];
    auto &known_scores = scores[f->pad_index];
    known_scores.next_picture(f->frame_num);
    for (NvDsMetaList *m = f->obj_meta_list; m; m = m->next) {
      auto *o = static_cast<NvDsObjectMeta *>(m->data);
      const float score = known_scores.score(o->object_id, o->confidence);
      if (score < 0) {
        // A track begins with an object that the model found, but the tracker can wait some pictures
        // before it shows the track. So this one gets its score when the model sees it next. Until then
        // nobody can say whether it is above a threshold, and any number would be invented.
        hidden.push_back(o);
        continue;
      }
      const auto &b = o->rect_params;
      const float x1 = std::clamp((b.left - ox) / scale, 0.f, sw);
      const float y1 = std::clamp((b.top - oy) / scale, 0.f, sh);
      const float x2 = std::clamp((b.left + b.width - ox) / scale, 0.f, sw);
      const float y2 = std::clamp((b.top + b.height - oy) / scale, 0.f, sh);
      if (!first) s += ',';
      first = false;
      snprintf(t, sizeof t, "{\"xyxy\":[%.1f,%.1f,%.1f,%.1f],\"score\":%.3f,\"class\":", x1, y1, x2,
               y2, score);
      s += t;
      quote(s, o->obj_label);
      if (o->object_id != UNTRACKED_OBJECT_ID)
        snprintf(t, sizeof t, ",\"track_id\":%lu}", static_cast<unsigned long>(o->object_id));
      else
        snprintf(t, sizeof t, ",\"track_id\":null}");
      s += t;
      if (ng::drawn(score, min_score)) {
        shown.push_back(o);
        const auto known = last.find(o->object_id);
        objects.push_back({o->obj_label, score, b.left, b.top, b.width, b.height,
                           known == last.end() ? ng::Place::none : known->second});
      } else {
        hidden.push_back(o);
      }
    }
    s += "]}";
    for (auto *o : hidden) nvds_remove_obj_meta_from_frame(f, o);
    const auto labels = ng::lay_out(objects, font_size, columns, out_w, out_h);
    last.clear();
    for (size_t i = 0; i < shown.size(); i++) {
      style(shown[i], labels[i], font_size);
      if (shown[i]->object_id != UNTRACKED_OBJECT_ID) last[shown[i]->object_id] = labels[i].place;
    }
  }
  s += ']';
  return s.c_str();
}
