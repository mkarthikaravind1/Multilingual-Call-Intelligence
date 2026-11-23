# Labelled test calls (English and Tamil)

30 made-up phone calls between a service-centre executive (ICR) and a customer, with the correct labels, for measuring how often the call-intelligence system gets category and sentiment right.

> **The audio is synthetic.** Every WAV is text-to-speech (Microsoft Edge voices via `edge-tts`), not a recording of a real call. All names, phone numbers and vehicle numbers are made up. Expect cleaner speech and fewer interruptions than real calls.

## Files

- `calls/<language>_<topic>_<nn>.json` — `transcript`, `categories`, `sentiment`
- `calls/<same name>.wav` — mono, 16000 Hz, 16-bit PCM
- `make_audio.py` — makes the WAVs from the JSONs
- `check_calls.py` — validates files, formats, labels and coverage

Categories: Cost, Hygiene, Hospitality, Service Quality, Turnaround Time, Communication, Parts Availability, Staff Behaviour, Documentation, Other.
Sentiments: POSITIVE, NEUTRAL, NEGATIVE, FRUSTRATED, ESCALATING.

## All calls

| # | File | Categories | Sentiment | Why | Tricky |
|---|------|------------|-----------|-----|--------|
| 1 | `english_dirty_seats_01.json` | Hygiene, Cost | NEGATIVE | Grease on seats and a bill 1,500 above the estimate; clearly unhappy. | No |
| 2 | `english_late_delivery_02.json` | Turnaround Time, Communication | FRUSTRATED | Car a day late and nobody called to warn him; repeated irritation. | No |
| 3 | `english_happy_pickup_03.json` | — (none) | POSITIVE | Thank-you call with no complaint at all (empty category list). | **Yes** |
| 4 | `english_polite_unhappy_04.json` | Service Quality | NEGATIVE | Very polite and thankful in tone, but the rattle was not fixed, so mood is negative. | **Yes** |
| 5 | `english_unannounced_charges_05.json` | Communication | NEGATIVE | Mentions a price but says it is fair; the real complaint is that nobody asked or told him. | **Yes** |
| 6 | `english_calm_to_angry_06.json` | Turnaround Time, Staff Behaviour, Service Quality | ESCALATING | Starts calm, gets angrier each turn, demands the general manager and threatens bad reviews. | **Yes** |
| 7 | `english_part_missing_07.json` | Parts Availability, Turnaround Time | FRUSTRATED | Part not in stock, car stuck twelve days, tired of changing promised dates. | No |
| 8 | `english_rude_advisor_08.json` | Staff Behaviour, Hospitality | NEGATIVE | Ignored at reception, advisor was dismissive, nothing offered to an elderly parent. | No |
| 9 | `english_wrong_invoice_09.json` | Documentation, Cost | NEGATIVE | Invoice has wrong chassis number and a labour charge billed twice. | No |
| 10 | `english_waiting_lounge_10.json` | Hygiene | NEUTRAL | Calm, matter-of-fact feedback about a dirty lounge and washroom; says it is not a big issue. | No |
| 11 | `english_complaint_in_passing_11.json` | Documentation | POSITIVE | Happy throughout; the unstamped warranty card is mentioned once, near the end, as "not urgent". | **Yes** |
| 12 | `english_repeat_problem_12.json` | Service Quality, Turnaround Time, Communication | ESCALATING | Warning light returned, no callbacks, and he demands the regional manager and threatens the consumer forum. | No |
| 13 | `english_consumer_threat_13.json` | Cost, Service Quality, Staff Behaviour, Communication | ESCALATING | Four complaints; mockery by technician pushes him to threaten consumer court and head office. | No |
| 14 | `english_status_enquiry_14.json` | — (none) | NEUTRAL | Plain status enquiry; no complaint and no strong emotion. | No |
| 15 | `english_insurance_papers_15.json` | Documentation, Communication | FRUSTRATED | Fourth call chasing claim papers; each person gives a different answer. | No |
| 16 | `english_sarcastic_16.json` | Turnaround Time | NEGATIVE | Sarcastic praise ("world class", "impressive") hides a complaint about a three-day oil change. | **Yes** |
| 17 | `english_bike_welcome_17.json` | Hospitality | NEUTRAL | Mild, low-key feedback: no water or seating at reception; bike itself fine. | No |
| 18 | `english_smell_ac_18.json` | Hygiene, Service Quality | FRUSTRATED | Damp smell from vents and AC still not cooling after a paid service; tired of returning. | No |
| 19 | `english_thanks_all_19.json` | — (none) | POSITIVE | Praise for welcome, advisor, cleanliness and billing; no complaint. | No |
| 20 | `english_lost_item_20.json` | Other | NEGATIVE | Personal items missing from the car after service; fits no listed category, so Other. | No |
| 21 | `tamil_brake_noise_21.json` | Service Quality | FRUSTRATED | Same brake noise after the third repair attempt; tired of taking leave. | No |
| 22 | `tamil_bill_surprise_22.json` | Cost, Communication | NEGATIVE | Bill 3,500 above estimate for clutch work nobody told him about. | No |
| 23 | `tamil_happy_23.json` | — (none) | POSITIVE | Thanks for on-time delivery, accurate bill, polite advisor and clean scooter. | No |
| 24 | `tamil_late_part_24.json` | Parts Availability, Turnaround Time, Communication, Staff Behaviour | ESCALATING | Four complaints; supervisor's rude remark pushes him to demand the GM and threaten the consumer forum. | No |
| 25 | `tamil_dirty_bike_25.json` | Hygiene, Staff Behaviour | NEGATIVE | Grease on seat and mechanic dismissed it carelessly; unhappy but not escalating. | No |
| 26 | `tamil_polite_unhappy_26.json` | Service Quality | NEGATIVE | Apologetic and thankful tone, downplays it, but the oil leak is not fixed. | **Yes** |
| 27 | `tamil_docs_missing_27.json` | Documentation | NEUTRAL | Calm request for the missing job card copy and warranty stamp; "not urgent". | No |
| 28 | `tamil_welcome_28.json` | Hospitality | NEUTRAL | Calm "small feedback": nobody welcomed them, no seat or water; work was fine. | No |
| 29 | `tamil_extra_km_29.json` | Other | NEGATIVE | Odometer up 38 km and fuel lower, suggesting staff joyride; not covered by any listed category. | No |
| 30 | `tamil_status_enquiry_30.json` | — (none) | NEUTRAL | Plain status and estimate enquiry; no complaint. | No |

