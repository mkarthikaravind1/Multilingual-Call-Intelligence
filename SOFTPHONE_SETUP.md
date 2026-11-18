# Softphone Client Configuration Guide

## 1. Network Requirements
- Asterisk PBX Host IP: `172.19.74.30`
- SIP Port: `5060` (UDP)
- RTP Audio Ports: `10000 - 20000` (UDP)

## 2. Customer Client: Linphone (Windows / Mobile)
1. Open Linphone and click **Add Account** -> **Use a SIP Account**.
2. Credentials:
   - **Username:** `1001`
   - **SIP Domain:** `172.19.74.30`
   - **Password:** `CustomerPass1001!`
   - **Transport:** `UDP`
3. Click **Connection** (Status turns Green).

## 3. Executive Client: MicroSIP (Windows)
1. In MicroSIP, click Arrow ➔ **Add Account**:
   - **Account Name:** `Executive 1002`
   - **SIP Server:** `172.19.74.30`
   - **SIP Proxy:** `172.19.74.30`
   - **Username / User:** `1002`
   - **Domain:** `172.19.74.30`
   - **Password:** `ExecutivePass1002!`
2. Click **Save** (Status turns Online).

## 4. Dialing
- To test audio: Dial `600` (Echo Test).
- To start customer call: Dial `1002` from Linphone.
