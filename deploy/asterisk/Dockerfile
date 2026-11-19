# Ubuntu 26.04 packages Asterisk 22 (LTS).
FROM ubuntu:26.04

RUN apt-get update \
    && apt-get install -y --no-install-recommends asterisk asterisk-modules asterisk-moh-opsound-wav \
    && rm -rf /var/lib/apt/lists/* /etc/asterisk/*

COPY config /opt/asterisk-config/config
COPY render-config.sh /opt/asterisk-config/render-config.sh
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /opt/asterisk-config/render-config.sh /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
