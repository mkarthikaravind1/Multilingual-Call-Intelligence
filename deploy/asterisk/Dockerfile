# Ubuntu 26.04 packages Asterisk 22 (LTS).
FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd

RUN apt-get update \
    && apt-get install -y --no-install-recommends asterisk asterisk-modules asterisk-moh-opsound-wav \
    && rm -rf /var/lib/apt/lists/* /etc/asterisk/*

COPY config /opt/asterisk-config/config
COPY render-config.sh /opt/asterisk-config/render-config.sh
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /opt/asterisk-config/render-config.sh /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
