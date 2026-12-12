# SPDX-License-Identifier: GPL-2.0-only
# Linux build environment for hosts that cannot build natively (macOS; optionally others).
# The project's offline gate needs Linux (pidfds, ASan host tests), so macOS builds run here.
# Android host tools (NDK clang, build-tools, aapt2) are x86_64-only Linux binaries; on Apple
# Silicon they run through Rosetta/binfmt with the amd64 runtime libraries installed below,
# while Python, the JDK and the ASan host tests run natively as arm64.
FROM debian:trixie-slim
# The architecture comes from dpkg, not TARGETARCH: the legacy builder (docker CLI without
# buildx, as installed by Homebrew) leaves TARGETARCH unset.
RUN set -eux; \
    extra=""; \
    if [ "$(dpkg --print-architecture)" != "amd64" ]; then \
        dpkg --add-architecture amd64; \
        extra="libc6:amd64 libstdc++6:amd64 zlib1g:amd64 libncurses6:amd64"; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates python3 python3-venv build-essential clang libclang-rt-dev bash $extra; \
    rm -rf /var/lib/apt/lists/*
ENV SHIZUKA_TOOLCHAIN=/cache PYTHONDONTWRITEBYTECODE=1
WORKDIR /src
