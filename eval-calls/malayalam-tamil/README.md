# Malayalam and Tamil Evaluation Calls (Synthetic Audio)

This directory contains 10 evaluation calls (5 Malayalam-English code-mixed, 5 Tamil-English code-mixed) designed to test speech recognition, complaint detection, and sentiment analysis for an automotive service center call intelligence system.

> [!NOTE]
> **Important**: All audio files in this dataset are **synthetic** (generated using Microsoft Azure Neural Text-to-Speech via `edge-tts`), not human speech. All customer names, phone numbers, and vehicle registration numbers are fictitious.

---

## Dataset Overview

| Call File | Language | Story / Topic | Categories | Sentiment | Duration |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `malayalam_bill_too_high_103s` | Malayalam + English | Final bill was much higher than the initial estimate; unauthorized parts replaced | `Cost`, `Communication` | `FRUSTRATED` | ~103s |
| `malayalam_happy_inquiry_104s` | Malayalam + English | Satisfied customer checking extended warranty renewal procedure and offers | `[]` | `POSITIVE` | ~104s |
| `malayalam_job_delayed_113s` | Malayalam + English | Vehicle delivery delayed past promised time without advance update | `Turnaround Time` | `NEGATIVE` | ~113s |
| `malayalam_problem_returned_123s` | Malayalam + English | Engine vibration recurring immediately after service plus grease stains inside | `Service Quality`, `Hygiene` | `ESCALATING` | ~123s |
| `malayalam_rude_staff_93s` | Malayalam + English | Billing desk staff behaved dismissively and lounge amenities were deficient | `Staff Behaviour`, `Hospitality` | `NEGATIVE` | ~93s |
| `tamil_calm_status_query_72s` | Tamil + English | Calm status update check on routine first free service and pickup timing | `[]` | `NEUTRAL` | ~72s |
| `tamil_invoice_error_85s` | Tamil + English | Wrong vehicle number on bill and unrequested wheel alignment charge included | `Documentation`, `Cost` | `NEGATIVE` | ~85s |
| `tamil_part_unavailable_96s` | Tamil + English | Spare headlight assembly delayed without customer communication | `Parts Availability`, `Communication` | `FRUSTRATED` | ~96s |
| `tamil_service_defect_escalating_121s` | Tamil + English | Faulty brake replacement with noise followed by rude advisor behavior | `Service Quality`, `Staff Behaviour` | `ESCALATING` | ~121s |
| `tamil_vehicle_dirty_84s` | Tamil + English | Vehicle delivered dirty with muddy floor mats and stained glass after paid wash | `Hygiene` | `NEGATIVE` | ~84s |

---

## Call Structure & Format

Each call consists of a paired JSON and WAV file:
- `<call_id>.json`: Contains the conversation transcript (lines prefixed with `ICR: ` and `CUSTOMER: `), category labels, and customer sentiment.
- `<call_id>.wav`: 16 kHz mono, 16-bit PCM WAV audio with alternating male/female voices between the ICR and customer and natural inter-turn pauses (0.3s - 0.9s).

### Category Schema
- `Cost`: Billing discrepancy or unexpected charges
- `Hygiene`: Mud, dust, stains, or unclean vehicle upon delivery
- `Hospitality`: Customer lounge conditions, refreshments, general care
- `Service Quality`: Workmanship defects, unresolved issues, or recurring faults
- `Turnaround Time`: Delays beyond promised delivery schedules
- `Communication`: Lack of proactive updates, failure to call back, or misinformation
- `Parts Availability`: Spare parts delayed or out of stock
- `Staff Behaviour`: Rude, unhelpful, or dismissive personnel
- `Documentation`: Inaccurate invoice, wrong vehicle details, or paperwork errors
- `Other`: Complaints not covered by the standard taxonomy

### Sentiment Labels
`POSITIVE`, `NEUTRAL`, `NEGATIVE`, `FRUSTRATED`, `ESCALATING`

---

## Setup & Reproduction

### Prerequisites
- Python 3.10 or newer

### Installation
```bash
pip install -r requirements.txt
```

### Running Validation
To verify all JSON files, labels, audio formats, and durations:
```bash
python check_calls.py
```

### Regenerating Audio
To generate or regenerate the audio calls:
```bash
python make_audio.py
```
*(Calls that already have a matching WAV are safely skipped unless their WAV file is removed.)*
