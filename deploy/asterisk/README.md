# Phone calls through Asterisk

Asterisk handles the calls and `telephony-bridge/` connects it to the backend.
Plivo stays available: `TELEPHONY_PROVIDER` chooses between them.

## Production

1. Generate three secrets:

   ```bash
   openssl rand -hex 32   # ASTERISK_BRIDGE_SECRET
   openssl rand -hex 16   # ARI_PASSWORD
   openssl rand -hex 16   # one for each softphone in SOFTPHONES
   ```

2. In `deploy/.env.production`, set `TELEPHONY_PROVIDER=asterisk`, remove the
   Plivo account lines, and fill in the "Telephony (Asterisk)" block, including
   `SIP_ALLOWED_NETWORKS` (see "SIP hardening" below).
3. Give each executive a dial target in User Management, such as
   `sip:1002@pbx.example.com`. The host must equal `SIP_DOMAIN`.
4. Start the stack with the Asterisk profile:

   ```bash
   docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.production --profile asterisk up -d --build
   ```

### Firewall

| Port | Protocol | Open to |
|---|---|---|
| 5060 | UDP | The SIP trunk and the softphones' networks only |
| 10000–10999 | UDP | The SIP trunk and the softphones' networks only |
| 8088 | TCP | Nobody. ARI listens on 127.0.0.1 |
| 40000–40199 | UDP | Nobody. The bridge listens on 127.0.0.1 |

Never open 5060 to the whole internet: SIP scanners find it within minutes.

### SIP hardening

Three layers, each working without the others:

1. **The firewall** above (the AWS security group), so that only the trunk's
   and the softphones' networks reach 5060.
2. **`SIP_ALLOWED_NETWORKS`** (required): Asterisk itself answers only these
   networks and drops everything else, even if the firewall is opened by
   mistake. Give the carrier's signalling addresses (ask the carrier) and the
   office networks the softphones use, for example
   `SIP_ALLOWED_NETWORKS=198.51.100.0/24,203.0.113.7/32`. Asterisk refuses to
   start without it. `any` turns the list off, for a local test only.
3. **fail2ban** on the server blocks an address after 5 failed sign-ins or
   refused requests in 10 minutes, for a day. Asterisk writes its logs to
   `/var/log/asterisk-callintel` on the server for this. Once, on the server:

   ```bash
   sudo apt install fail2ban
   sudo cp deploy/asterisk/fail2ban/asterisk-callintel.conf /etc/fail2ban/jail.d/
   sudo cp deploy/asterisk/fail2ban/logrotate-asterisk-callintel /etc/logrotate.d/asterisk-callintel
   sudo systemctl reload fail2ban
   sudo fail2ban-client status asterisk-callintel
   ```

   Add the carrier's addresses to `ignoreip` in the jail, so a misconfigured
   trunk is never blocked.

Not covered yet: encrypted SIP (TLS) and audio (SRTP). Both need a
certificate and matching softphone and carrier settings.

### SIP trunk

Set `TRUNK_HOST`, and `TRUNK_USERNAME` with `TRUNK_PASSWORD` if the carrier asks
this server to register. Check these against the carrier's instructions, as
each carrier's requirements differ. A location's phone number in the app must
match the number the carrier delivers.

## Local test without a trunk

This uses Ubuntu 26.04 in WSL, one laptop and one phone on the same Wi-Fi.

1. Let the phone reach WSL by adding this to `%UserProfile%\.wslconfig`, then
   run `wsl --shutdown`:

   ```ini
   [wsl2]
   networkingMode=mirrored
   ```

   Then allow incoming connections to WSL, in PowerShell as administrator:

   ```powershell
   Set-NetFirewallHyperVVMSetting -Name '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -DefaultInboundAction Allow
   ```

2. Install Asterisk and write its configuration, keeping this terminal open for
   step 4:

   ```bash
   sudo apt install asterisk
   # Mirrored WSL shares its ports with Windows, where MicroSIP holds 5060.
   export SIP_PORT=5062
   export ARI_USERNAME=bridge ARI_PASSWORD=$(openssl rand -hex 16)
   export SOFTPHONES="1001:$(openssl rand -hex 8):+919800000001,1002:$(openssl rand -hex 8)"
   # Your Wi-Fi network (the phone's), not the whole internet.
   export SIP_ALLOWED_NETWORKS=192.168.0.0/16
   sudo -E sh deploy/asterisk/render-config.sh /etc/asterisk
   sudo chown -R asterisk:asterisk /etc/asterisk
   sudo systemctl restart asterisk
   ```

3. Start the backend with these settings:

   ```text
   TELEPHONY_PROVIDER=asterisk
   ASTERISK_BRIDGE_SECRET=<a random value>
   ASTERISK_STREAM_BASE_URL=ws://127.0.0.1:8000
   ASTERISK_BRIDGE_CONTROL_URL=http://127.0.0.1:8099
   ASTERISK_ICR_DIAL_TARGETS=sip:1002@pbx.local
   ```

4. Start the bridge from `telephony-bridge/`:

   ```bash
   ARI_URL=http://127.0.0.1:8088 BACKEND_URL=http://127.0.0.1:8000 \
   ASTERISK_BRIDGE_SECRET=<same value> SIP_DOMAIN=pbx.local \
   TEST_PHONE_MAP=+919800000001=1001 FALLBACK_TARGETS=sip:1002@pbx.local \
   .venv/bin/python -m bridge
   ```

5. Sign in the softphones to the laptop's Wi-Fi address and port 5062 on UDP,
   using the passwords in `SOFTPHONES`: Linphone on the phone as `1001` (the customer) and
   MicroSIP on the laptop as `1002` (the executive). MicroSIP runs on the same
   machine as Asterisk, so its SIP Server and Domain are `127.0.0.1:5062`.
6. In the app, give the executive the dial target `sip:1002@pbx.local`.
7. Dial `600` for a sound check, then `1002` from Linphone for a real call.

To test an outgoing call, dial `9800000001` from MicroSIP.

To call from the app, sign in as that executive and press **Start new call**.
Enter `9800000001`: MicroSIP rings first, and Linphone rings once you answer.
**Complete call** hangs up both phones, and **Hold** puts the customer on hold.