## Coverage

| Category | Calls |
|---|---|
| Cost | 4 |
| Hygiene | 4 |
| Hospitality | 3 |
| Service Quality | 7 |
| Turnaround Time | 6 |
| Communication | 7 |
| Parts Availability | 2 |
| Staff Behaviour | 5 |
| Documentation | 4 |
| Other | 2 |

| Sentiment | Calls |
|---|---|
| POSITIVE | 4 |
| NEUTRAL | 6 |
| NEGATIVE | 11 |
| FRUSTRATED | 5 |
| ESCALATING | 4 |

Calls with 2+ categories: 13; with 3+: 4; no complaint: 5; English: 20, Tamil: 10

## Tricky calls

- `english_happy_pickup_03` — Thank-you call with no complaint at all (empty category list).
- `english_polite_unhappy_04` — Very polite and thankful in tone, but the rattle was not fixed, so mood is negative.
- `english_unannounced_charges_05` — Mentions a price but says it is fair; the real complaint is that nobody asked or told him.
- `english_calm_to_angry_06` — Starts calm, gets angrier each turn, demands the general manager and threatens bad reviews.
- `english_complaint_in_passing_11` — Happy throughout; the unstamped warranty card is mentioned once, near the end, as "not urgent".
- `english_sarcastic_16` — Sarcastic praise ("world class", "impressive") hides a complaint about a three-day oil change.
- `tamil_polite_unhappy_26` — Apologetic and thankful tone, downplays it, but the oil leak is not fixed.

## Install and rerun

Needs Python 3.10 or newer and an internet connection (the voices come from an online service).

```bash
cd eval-calls/labelled-set
pip install -r requirements.txt
python make_audio.py
python check_calls.py
```

`make_audio.py` skips any call that already has a WAV; delete a WAV to remake it. It never changes the JSON files. `check_calls.py` prints `OK` or a list of problems.

Voices: English `en-IN-PrabhatNeural` / `en-IN-NeerjaNeural`; Tamil `ta-IN-ValluvarNeural` / `ta-IN-PallaviNeural`. The ICR's gender alternates from call to call, the speaking rate varies by -10% to +10% per call, and lines are separated by 0.3 to 0.9 s of silence.
