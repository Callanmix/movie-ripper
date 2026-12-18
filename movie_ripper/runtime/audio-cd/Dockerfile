FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive HOME=/home/cd-ripper XDG_CONFIG_HOME=/home/cd-ripper/.config
RUN apt-get update && apt-get install -y --no-install-recommends whipper cdparanoia ca-certificates python3-setuptools python3-mutagen ffmpeg eject cdrdao && rm -rf /var/lib/apt/lists/* && mkdir -p /home/cd-ripper/.config/whipper && chown -R 1000:24 /home/cd-ripper
WORKDIR /home/cd-ripper
ENTRYPOINT ["/usr/bin/sleep"]
CMD ["infinity"]