# CUDA 13 PyTorch wheels require an R580+ host driver. Keep the CUDA 12.8
# base libraries for onnxruntime-gpu; PyTorch supplies its own CUDA 13 runtime.
FROM ghcr.io/astral-sh/uv:0.9.26 AS python-installer
FROM nvidia/cuda:12.8.1-cudnn-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libpq-dev \
    gcc \
    g++ \
    libsndfile1 \
    sox \
    xz-utils \
    ca-certificates \
    git \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# NVENC on Blackwell (RTX 5090) is driver-version sensitive in BOTH directions:
# - Old ffmpeg (apt 4.4) is built against an NVENC SDK too old for Blackwell.
# - R580+ drivers (CUDA 13) drop the older NVENC API generations, so ffmpeg 7.1
#   (SDK 12.x headers) ALSO fails with "OpenEncodeSessionEx failed: unsupported
#   device (2)". ffmpeg 8.x is built against NVENC SDK 13 headers and matches
#   R580-era drivers. Install the static 8.x build into /usr/local/bin so it
#   shadows the apt ffmpeg on PATH; the apt package stays for its shared libs
#   (torchaudio etc.).
ADD https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz /tmp/ffmpeg.tar.xz
RUN tar -xf /tmp/ffmpeg.tar.xz -C /tmp \
    && cp /tmp/ffmpeg-n8.1-latest-linux64-gpl-8.1/bin/ffmpeg /usr/local/bin/ffmpeg \
    && cp /tmp/ffmpeg-n8.1-latest-linux64-gpl-8.1/bin/ffprobe /usr/local/bin/ffprobe \
    && chmod +x /usr/local/bin/ffmpeg /usr/local/bin/ffprobe \
    && rm -rf /tmp/ffmpeg.tar.xz /tmp/ffmpeg-n8.1-latest-linux64-gpl-8.1 \
    && /usr/local/bin/ffmpeg -hide_banner -encoders | grep -q h264_nvenc

# Jammy's Python 3.11 package is a release candidate and lacks stdlib APIs
# needed by the patched dependencies. Install an explicit stable patch release.
COPY --from=python-installer /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN uv python install 3.11.14 --no-bin \
    && ln -s "$(uv python find --managed-python 3.11.14)" /usr/local/bin/python3.11 \
    && python3.11 -c 'import sys; assert sys.version_info[:3] == (3, 11, 14) and sys.version_info.releaselevel == "final"; assert hasattr(sys, "get_int_max_str_digits")' \
    && python3.11 -m venv /opt/worker-venv
ENV PATH="/opt/worker-venv/bin:${PATH}"

WORKDIR /worker

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir requests

# chatterbox-tts pins older torch/transformers versions; install without deps
# (torch already pinned in requirements) plus its light deps. 0.1.7 adds
# Chatterbox-Turbo (chatterbox.tts_turbo.ChatterboxTurboTTS).
RUN pip install --no-cache-dir --no-deps chatterbox-tts==0.1.7 \
    && pip install --no-cache-dir --no-deps pyloudnorm==0.1.1 \
    && pip install --no-cache-dir --constraint requirements.txt librosa==0.11.0 s3tokenizer resemble-perth conformer==0.3.2 diffusers==0.38.0 pykakasi omegaconf==2.3.0 \
    # s3tokenizer drags in the plain CPU `onnxruntime` wheel, which shadows
    # onnxruntime-gpu and silently drops InsightFace face detection (face
    # clustering AND the lip-sync face pass) to CPU. Strip it and force the
    # GPU wheel back so CUDAExecutionProvider survives.
    && pip uninstall -y onnxruntime

# Qwen's published metadata hard-pins vulnerable Transformers/Accelerate.
# Install its code without those pins, and resolve its lightweight runtime
# dependencies against the audited stack, just like legacy Chatterbox above.
# Gradio is only used by the demo CLI and excludes the audited Pillow 13 pin.
RUN pip install --no-cache-dir --no-deps qwen-tts==0.1.1 \
    && pip install --no-cache-dir --constraint requirements.txt librosa sox einops

COPY scripts/patch_tts_compat.py /tmp/patch_tts_compat.py
COPY scripts/tts_transformers_compat.py /tmp/tts_transformers_compat.py
RUN python3 /tmp/patch_tts_compat.py

