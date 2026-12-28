# The base image is under NVIDIA's licence terms: build this locally, and do not push the result to a
# registry (docs/THIRD_PARTY.md).
# deepstream:9.1-triton-multiarch
FROM nvcr.io/nvidia/deepstream@sha256:fd31f5b44ababdbdee8cd397a375e888191b49e402ac237254a4cdc239130f5b
# FastAPI and pydantic are part of the base image. GStreamer needs glib-networking for rtsps cameras.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-rtsp-server-1.0 glib-networking \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir --break-system-packages uvicorn==0.58.0
WORKDIR /app
COPY native native
RUN g++ -std=c++17 -O2 -Wall -Wno-deprecated-declarations -shared -fPIC native/ng_ds.cpp \
      -o /app/libng_ds.so \
      -I/opt/nvidia/deepstream/deepstream/sources/includes -I/usr/local/cuda/include \
      $(pkg-config --cflags --libs gstreamer-1.0) \
      -L/opt/nvidia/deepstream/deepstream/lib -lnvdsgst_meta -lnvds_meta \
      -Wl,-rpath,/opt/nvidia/deepstream/deepstream/lib
# With Triton's own client, which is part of the base image.
RUN g++ -std=c++17 -O2 -Wall native/model_limit.cpp -o /app/ng_model_limit \
      -I/opt/tritonclient/include -L/opt/tritonclient/lib -lgrpcclient \
      -Wl,-rpath,/opt/tritonclient/lib
# From infra/deepstream/templates, see docker-compose.yml.
COPY --from=templates nvinferserver.pbtxt.tmpl templates/
COPY labels labels
COPY nightglass_runtime nightglass_runtime
COPY smoke.py .
# Compose has to set NVIDIA_DRIVER_CAPABILITIES as well: decoding and encoding need "video".
ENV NVIDIA_DRIVER_CAPABILITIES=all PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# GStreamer keeps the list of its plugins in the home folder.
RUN useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin nightglass
USER nightglass
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4)"]
ENTRYPOINT []
CMD ["python3", "-m", "uvicorn", "--factory", "nightglass_runtime.api:create_deepstream_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
