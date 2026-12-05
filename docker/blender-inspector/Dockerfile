# Build only with a digest-pinned Ubuntu base image:
# --build-arg UBUNTU_BASE_IMAGE=ubuntu:26.04@sha256:<64 lowercase hex chars>
ARG UBUNTU_BASE_IMAGE
FROM ${UBUNTU_BASE_IMAGE}

ARG UBUNTU_BASE_IMAGE
LABEL org.opencontainers.image.title="ARENA Blender Metadata Inspector"
LABEL org.opencontainers.image.description="Restricted, allowlisted Blender metadata inspection runtime"

RUN printf '%s' "${UBUNTU_BASE_IMAGE}" | grep -Eq '^[^@]+@sha256:[0-9a-f]{64}
    && apt-get install --yes --no-install-recommends \
       blender=5.0.1+dfsg-1ubuntu1 \
       libegl1 libegl-mesa0 libgl1 libglx-mesa0 libgbm1 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o root -g root -m 0555 /opt/arena /input /output \
    && test "$(blender --version | head -n 1)" = "Blender 5.0.1"

COPY --chown=root:root src/arena_worker/blender_inspect.py /opt/arena/blender_inspect.py
RUN chmod 0444 /opt/arena/blender_inspect.py

ENV HOME=/tmp
ENV TMPDIR=/tmp
WORKDIR /tmp
USER 10001:10001
 \
    || { echo "UBUNTU_BASE_IMAGE must be pinned by sha256 digest" >&2; exit 1; } \
    && apt-get update -qq \
    && apt-get update -qq \
    && apt-get install --yes --no-install-recommends \
       blender=5.0.1+dfsg-1ubuntu1 \
       libegl1 libegl-mesa0 libgl1 libglx-mesa0 libgbm1 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o root -g root -m 0555 /opt/arena /input /output \
    && test "$(blender --version | head -n 1)" = "Blender 5.0.1"

COPY --chown=root:root src/arena_worker/blender_inspect.py /opt/arena/blender_inspect.py
RUN chmod 0444 /opt/arena/blender_inspect.py

ENV HOME=/tmp
ENV TMPDIR=/tmp
WORKDIR /tmp
USER 10001:10001