RUN pip install --no-cache-dir --force-reinstall --no-deps onnxruntime-gpu==1.22.0 \
    # Verify with the same Python 3.11 environment used by Celery.
    && python3 -c "import onnxruntime as ort; assert 'CUDAExecutionProvider' in ort.get_available_providers(), ort.get_available_providers()"

# Import only: catch missing runtime dependencies before shipping the image.
# This does not download checkpoints or require a GPU.
RUN python3 -c "from chatterbox.mtl_tts import ChatterboxMultilingualTTS; from chatterbox.tts_turbo import ChatterboxTurboTTS; from qwen_tts import Qwen3TTSModel; from TTS.api import TTS; from pyannote.audio import Pipeline; from transformers import Florence2ForConditionalGeneration"
COPY scripts/smoke_qwen_compat.py /tmp/smoke_qwen_compat.py
RUN python3 /tmp/smoke_qwen_compat.py

# --- LatentSync (local lipsync engine) ---------------------------------------
# The upstream dependency pins clash with the worker stack and predate
# Blackwell support. The venv gets the same patched torch pin as the main env plus
# LatentSync's own deps; inference runs as a subprocess so VRAM is freed when
# each job exits. Checkpoints download at first use into the models_cache
# volume (see tasks/voice.py lipsync_video).
RUN git init /opt/latentsync \
    && git -C /opt/latentsync remote add origin https://github.com/bytedance/LatentSync \
    && git -C /opt/latentsync fetch --depth 1 origin a229c3948406bc2cf6eaf4873e662e70c6a04746 \
    && git -C /opt/latentsync checkout --detach FETCH_HEAD
# Inference uses InsightFace. MediaPipe is only imported by upstream's offline
# preprocess/eval tools, which this application does not run; omit it rather
# than downgrade protobuf to satisfy its obsolete <5 dependency constraint.
RUN python3.11 -m venv /opt/latentsync-venv \
    && /opt/latentsync-venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/latentsync-venv/bin/pip install --no-cache-dir \
        torch==2.13.0+cu130 torchvision==0.28.0+cu130 --index-url https://download.pytorch.org/whl/cu130 \
    && /opt/latentsync-venv/bin/pip install --no-cache-dir \
        diffusers==0.38.0 transformers==5.10.4 decord==0.6.0 accelerate==1.16.0 \
        einops==0.7.0 omegaconf==2.3.0 opencv-python==4.9.0.80 \
        python_speech_features==0.6 librosa==0.10.1 scenedetect==0.6.1 \
        ffmpeg-python==0.2.0 imageio==2.31.1 imageio-ffmpeg==0.5.1 lpips==0.1.4 \
        face-alignment==1.4.1 huggingface-hub==1.5.0 numpy==1.26.4 kornia==0.8.0 \
        pillow==13.0.0 sentencepiece==0.2.3 protobuf==5.29.6 \
        insightface==0.7.3 onnxruntime-gpu==1.21.0 DeepCache==0.1.1 \
    && /opt/latentsync-venv/bin/pip uninstall -y onnxruntime \
    && /opt/latentsync-venv/bin/pip install --no-cache-dir --force-reinstall --no-deps onnxruntime-gpu==1.21.0 \
    && cd /opt/latentsync \
    && /opt/latentsync-venv/bin/python -c "import scripts.inference; import onnxruntime as ort; assert 'CUDAExecutionProvider' in ort.get_available_providers(), ort.get_available_providers()"

# The V3 language packs ship their matching decoder in the official demo
# runtime. Isolate it from legacy Chatterbox/Turbo and preserve the torch stack.
# Keep this after the expensive dependency layers for incremental upgrades.
COPY scripts/install_chatterbox_v3.py /tmp/install_chatterbox_v3.py
RUN python3 /tmp/install_chatterbox_v3.py \
    && PYTHONPATH=/opt/chatterbox-v3 python3 -c "from chatterbox_v3.tts import ChatterboxTTS"

COPY . .

ENV PYTHONPATH=/worker:/opt/chatterbox-v3
ENV PYTHONUNBUFFERED=1

# Default: run GPU queue. Override CMD in docker-compose for CPU workers.
CMD ["celery", "-A", "app", "worker", "--queues=gpu,cpu,ingest", "--concurrency=1", "--loglevel=info"]
