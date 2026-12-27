// The parts around DeepStream that have to be in C++:
//  * NvDsInferParseYolox: box parser that nvinferserver calls for every frame.
//  * ng_batch: turns the metadata of a batched buffer into JSON and prepares what nvdsosd draws.
//  * ng_batch_inferred: whether a batch has been through inference.
#include <gst/gst.h>

#include <algorithm>
#include <cstdio>
#include <string>
#include <vector>

#include "gstnvdsmeta.h"
#include "nvdsinfer_custom_impl.h"
#include "nvdstracker.h"
#include "overlay.h"
#include "yolox.h"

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

static float score_of(const NvDsObjectMeta *o) {
  return std::clamp<float>(o->confidence >= 0 ? o->confidence : o->tracker_confidence, 0.f, 1.f);
}

static void style(NvDsObjectMeta *o, float score, float font_size, float shrink, float width,
                  float height) {
  static char font[] = "Sans";
  const NvOSD_ColorParams accent{0xff / 255.0, 0x84 / 255.0, 0x69 / 255.0, 1.0};
  const std::string text = ng::label_text(o->obj_label, score, font_size, width / shrink);
  const auto at = ng::place_label(text, o->rect_params.left, o->rect_params.top, font_size, shrink,
                                  width, height);
  o->rect_params.border_color = accent;
  o->rect_params.border_width = 2;
  auto &label = o->text_params;
  g_free(label.display_text);
  label.display_text = g_strdup(text.c_str());
  label.x_offset = at.x;
  label.y_offset = at.y;
  label.font_params.font_name = font;
  label.font_params.font_size = static_cast<unsigned>(font_size);
  label.font_params.font_color = NvOSD_ColorParams{0.08, 0.06, 0.06, 1.0};  // readable on the accent
  label.set_bg_clr = !text.empty();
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
// `columns` is the number of tiles in a row of the preview.
// Returns nullptr if there is nothing. The text is valid until the same thread calls this again.
extern "C" const char *ng_batch(GstBuffer *buf, float out_w, float out_h, float min_score,
                                int columns) {
  NvDsBatchMeta *batch = gst_buffer_get_nvds_batch_meta(buf);
  if (!batch) return nullptr;
  const float font_size = ng::font_size(out_h, columns);
  static thread_local std::string s;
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
    std::vector<NvDsObjectMeta *> hidden;
    for (NvDsMetaList *m = f->obj_meta_list; m; m = m->next) {
      auto *o = static_cast<NvDsObjectMeta *>(m->data);
      const float score = score_of(o);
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
      if (ng::drawn(score, min_score))
        style(o, score, font_size, columns, out_w, out_h);
      else
        hidden.push_back(o);
    }
    s += "]}";
    for (auto *o : hidden) nvds_remove_obj_meta_from_frame(f, o);
    // Where labels overlap, the highest score shall be on top. nvdsosd draws the last one of a list
    // first, because the tiler copies the list and that turns it round.
    f->obj_meta_list = g_list_sort(f->obj_meta_list, [](gconstpointer a, gconstpointer b) {
      const float x = score_of(static_cast<const NvDsObjectMeta *>(a));
      const float y = score_of(static_cast<const NvDsObjectMeta *>(b));
      return x > y ? -1 : x < y ? 1 : 0;
    });
  }
  s += ']';
  return s.c_str();
}
