// Two small C entry points around DeepStream:
//  * NvDsInferParseYolox: box parser that nvinferserver calls for every frame.
//  * ng_batch_json: turns the metadata of a batched buffer into JSON.
#include <gst/gst.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "gstnvdsmeta.h"
#include "nvdsinfer_custom_impl.h"
#include "nvdstracker.h"

// YOLOX raw head: [anchors, 5 + classes], strides 8/16/32, xy as grid offsets, wh as log.
extern "C" bool NvDsInferParseYolox(std::vector<NvDsInferLayerInfo> const &layers,
                                    NvDsInferNetworkInfo const &net,
                                    NvDsInferParseDetectionParams const &params,
                                    std::vector<NvDsInferObjectDetectionInfo> &out) {
  if (layers.empty() || !layers[0].buffer) return false;
  const auto &dims = layers[0].inferDims;
  const unsigned stride_len = dims.d[dims.numDims - 1];
  const unsigned anchors = dims.numElements / stride_len;
  if (stride_len < 6) return false;
  const unsigned classes = std::min(stride_len - 5, params.numClassesConfigured);
  const float *p = static_cast<const float *>(layers[0].buffer);
  unsigned i = 0;
  for (int stride : {8, 16, 32}) {
    const unsigned gw = net.width / stride, gh = net.height / stride;
    for (unsigned y = 0; y < gh; ++y) {
      for (unsigned x = 0; x < gw && i < anchors; ++x, ++i) {
        const float *r = p + static_cast<size_t>(i) * stride_len;
        if (r[4] < 0.05f) continue;
        const unsigned c = std::max_element(r + 5, r + 5 + classes) - (r + 5);
        const float score = r[4] * r[5 + c];
        if (score < params.perClassPreclusterThreshold[c]) continue;
        const float cx = (r[0] + x) * stride, cy = (r[1] + y) * stride;
        const float w = std::exp(r[2]) * stride, h = std::exp(r[3]) * stride;
        NvDsInferObjectDetectionInfo o{};
        o.classId = c;
        o.detectionConfidence = score;
        o.left = std::clamp(cx - w / 2, 0.f, net.width - 1.f);
        o.top = std::clamp(cy - h / 2, 0.f, net.height - 1.f);
        o.width = std::min(w, net.width - o.left);
        o.height = std::min(h, net.height - o.top);
        out.push_back(o);
      }
    }
  }
  return true;
}
CHECK_CUSTOM_PARSE_FUNC_PROTOTYPE(NvDsInferParseYolox);

static void quote(std::string &s, const char *v) {
  s += '"';
  for (; v && *v; ++v) {
    if (*v == '"' || *v == '\\') s += '\\';
    if (static_cast<unsigned char>(*v) >= 0x20) s += *v;
  }
  s += '"';
}

// Writes [{"source":0,"frame_id":1,"pts":0,"frame_width":1920,"frame_height":1080,"detections":[...]}, ...]
// with boxes in pixels of the camera's own frame, and puts the score into the text that nvdsosd draws.
// Returns the length, or -1 if it does not fit.
extern "C" int ng_batch_json(GstBuffer *buf, float out_w, float out_h, char *dst, int cap) {
  NvDsBatchMeta *batch = gst_buffer_get_nvds_batch_meta(buf);
  if (!batch) return -1;
  std::string s = "[";
  char t[200];
  for (NvDsMetaList *l = batch->frame_meta_list; l; l = l->next) {
    auto *f = static_cast<NvDsFrameMeta *>(l->data);
    const float sw = f->source_frame_width, sh = f->source_frame_height;
    // nvstreammux scales the frame to the output size and centres it between black bars.
    const float scale = std::min(out_w / sw, out_h / sh);
    const float ox = (out_w - sw * scale) / 2, oy = (out_h - sh * scale) / 2;
    if (s.size() > 1) s += ',';
    snprintf(t, sizeof t, "{\"source\":%u,\"frame_id\":%d,\"pts\":%lu,\"frame_width\":%.0f,\"frame_height\":%.0f,\"detections\":[",
             f->pad_index, f->frame_num, static_cast<unsigned long>(f->buf_pts), sw, sh);
    s += t;
    bool first = true;
    for (NvDsMetaList *m = f->obj_meta_list; m; m = m->next) {
      auto *o = static_cast<NvDsObjectMeta *>(m->data);
      const float score = std::clamp<float>(o->confidence >= 0 ? o->confidence : o->tracker_confidence, 0.f, 1.f);
      const auto &b = o->rect_params;
      const float x1 = std::clamp((b.left - ox) / scale, 0.f, sw), y1 = std::clamp((b.top - oy) / scale, 0.f, sh);
      const float x2 = std::clamp((b.left + b.width - ox) / scale, 0.f, sw);
      const float y2 = std::clamp((b.top + b.height - oy) / scale, 0.f, sh);
      const bool tracked = o->object_id != UNTRACKED_OBJECT_ID;
      if (!first) s += ',';
      first = false;
      snprintf(t, sizeof t, "{\"xyxy\":[%.1f,%.1f,%.1f,%.1f],\"score\":%.3f,\"class\":", x1, y1, x2, y2, score);
      s += t;
      quote(s, o->obj_label);
      if (tracked)
        snprintf(t, sizeof t, ",\"track_id\":%lu}", static_cast<unsigned long>(o->object_id));
      else
        snprintf(t, sizeof t, ",\"track_id\":null}");
      s += t;
      g_free(o->text_params.display_text);
      o->text_params.display_text = tracked
          ? g_strdup_printf("%s %.2f #%lu", o->obj_label, score, static_cast<unsigned long>(o->object_id))
          : g_strdup_printf("%s %.2f", o->obj_label, score);
    }
    s += "]}";
  }
  s += ']';
  if (static_cast<int>(s.size()) >= cap) return -1;
  memcpy(dst, s.c_str(), s.size() + 1);
  return s.size();
}
