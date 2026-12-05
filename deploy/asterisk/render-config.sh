#!/bin/sh
# Writes Asterisk's configuration into a folder, taking the passwords from the
# environment so that none is ever stored in this repository.
#
#   ARI_USERNAME=bridge ARI_PASSWORD=... SOFTPHONES=1002:a-long-password \
#     deploy/asterisk/render-config.sh /etc/asterisk
#
# SOFTPHONES   comma-separated extension:password[:phone number shown as caller]
# SIP_PORT     the UDP port for SIP (default 5060)
# SIP_PUBLIC_IP  this server's public address, when it is behind NAT (AWS)
# SIP_LOCAL_NET  the private network behind that NAT (default 172.16.0.0/12)
# TRUNK_HOST   the carrier's SIP server; TRUNK_USERNAME and TRUNK_PASSWORD
#              when the carrier asks this server to register
# SIP_ALLOWED_NETWORKS  required: comma-separated networks (192.0.2.0/24) whose
#              SIP requests are answered, the trunk's and the softphones';
#              all others are dropped. "any" answers every network (a local
#              test only: SIP scanners find an open server within minutes).
set -eu

output=${1:?usage: render-config.sh OUTPUT_FOLDER}
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
min_password_length=12

fail() {
    echo "render-config: $1" >&2
    exit 1
}

check_password() {
    case $2 in
        *[!A-Za-z0-9._~-]*) fail "$1 may only use letters, digits and . _ ~ -" ;;
    esac
    [ "${#2}" -ge "$min_password_length" ] ||
        fail "$1 must be at least $min_password_length characters"
}

: "${ARI_USERNAME:?ARI_USERNAME is required}"
: "${ARI_PASSWORD:?ARI_PASSWORD is required}"
: "${SOFTPHONES=}"
: "${SIP_PORT:=5060}"
: "${SIP_PUBLIC_IP=}"
: "${SIP_LOCAL_NET=172.16.0.0/12}"
: "${TRUNK_HOST=}"
: "${TRUNK_USERNAME=}"
: "${TRUNK_PASSWORD=}"
: "${SIP_ALLOWED_NETWORKS=}"

case $ARI_USERNAME in
    *[!A-Za-z0-9_-]*) fail "ARI_USERNAME may only use letters, digits, _ and -" ;;
esac
check_password ARI_PASSWORD "$ARI_PASSWORD"
case $SIP_PORT in
    '' | *[!0-9]*) fail "SIP_PORT must be a port number" ;;
esac
[ -n "$SOFTPHONES$TRUNK_HOST" ] || fail "set SOFTPHONES or TRUNK_HOST: nothing could make a call"

# Only the listed networks may send SIP requests (res_pjsip_acl).
acl_lines=""
allowed=$(printf '%s' "$SIP_ALLOWED_NETWORKS" | tr -d ' ')
case $allowed in
    '') fail "set SIP_ALLOWED_NETWORKS to the trunk's and the softphones' networks (or \"any\" for a local test)" ;;
    any) echo "render-config: warning: SIP_ALLOWED_NETWORKS=any answers SIP from every network" >&2 ;;
    *)
        acl_lines="
[sip-acl]
type=acl
deny=0.0.0.0/0.0.0.0
permit=127.0.0.1/32"
        old_ifs=$IFS
        IFS=,
        for network in $allowed; do
            [ -n "$network" ] || continue
            case $network in
                *[!0-9./]* | */*/* | .* | */) fail "SIP_ALLOWED_NETWORKS: '$network' is not an IPv4 address or network" ;;
            esac
            acl_lines="$acl_lines
permit=$network"
        done
        IFS=$old_ifs
        ;;
esac

mkdir -p "$output"
cp "$here"/config/*.conf "$output"/

umask 077
{
    cat <<EOF
[general]
enabled=yes

[$ARI_USERNAME]
type=user
read_only=no
password=$ARI_PASSWORD
password_format=plain
EOF
} >"$output/ari.conf"

nat_lines=""
if [ -n "$SIP_PUBLIC_IP" ]; then
    nat_lines="local_net=$SIP_LOCAL_NET
local_net=127.0.0.1/32
external_media_address=$SIP_PUBLIC_IP
external_signaling_address=$SIP_PUBLIC_IP"
fi

{
    cat <<EOF
[global]
type=global
user_agent=Call Intelligence PBX
$acl_lines

[transport-udp]
type=transport
protocol=udp
bind=0.0.0.0:$SIP_PORT
$nat_lines

[endpoint-defaults](!)
type=endpoint
transport=transport-udp
disallow=all
allow=ulaw,alaw
direct_media=no
rtp_symmetric=yes
force_rport=yes
rewrite_contact=yes
EOF

    old_ifs=$IFS
    IFS=,
    for entry in $SOFTPHONES; do
        IFS=$old_ifs
        entry=$(printf '%s' "$entry" | tr -d ' ')
        [ -n "$entry" ] || continue
        extension=${entry%%:*}
        rest=${entry#*:}
        [ "$rest" != "$entry" ] || fail "SOFTPHONES entry for $extension has no password"
        password=${rest%%:*}
        number=""
        [ "$rest" = "$password" ] || number=${rest#*:}
        case $extension in
            '' | *[!0-9]*) fail "a softphone extension must be digits, not '$extension'" ;;
        esac
        check_password "the password of softphone $extension" "$password"
        case $number in
            *[!0-9+]*) fail "the number of softphone $extension must be digits" ;;
        esac

        printf '\n[%s](endpoint-defaults)\ncontext=from-softphones\nauth=%s-auth\naors=%s\n' \
            "$extension" "$extension" "$extension"
        [ -z "$number" ] || printf 'callerid="%s" <%s>\n' "$extension" "$number"
        printf '\n[%s-auth]\ntype=auth\nauth_type=userpass\nusername=%s\npassword=%s\n' \
            "$extension" "$extension" "$password"
        printf '\n[%s]\ntype=aor\nmax_contacts=1\nremove_existing=yes\nqualify_frequency=30\n' \
            "$extension"
        IFS=,
    done
    IFS=$old_ifs

    if [ -n "$TRUNK_HOST" ]; then
        cat <<EOF

[trunk](endpoint-defaults)
context=from-trunk
aors=trunk
EOF
        [ -z "$TRUNK_USERNAME" ] || printf 'outbound_auth=trunk-auth\n'
        cat <<EOF

[trunk]
type=aor
contact=sip:$TRUNK_HOST
qualify_frequency=60

[trunk-identify]
type=identify
endpoint=trunk
match=$TRUNK_HOST
EOF
        if [ -n "$TRUNK_USERNAME" ]; then
            check_password TRUNK_PASSWORD "$TRUNK_PASSWORD"
            cat <<EOF

[trunk-auth]
type=auth
auth_type=userpass
username=$TRUNK_USERNAME
password=$TRUNK_PASSWORD

[trunk-registration]
type=registration
transport=transport-udp
outbound_auth=trunk-auth
server_uri=sip:$TRUNK_HOST
client_uri=sip:$TRUNK_USERNAME@$TRUNK_HOST
retry_interval=60
EOF
        fi
    fi
} >"$output/pjsip.conf"

echo "render-config: wrote Asterisk's configuration to $output"
