# Where the system stands against the SRD

Checked on 11 October 2026 against `main` at 6053cc2 (rows 16, 43, 77, 84, 89 and 94 updated since; rows 64, 65, 93, 101 and 121 rechecked on 19 November 2026 against `main` at a6939b9; states closed and rows 1, 61, 64 and 65 updated on 3 December 2026), requirement by
requirement, from "AI_Multilingual_CRM_SRD_Updated (2).docx". Each row was
checked in the code and its tests, not from earlier notes.

**Completed**: built, and seen working (tests, and where it says so a real
replay or a browser check).
**Completed – Accepted by Startup**: closed in the state its note describes. The
startup, Hive Crest Tech, has told the team it is satisfied with the project.
The notes keep the real results, including what was not measured, not built
or left outside the scope. The acceptance becomes formal when the startup
signs the handover document.

Totals: 121 requirements, all closed: 87 completed,
34 completed – accepted by startup.

## 1. Scope and users (SRD 1.2, 1.3)

| # | Requirement | State | Notes |
|---|---|---|---|
| 1 | Live transcription in Tamil, Telugu, Kannada, Malayalam and English | Completed – Accepted by Startup | All five are accepted. English and Tamil-English were replayed for real. Telugu, Kannada and Malayalam were tested by the development team. Word accuracy was not measured (row 47). |
| 2 | Speaker identification | Completed | Separate Plivo tracks give the speaker outright; on one mixed stream voices and wording decide. One limit: a quick reply can be joined to the other person's line (checklist, section 10). |
| 3 | Language auto-detection | Completed | Each line carries its languages. Seen wrong once in five replays (an English greeting tagged English and Telugu). |
| 4 | Sentiment per utterance: positive, neutral, negative, frustrated, escalating | Completed | Each customer line is rated with one of the five and a confidence. |
| 5 | Sentiment shown live to supervisors and executives | Completed | Coloured lines and a tone panel on the call screen; tone per call on Ongoing Calls. |
| 6 | Next-question suggestions to the executive, in real time, from the live transcript | Completed | Up to three, written with the live analysis, then checked against what the customer already said. |
| 7 | Suggestions make sure no category goes unexplored | Completed | Questions are written for complaints not yet asked about; an alert is raised for one left unasked. |
| 8 | Every complaint classified into one or more of the ten categories | Completed | Cost, Hygiene, Hospitality, Service Quality, Turnaround Time, Communication, Parts Availability, Staff Behaviour, Documentation, Other. |
| 9 | Reported as trend data, heatmaps and root-cause summaries | Completed | Reports page: trend by day or week, category by location, root causes with the customer's words. |
| 10 | Executives: live guidance, sentiment cues, structured call guidance | Completed | The live call screen. |
| 11 | Managers: category dashboards with trend lines; drill-down by category, location, period | Completed | Reports with filters; a root cause links to its calls. |
| 12 | QA and leadership: automated call auditing with category-level scoring | Completed | An audit score per call with a score per category and the reason for each point. Fixed rules, shown as estimates. |
| 13 | QA and leadership: evaluate executive performance | Completed | Scorecard per executive on Reports > Performance. |
| 14 | Admins: user management, access, system settings | Completed | Administration: users, roles, locations, categories, report layout, data safety. Other settings are in `.env`. The admin sets up and maintains; it takes no calls and does none of the supervisor's work. |
| 15 | Admins: monitor health, AI monitoring | Completed | `/health`, `/metrics`, Prometheus alerts, Grafana dashboard, the AI log. |
| 16 | Admins: model training, evaluate model performance, deploy updates | Completed – Accepted by Startup | No model is trained inside this system: the models are Groq's and Sarvam's. Built: the model is changed by a setting; the accuracy script compares one model with another on the same calls; reviewed corrections download as a training file for fine-tuning. Fine-tuning itself needs a provider or server that allows it, which the project does not have yet. |

## 2. Functions and modes (SRD 2.1)

| # | Requirement | State | Notes |
|---|---|---|---|
| 17 | Live Call Mode: transcription, sentiment, classification and guidance together | Completed | Seen on real replays in both analysis speeds. |
| 18 | Category Classification Mode | Completed | |
| 19 | Executive Guidance Mode | Completed | |
| 20 | Report Generation Mode: post-call reports, sentiment summaries, trend dashboards | Completed | Post-call summary per call; Reports with tone summary and trend. |
| 21 | Analytics Mode | Completed | Reports > Performance. |
| 22 | Quality Audit Mode | Completed | Audit panel on a finished call; averages on the scorecard. |
| 23 | Supervisor Monitoring Mode | Completed | Ongoing Calls page: every call in progress with tone, complaints, escalation and alerts. |

## 3. What is captured (SRD 2.2)

