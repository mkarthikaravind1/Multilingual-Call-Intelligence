#!/bin/sh
set -eu

/opt/asterisk-config/render-config.sh /etc/asterisk
chown -R asterisk:asterisk /etc/asterisk /var/lib/asterisk /var/spool/asterisk /var/log/asterisk
mkdir -p /run/asterisk
chown asterisk:asterisk /run/asterisk

exec asterisk -f -U asterisk -G asterisk
