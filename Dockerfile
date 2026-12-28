FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    mesa-va-drivers \
    vainfo \
    libgl1-mesa-dri \
    python3 \
    python3-flask \
    python3-venv \
    sqlite3 \
    lsdvd \
    dvd+rw-tools \
    procps \
    eject \
    curl \
    jq \
    ca-certificates \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Ubuntu 24.04 ships an 'ubuntu' user/group at 1000; remove it so we can own that ID
RUN userdel -r ubuntu 2>/dev/null || true; \
    groupdel ubuntu 2>/dev/null || true; \
    groupadd --gid 1000 appgroup && \
    useradd --uid 1000 --gid 1000 --home-dir /app --shell /bin/bash --create-home appuser

# Add Video (YouTube -> Kids TV): yt-dlp in its own venv (the
# [default] extra carries yt-dlp-ejs) plus Deno, which yt-dlp needs
# for YouTube's JavaScript challenges -- without it formats above
# 360p quietly vanish. The venv is chowned to appuser below so the
# Add Video page's Update button can pip-upgrade yt-dlp in place;
# a rebuild also gets the then-current release.
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
# Rip workers shell out to `docker exec makemkv/whipper-audio`
# (they ran on the host before the container swap). CLI only; the
# socket is mounted in compose and DOCKER_GID grants access.
COPY --from=docker:cli /usr/local/bin/docker /usr/local/bin/docker
RUN python3 -m venv /app/venv \
    && /app/venv/bin/pip install --no-cache-dir -U pip "yt-dlp[default]"

WORKDIR /app

COPY station /app/station
COPY canonical /app/canonical
COPY config.toml /app/config.toml
COPY movie_ripper /app/movie_ripper
COPY app/ /app/control/

RUN mkdir -p /app/workers/pids \
             /app/workers/status \
             /app/movie_ripper/system/database \
             /data \
             /ripper/processed \
             /ripper/output \
             /ripper/library \
    && sed -i 's/\r$//' /app/control/*.sh /app/control/*.py \
                          /app/movie_ripper/runtime/*.sh \
                          /app/movie_ripper/runtime/lib/*.sh \
    && chmod +x /app/control/*.sh \
                /app/movie_ripper/runtime/*.sh \
                /app/movie_ripper/runtime/lib/*.sh \
    && chown -R appuser:appgroup /app /data /ripper

USER appuser

ENV STATION_CONFIG=/app/config.toml \
    TRANSCODE_PORT=8088 \
    WORKER_CONTROL_PORT=8000 \
    RIPPER_LOG_DIR=/app/workers/status \
    RIPPER_PID_DIR=/app/workers/pids \
    RIPPER_OUTPUT_DIR=/ripper/output \
    RIP_CYCLE_SCRIPT=/app/movie_ripper/runtime/rip-cycle.sh

EXPOSE 8088 8000

ENTRYPOINT ["/app/control/entrypoint.sh"]
