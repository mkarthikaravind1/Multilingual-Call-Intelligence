"""The call log as a file: one row per call with its ratings, for analysis
in a spreadsheet. Excel adds a sheet per executive's totals and one that
says how each rating is made; CSV has the call rows only.
"""

import csv
import io
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook

from app.domain.communication_rating import Grade
from app.services.performance import (
    HANDLING_GOOD_FROM,
    HANDLING_MODERATE_FROM,
    CallLog,
    CallLogRow,
)
from app.services.report_export import _MEDIA_TYPES, _safe, _sheet

CALL_LOG_FORMATS = ("csv", "xlsx")
_DIRECTIONS = {"inbound": "Incoming", "outbound": "Outgoing"}

CALL_LOG_COLUMNS = (
    "Call ID",
    "Date",
    "Time",
    "Executive",
    "Location",
    "Direction",
    "Duration (min)",
    "Languages",
    "Complaints",
    "Complaints still open",
    "Customer tone at start",
    "Customer tone at end",
    "Call tone",
    "Escalation",
    "Call rating",
    "Handling score 0-100 (estimate)",
    "Handling rating",
    "Communication rating (AI)",
    "Politeness (AI)",
    "Clarity (AI)",
    "Empathy (AI)",
    "AI reason",
    "Satisfaction 1-5 (estimate)",
    "Churn risk (estimate)",
)

_GRADES = (Grade.GOOD, Grade.MODERATE, Grade.BAD)
_EXECUTIVE_COLUMNS = (
    "Executive",
    "Calls",
    *(f"Call rating {g.label}" for g in _GRADES),
    "Average handling score",
    *(f"Communication (AI) {g.label}" for g in _GRADES),
    "Calls not rated by AI yet",
    "Average satisfaction 1-5",
)

HOW_RATED = (
    ("Call rating", "The worse of the handling rating and the communication rating (AI), "
     "whichever the call has. Blank when it has neither."),
    ("Handling score 0-100", "Fixed rules, no AI: points for asking about each complaint (60), "
     "using a suggested question (20) and the complaint being resolved (20), averaged over "
     "the call's complaints; +5 if the customer's tone got milder, -10 if harsher, -10 for an "
     "open high or critical escalation, -5 for more than 2 minutes on hold. Blank for a call "
     "that raised no complaint."),
    ("Handling rating", f"Good from {HANDLING_GOOD_FROM:g}, Moderate from "
     f"{HANDLING_MODERATE_FROM:g}, Bad below {HANDLING_MODERATE_FROM:g}."),
    ("Communication rating (AI)", "An AI model reads the transcript and grades the executive's "
     "politeness, clarity and empathy, and their communication overall, as Good, Moderate or "
     "Bad, with a one-line reason. It is the model's opinion, not a measurement. Blank: not "
     "rated yet (older calls are rated a few at a time in the background) or the call had no "
     "executive lines."),
    ("Satisfaction 1-5", "Estimated from the customer's tone (Positive 4.5, Neutral 3.5, "
     "Negative 2.5, Frustrated 2, Escalating 1.5), -0.5 when a complaint is still open or +0.5 "
     "when all are resolved, and -0.5 for a high or critical escalation."),
    ("Churn risk", "Points for a negative tone (1-3), a high or critical escalation (2), a "
     "repeat complaint (2) and an open complaint (1): High from 4, Medium from 2."),
)


def export_call_log(
    log: CallLog, file_format: str, tz_offset_minutes: int = 0
) -> tuple[bytes, str, str]:
    """(content, media type, filename)."""
    if file_format not in CALL_LOG_FORMATS:
        raise ValueError(f"Unsupported export format: {file_format!r}.")
    zone = timezone(timedelta(minutes=tz_offset_minutes))
    rows = [_row(item, zone) for item in log.rows]
    day = datetime.fromtimestamp(log.filters.started_from, zone).strftime("%Y-%m-%d")
    if file_format == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(CALL_LOG_COLUMNS)
        for row in rows:
            writer.writerow([_safe(cell) for cell in row])
        # With a byte-order mark, so Excel reads it as UTF-8.
        content = buffer.getvalue().encode("utf-8-sig")
    else:
        workbook = Workbook()
        workbook.remove(workbook.active)
        _sheet(workbook, "Call log", list(CALL_LOG_COLUMNS), rows)
        _sheet(workbook, "By executive", list(_EXECUTIVE_COLUMNS), _executive_rows(log))
        _sheet(workbook, "How rated", ["Column", "How it is worked out"], [list(r) for r in HOW_RATED])
        out = io.BytesIO()
        workbook.save(out)
        content = out.getvalue()
    return content, _MEDIA_TYPES[file_format], f"call-log-{day}.{file_format}"


def _label(value) -> str:
    if value is None:
        return ""
    text = getattr(value, "value", value)
    return str(text).capitalize()


def _row(item: CallLogRow, zone: timezone) -> list:
    call = item.call
    started = datetime.fromtimestamp(call.start_time, zone)
    rating = call.communication
    minutes = (
        "" if call.end_time is None else round(max(0.0, call.end_time - call.start_time) / 60, 1)
    )
    open_complaints = [c.category for c in call.complaints if c.status != "resolved"]
    direction = None if call.direction is None else _DIRECTIONS.get(call.direction.value)
    return [
        call.call_id,
        started.strftime("%Y-%m-%d"),
        started.strftime("%H:%M"),
        call.executive_name or "Not recorded",
        call.location_name or "",
        direction or "",
        minutes,
        ", ".join(call.languages),
        ", ".join(c.category for c in call.complaints),
        ", ".join(open_complaints),
        _label(call.tone_start),
        _label(call.tone_end),
        _label(call.sentiment),
        "" if call.escalation_level is None else _label(call.escalation_level),
        "" if item.rating is None else item.rating.label,
        "" if item.audit_score is None else item.audit_score,
        "" if item.handling is None else item.handling.label,
        "" if rating is None else rating.overall.label,
        "" if rating is None else rating.politeness.label,
        "" if rating is None else rating.clarity.label,
        "" if rating is None else rating.empathy.label,
        "" if rating is None else rating.reason,
        "" if item.figures.csat is None else item.figures.csat,
        _label(item.figures.churn_risk),
    ]


def _average(values: list[float]) -> float | str:
    return round(sum(values) / len(values), 1) if values else ""


def _executive_rows(log: CallLog) -> list[list]:
    by_executive: dict[str, list[CallLogRow]] = defaultdict(list)
    for item in log.rows:
        by_executive[item.call.executive_name or "Not recorded"].append(item)
    groups = sorted(by_executive.items(), key=lambda entry: (-len(entry[1]), entry[0].casefold()))
    if log.rows:
        groups.append(("All executives", list(log.rows)))
    rows = []
    for name, items in groups:
        ratings = Counter(item.rating for item in items)
        communication = Counter(
            item.call.communication.overall for item in items if item.call.communication
        )
        rows.append(
            [
                name,
                len(items),
                *(ratings[g] for g in _GRADES),
                _average([i.audit_score for i in items if i.audit_score is not None]),
                *(communication[g] for g in _GRADES),
                sum(1 for item in items if item.call.communication is None),
                _average([i.figures.csat for i in items if i.figures.csat is not None]),
            ]
        )
    return rows