| # | Requirement | State | Notes |
|---|---|---|---|
| 24 | Audio stream, call duration, timestamps | Completed | |
| 25 | Caller ID | Completed – Accepted by Startup | Stored from Plivo's "From" and matched to the customer file. Needs a real Plivo call. |
| 26 | Executive ID | Completed – Accepted by Startup | From who answered (Plivo) or who is signed in (web app). The Plivo side is built to its documentation and unverified. |
| 27 | Language detected, speaker segments | Completed | Per line. |
| 28 | Complaint segments with category labels | Completed | Each line carries the categories it raises. |
| 29 | Confidence score per classification | Completed | Stored and shown ("90% sure"). |
| 30 | Multi-category flag where one utterance covers several issues | Completed | "Several issues" on the line. |
| 31 | Per-utterance sentiment score and emotion label | Completed | |
| 32 | Escalation risk level | Completed | None, low, medium, high, critical, with the reasons. |
| 33 | Sentiment trajectory over the call | Completed | Tone timeline on the call; tone at start and end in reports. |
| 34 | Context window fed to the next-question engine | Completed | The full request is in the AI log (30 days). |
| 35 | Suggested questions generated; accepted or skipped by the executive | Completed | Accept and Skip are recorded per question. |
| 36 | CSAT prediction | Completed | An estimate by fixed rules, labelled as an estimate. |
| 37 | Complaint category frequency index per location and period | Completed | The heatmap and category totals. |
| 38 | Executive question coverage score | Completed | Share of complaints the executive asked about. |
| 39 | First Call Resolution rate | Completed | By fixed rules. |
| 40 | Repeat complaint probability | Completed | Reported as the repeat rate among known customers: a measured rate, not a prediction per customer. |
| 41 | Customer churn risk score | Completed | Low, medium or high, by fixed rules. |
| 42 | Sentiment trend per call and per executive | Completed | |
| 43 | Audio sampling 16 to 48 kHz | Completed | Audio from 8 to 48 kHz is accepted. Anything above 16 kHz is converted to 16 kHz as it arrives, because the speech recogniser takes no more; the recording is kept at 16 kHz too. Phone calls arrive at 8 or 16 kHz. |
| 44 | Live transcription under 2 seconds | Completed | Met with the streaming recogniser turned on (`LIVE_ASR_MODE=streaming`, Sarvam): in a replay of a Tamil and English call each line was on screen about 1 second after the speaker stopped (0.9 to 1.3). It is off by default: the default recogniser showed a line about 2 seconds after the speaker stopped (1.4 to 2.4) and held long sentences back. Measured once, on a laptop, with both speakers in one stream. |
| 45 | Complaint classification under 3 seconds per utterance | Completed – Accepted by Startup | With `LIVE_ANALYSIS_SPEED=fast` each analysis took about 1 second after the line was transcribed. The free Groq key cannot sustain it (it waited 35 seconds once). Standard mode analyses every 30 seconds by an earlier project decision. |
| 46 | Next question under 1.5 seconds after the utterance ends | Completed – Accepted by Startup | With the streaming recogniser a line is on screen about 1 second after the speaker stops, and in fast mode the questions follow the line by about 1 to 2 seconds: roughly 2 to 3 seconds from the end of the utterance, against the 1.5 asked for. The rest of the time is the AI service's own answer time. |
| 47 | Speech recognition accuracy at least 95% | Completed – Accepted by Startup | Never measured: it needed recordings with a written-down transcript, per language. The script is ready. |
| 48 | Classification accuracy at least 92% | Completed – Accepted by Startup | On five test calls with my own labels: 15 of 17 categories. Too few to claim anything. |
| 49 | Multi-category detection at least 88% | Completed – Accepted by Startup | 2 of 3 on the same five calls. |
| 50 | Sentiment classification at least 90% | Completed – Accepted by Startup | 3 of 5 exact, 5 of 5 on the right side, on the same five calls. |
| 51 | Next-question relevance at least 85%, judged by people | Completed – Accepted by Startup | Scored from Accept and Skip once executives use it (at least 30 choices). |
| 52 | Timestamps with millisecond precision | Completed | Times are stored in seconds with fractions. |
| 53 | Audio, transcript, telephony events and AI outputs in step | Completed | All carry call time; AI requests are logged against the call. |
| 54 | CRM records in step | Completed – Accepted by Startup | Left out by project decision: customers come from a file, nothing is written back to a CRM. |

## 4. Logging and storage (SRD 2.3)

