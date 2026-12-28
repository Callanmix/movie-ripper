FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive HOME=/home/cd-ripper XDG_CONFIG_HOME=/home/cd-ripper/.config
RUN apt-get update && apt-get install -y --no-install-recommends whipper cdparanoia ca-certificates python3-setuptools python3-mutagen ffmpeg eject cdrdao && rm -rf /var/lib/apt/lists/* && mkdir -p /home/cd-ripper/.config/whipper && chown -R 1000:24 /home/cd-ripper
# Bake the sr->sg cdrdao wrapper in with +x; a bind mount from a
# Windows checkout lost the exec bit and PATH skipped it silently.
COPY cdrdao-wrapper /usr/local/bin/cdrdao
COPY cdparanoia-wrapper /usr/local/bin/cdparanoia
RUN chmod 755 /usr/local/bin/cdrdao /usr/local/bin/cdparanoia
WORKDIR /home/cd-ripper
ENTRYPOINT ["/usr/bin/sleep"]
CMD ["infinity"]