# CPU environment for the MRI-to-3D pipeline. Contains no source code, weights or patient data.
# Build from the repository root:
#   docker build -t spine-3d --build-arg UID=$(id -u) reconstruction
# Run offline (--network none) with the repository mounted read-only at /app.
# Under rootless Docker add --user 0:0, which maps to your own host account.
FROM python:3.13-slim

# Shared libraries needed by MeshLib and OpenMP.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# The upstream trainer installer writes into the nnU-Net package at run time,
# so the environment belongs to the unprivileged user that runs the jobs.
ARG UID=1000
RUN useradd --create-home --uid ${UID} spine && install -d -o spine /opt/env /app
USER spine
RUN python -m venv /opt/env
ENV PATH=/opt/env/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# Same pinned versions as requirements.txt, from the CPU index to skip the CUDA libraries.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \
    torch==2.15.0+cpu torchvision==0.29.2+cpu
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /app
