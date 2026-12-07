# Pinned membench v2 sandbox image bundling Node >= 22.19, Pi 1.5.2, Bun, and Python 3.12.
# Build with configurable network mode if needed:
#   docker build --network=host -t membench-pi:1.5.2 src/membench/sandbox/docker
FROM node:22.19-bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash ca-certificates curl git make python3 python3-pip tar unzip \
    && rm -rf /var/lib/apt/lists/*

# Install pinned Pi coding agent inside the container (never resolves host nvm Node)
ARG PI_VERSION=1.5.2
RUN npm install -g "@mariozechner/pi-coding-agent@${PI_VERSION}" \
    && pi --version

# Install Bun for memory systems such as UniiChat
ARG BUN_VERSION=1.2.7
RUN curl -fsSL https://bun.sh/install | bash -s "bun-v${BUN_VERSION}" \
    && ln -s /root/.bun/bin/bun /usr/local/bin/bun \
    && bun --version

RUN mkdir -p /app /memlab/memory /memlab/memsys /run/membench \
    && echo "membench-v2" > /.memlab-sandbox

WORKDIR /app
