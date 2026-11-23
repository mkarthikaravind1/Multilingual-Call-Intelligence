# Telugu & Kannada Test Calls (Evaluation Dataset)

This directory contains a suite of 10 realistic test calls (5 in Telugu, 5 in Kannada, code-mixed with English) designed to evaluate speech recognition (ASR), complaint categorization, sentiment analysis, and ICR assistant modules at a South Indian vehicle service centre.

> **Important Note:** All audio files in this evaluation set are **synthetic (text-to-speech)**, generated using Neural Text-to-Speech voices via `edge-tts` (`kn-IN-GaganNeural`, `kn-IN-SapnaNeural`, `te-IN-MohanNeural`, `te-IN-ShrutiNeural`), and are **not human speech recordings**. All names, vehicle numbers, and phone references are entirely fictitious.

---

## Calls & Labels Overview

| Call File (JSON & WAV) | Language | Scenario / Topic | Categories Raised | Customer Sentiment | Duration |
|---|---|---|---|---|---|
| `telugu_late_delivery_122s` | Telugu | Car delivery promised yesterday 5 PM, still delayed; advisor gave no updates, customer forced to book cabs. | `["Turnaround Time", "Communication"]` | `FRUSTRATED` | 122s |
| `telugu_high_bill_110s` | Telugu | Bill is ₹5,500 higher than estimate; AC disinfection added without consent; customer demands manager. | `["Cost", "Communication"]` | `ESCALATING` | 110s |
| `telugu_brake_noise_recurring_110s` | Telugu | Squeaking brake noise returned immediately after 40,000 km major service; complimentary pickup arranged. | `["Service Quality"]` | `NEGATIVE` | 110s |
| `telugu_spare_part_delay_116s` | Telugu | Bike clutch plate assembly out of stock from Chennai warehouse for 10 days; customer commuting by metro. | `["Parts Availability", "Turnaround Time"]` | `NEGATIVE` | 116s |
| `telugu_general_enquiry_happy_110s` | Telugu | Satisfied customer confirming complimentary wheel alignment and next scheduled service interval. | `[]` *(None)* | `POSITIVE` | 110s |
| `kannada_dirty_vehicle_113s` | Kannada | Car returned after paid interior deep cleaning with black grease on seat fabric and oily steering wheel. | `["Hygiene", "Cost"]` | `FRUSTRATED` | 113s |
| `kannada_rude_staff_billing_108s` | Kannada | Billing counter executive shouted, was arrogant, and threw bill when questioned about unexpected ₹3,000 charge. | `["Staff Behaviour", "Cost"]` | `ESCALATING` | 108s |
| `kannada_invoice_wrong_details_126s` | Kannada | Wrong vehicle registration number and misspelled owner name on invoice, delaying ₹25,000 insurance claim. | `["Documentation"]` | `NEGATIVE` | 126s |
| `kannada_no_callback_status_106s` | Kannada | Vehicle dropped at 9 AM for 30k periodic service; promised 3 PM update not given; 4 missed callbacks. | `["Communication", "Turnaround Time"]` | `FRUSTRATED` | 106s |
| `kannada_minor_enquiry_calm_111s` | Kannada | Polite customer inquiring about 3-year scooter battery warranty terms and 2nd free service schedule. | `[]` *(None)* | `NEUTRAL` | 111s |

---

## Audio Specifications

All audio files in `calls/` comply strictly with telephony evaluation standards:
- **Format:** Linear PCM WAV (`.wav`)
- **Channels:** 1 (Mono)
- **Sample Rate:** 16,000 Hz (16 kHz)
- **Bit Depth:** 16-bit Signed Integer
- **Pause between turns:** Randomized 0.35s to 0.85s natural conversational silences

---

## Setup & Rerun Instructions

### 1. Install Dependencies
Ensure Python 3.10+ is installed, then run:
```bash
pip install -r requirements.txt
```

### 2. Generate / Rerun Synthetic Audio
To synthesize or regenerate audio files:
```bash
python make_audio.py
```
*(The script automatically skips files that already have corresponding WAV audio).*

### 3. Validate Audio & Metadata Integrity
To run automated integrity checks:
```bash
python check_calls.py
```
This verifies:
- Exactly matching (JSON, WAV) pairs.
- Valid JSON format and strict category/sentiment taxonomy compliance.
- Line prefix formatting (`ICR: `, `CUSTOMER: `).
- Mono, 16kHz, 16-bit WAV audio within 30 to 180 seconds duration bounds.
