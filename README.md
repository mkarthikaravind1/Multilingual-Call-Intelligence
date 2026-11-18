# Telephony & Live Call Integration Module
**Hive Crest Tech | Multilingual Customer Interaction Intelligence for Automotive Centers**

## Overview
This module integrates an **Asterisk 22 PBX** with softphones (Linphone for Customer `1001`, MicroSIP for Executive `1002`) and provides live dual-channel audio tapping to feed real-time multilingual ASR (Tamil, English, Telugu, Kannada, Malayalam, Tanglish) and analytics.

---

## Folder Structure
```text
telephony/
├── asterisk/
│   ├── pjsip.conf          # PJSIP UDP 5060 transport, endpoints 1001 & 1002, NAT traversal
│   ├── extensions.conf     # Dialplan: live call audio tap & unique CALL_ID generator
│   └── rtp.conf            # RTP port range (10000-20000)
├── bridge/
│   ├── server.py           # FastAPI backend & WebSocket /ws/live real-time audio streamer
│   ├── requirements.txt    # Python dependencies
│   └── static/
│       └── index.html      # Real-time call dashboard & live transcript UI
├── docs/
│   ├── DATA_CONTRACT.md    # Exact audio & JSON payload specifications for AI team
│   └── SOFTPHONE_SETUP.md  # Softphone connection guide (Linphone & MicroSIP)
└── README.md
```

---

## Quick Setup

### 1. Asterisk PBX Deployment
Copy the configuration files to your Asterisk server:
```bash
sudo cp asterisk/pjsip.conf /etc/asterisk/pjsip.conf
sudo cp asterisk/extensions.conf /etc/asterisk/extensions.conf
sudo asterisk -rx "pjsip reload"
sudo asterisk -rx "dialplan reload"
```

### 2. Live Audio Bridge Server
```bash
cd bridge
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 server.py
```
Open **http://localhost:8000** to view the live transcript and call status dashboard.

### 3. Making Calls
- Dial **600** for Echo Test (mic/audio check).
- Dial **1002** from Linphone (1001) to start a live call with the Service Executive.
