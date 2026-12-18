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
    sqlite3 \
    lsdvd \
    eject \
    curl \
    ca-certificates \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Create app group/user only if they don't already exist (to handle server with existing GID 1000)
RUN groupadd --gid 1000 appgroup 2>/dev/null || true && \
    useradd --uid 1000 --gid 1000 --home-dir /app --shell /bin/bash --create-home appuser 2>/dev/null || true

WORKDIR /app

COPY station /app/station
COPY config.toml /app/config.toml
COPY movie_ripper/runtime /app/movie_ripper/runtime
COPY movie_ripper/config /app/movie_ripper/config
COPY movie_ripper/queue_manager.py /app/movie_ripper/queue_manager.py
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