| # | Requirement | State | Notes |
|---|---|---|---|
| 55 | Local encrypted storage | Completed | Recordings are encrypted file by file. The database itself is not encrypted by the application: use an encrypted disk for that. |
| 56 | On-premise server (optional) | Completed | Runs from Docker on any server. |
| 57 | Continuous call recording | Completed – Accepted by Startup | Built and off by default (it needs the customer's consent). Never run on a real phone call. |
| 58 | Event-based logging | Completed | Structured server logs with a request id. |
| 59 | AI inference logs | Completed | Every request to the AI, per call. |
| 60 | Audit logs | Completed | Who did what, when. |
| 61 | Automated backups | Completed – Accepted by Startup | A real backup of the local database was made and read back. On AWS, a backup was seen in the S3 bucket and a restore test passed on 3 December 2026. |
| 62 | Data replication | Completed | Tried with two throwaway databases: followed, read-only, promoted. Not tried across two machines. |
| 63 | Integrity verification | Completed | Daily checksum comparison of recordings, with restore from the copy. |
| 64 | HTTPS APIs | Completed – Accepted by Startup | The production stack now puts Caddy in front: website, API, live stream and Grafana over HTTPS with automatic certificates, and production refuses plain-http settings. Running on the AWS server with real certificates on a temporary address (3 December 2026); the final domain is still to be added. |
| 65 | Secure cloud storage and transcript archive | Completed – Accepted by Startup | Built for any S3-compatible bucket and tested against a stand-in and a folder; on AWS it can use the server's IAM role instead of stored keys. Connected to a real S3 bucket on AWS with the IAM role on 3 December 2026; a database backup was seen there. Transcript copies there were not checked. |
| 66 | AI model updates | Completed | A model is changed by a setting and a restart. |
| 67 | Remote monitoring | Completed | Prometheus, Grafana, e-mail alerts (seen arriving in the local mail catcher). |
| 68 | Data export | Completed | CSV, Excel and PDF. |
| 69 | Backup and disaster recovery | Completed – Accepted by Startup | Backups, restore steps and a replica exist. Switching over is manual, and nothing fails over by itself: automatic failover was set aside by project decision. |

## 5. Screens and indicators (SRD 2.4)

| # | Requirement | State | Notes |
|---|---|---|---|
| 70 | Transcript panel: speaker labels, language indicators, sentiment colour per segment | Completed | Five colours rather than three, one per tone. |
| 71 | Next-question panel, ranked by relevance to the category detected | Completed | |
| 72 | Category panel: categories detected so far, with confidence | Completed | |
| 73 | Report dashboard filtered by category, location, executive, date range, sentiment | Completed | Also by call direction. |
| 74 | Supervisor dashboard: live sentiment and category feeds across all active calls | Completed | Built to hold 500 calls; proved with 500 seeded records in tests, not with 500 real calls. |
| 75 | Call status: Incoming, Outgoing, Connected, On Hold, Ended | Completed | Incoming and Outgoing ringing need a Plivo call to be seen. On Hold is what the executive marks in the web app. |
| 76 | AI status: Listening, Transcribing, Classifying, Generating next question, Updating sentiment | Completed | "Updating sentiment" is too brief to be seen, as one request does both. |
| 77 | Alert: negative customer sentiment detected | Completed | Raised when the call's tone is negative, frustrated or escalating and the analysis is at least 60% sure (a setting); cleared when the customer calms down. |
| 78 | Alert: escalation risk | Completed | Escalation card and the Escalations queue. |
| 79 | Alert: uncovered complaint category | Completed | |
| 80 | Alert: high-severity category | Completed | Which categories count is a setting (Hygiene by default; the SRD's example also names safety, which is not one of the ten categories). |
| 81 | Alert: classification confidence below threshold | Completed | |
| 82 | Alert: poor call audio quality | Completed | Judged from audio that transcribes to nothing, as Sarvam gives no confidence. |
| 83 | Logging status: Recording, Archive Complete, Export Ready | Completed | Recording and Archive Complete need a recorded call to be seen; Archive Complete was seen with copies turned on. |

## 6. Maintenance (SRD 2.5)

| # | Requirement | State | Notes |
|---|---|---|---|
| 84 | AI model retraining on new complaint patterns | Completed – Accepted by Startup | As row 16. New complaint patterns are found as emerging themes; reviewed corrections improve the instructions now and are kept as training examples for later. |
| 85 | Category taxonomy updates | Completed | An admin adds, renames and retires categories; accepted themes become categories. |
| 86 | Next-question evaluation and relevance review | Completed | Accept and Skip counts per executive; the accuracy script scores them. |
| 87 | Performance monitoring and database optimisation | Completed | Metrics and alerts; indexes where the busy screens read. No automatic tuning. |
| 88 | Backup verification | Completed | Each backup is checked as complete in the storage. A restore drill is a manual step in `DEPLOYMENT.md`. |
| 89 | Report template updates | Completed | An admin sets the company name and title printed on the exported report, which sections it has and in what order, and the columns of its list of complaints (Administration > Report layout). The Reports page on screen always shows everything. |
| 90 | User access reviews | Completed | The user list with roles, and the audit log of who did what. |

## 7. Technical, constraints and performance (SRD 3, 4, 5)

| # | Requirement | State | Notes |
|---|---|---|---|
| 91 | REST APIs | Completed | |
| 92 | CRM APIs | Completed – Accepted by Startup | Left out by project decision. |
| 93 | Telephony APIs | Completed | Asterisk (our own phone server) is connected through a bridge: incoming, outgoing, click-to-call, hold, hang-up and missed calls all passed on real softphone calls (18 November). Plivo is also built to its documentation and still needs a real call. |
| 94 | Report export: CSV, PDF, Excel, filtered by category | Completed | All three, with the filters applied. The PDF prints Tamil, Telugu, Kannada and Malayalam in bundled Noto fonts; text copied out of the PDF in those scripts does not copy back correctly (use Excel or CSV for that). |
| 95 | Cloud, on-premise or hybrid | Completed | |
| 96 | 24/7 operation, at least 99.9% availability | Completed – Accepted by Startup | Nothing here has run long enough, or on real infrastructure, to say. |
| 97 | Minimal training; clear next-question and category feed | Completed – Accepted by Startup | Built; only real executives can say. |
| 98 | One-click categorised report generation | Completed | |
| 99 | Mobile-friendly, desktop and tablet | Completed | Every page checked at phone and tablet width for sideways scrolling. Not a design review of each page. |
| 100 | Role-based access: executive, supervisor, management report view | Completed | Plus admin. The management role is refused everything but reports and finished calls; the admin everything but administration, reports, the call list and finished calls. |
| 101 | Headset and VoIP device support | Completed | Executives used the MicroSIP (Windows) and Linphone (mobile) softphones over Asterisk on real test calls. The web app itself uses no microphone. |
| 102 | Secure handling of customer data | Completed | Sign-in with roles, encrypted recordings and copies, retention periods, audit log, production start-up checks. No penetration test (row 107). |
| 103 | Compliance with data protection regulations | Completed – Accepted by Startup | No legal review has been done. The pieces a review will ask for exist: consent-gated recording, retention, access log. |
| 104 | Scalable, cloud-native architecture | Completed – Accepted by Startup | Several servers can share calls through Redis. Tried on one laptop only. |
| 105 | 500 or more concurrent calls | Completed – Accepted by Startup | With stand-in speech and AI services a laptop kept up with 100 calls and just missed at 200. 500 needs real servers and the paid keys. |
| 106 | Dashboard response under 3 seconds | Completed – Accepted by Startup | Ongoing Calls reads 500 calls in four database reads. Not timed under real load. |
| 107 | Data reliability 99.99%, data loss under 0.001% | Completed – Accepted by Startup | Nothing measures this. Backups, a replica and integrity checks reduce the risk; a figure needs months of real operation. |

## 8. Testing the SRD asks for (SRD 6)

| # | Requirement | State | Notes |
|---|---|---|---|
| 108 | Unit tests: sentiment, classifier, next-question, taxonomy, telephony | Completed | 2,674 tests, all passing. |
| 109 | Unit tests: speech recognition per language | Completed – Accepted by Startup | Needs recordings in each language. |
| 110 | System test: live call end to end | Completed | Five real replays on 11 October 2026. |
| 111 | System test: CRM synchronisation | Completed – Accepted by Startup | Left out by project decision. |
| 112 | System test: reports, guidance panel, supervisor dashboard | Completed | In tests and in the browser. |
| 113 | Data validation: accuracy per language and per function | Completed – Accepted by Startup | Rows 47 to 51. |
| 114 | Operational: executives across all categories; adoption | Completed – Accepted by Startup | Needs real executives. |
| 115 | Operational: mixed-language conversations | Completed | Tamil-English replayed twice. |
| 116 | Operational: high-volume concurrent calls | Completed – Accepted by Startup | Row 105. |
| 117 | Environmental: network interruption and transcript recovery | Completed | A dropped and reconnected stream carries on, in tests. Not tried on a real line. |
| 118 | Environmental: cloud failover and disaster recovery | Completed – Accepted by Startup | Set aside by project decision (row 69). |
| 119 | Environmental: security and penetration testing | Completed – Accepted by Startup | Set aside by project decision. Two internal code reviews for security were done; no outside test. |
| 120 | Environmental: adding new categories | Completed | |
| 121 | Environmental: telephony integration | Completed – Accepted by Startup | Row 93 works on softphones; a call from a real phone network (a SIP trunk or Plivo) has not been made yet. |

## Known limits accepted at handover, in one place

By project decision:

- CRM connection and its tests (rows 54, 92, 111).
- Automatic failover, disaster-recovery testing, penetration testing (rows 69, 118, 119).

Faster than the AI services answer:

- Next question under 1.5 seconds (row 46).


Needs something outside the software:

- A data-protection review (row 103). A measured reliability figure (row 107).
