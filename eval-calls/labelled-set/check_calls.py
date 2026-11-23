"""Check the labelled call set. Exits with status 1 and a clear message on any problem.

Usage:  python check_calls.py
"""
import json
import sys
import wave
from collections import Counter
from pathlib import Path

CALLS = Path(__file__).resolve().parent / "calls"
CATEGORIES = ["Cost", "Hygiene", "Hospitality", "Service Quality", "Turnaround Time",
              "Communication", "Parts Availability", "Staff Behaviour", "Documentation", "Other"]
SENTIMENTS = ["POSITIVE", "NEUTRAL", "NEGATIVE", "FRUSTRATED", "ESCALATING"]
MIN_MULTI, MIN_PER_CATEGORY, MIN_PER_SENTIMENT = 12, 2, 4

errors = []


def err(msg):
    errors.append(msg)


def main():
    if not CALLS.is_dir():
        sys.exit(f"FAIL: folder not found: {CALLS}")
    jsons = {p.stem: p for p in CALLS.glob("*.json")}
    wavs = {p.stem: p for p in CALLS.glob("*.wav")}
    others = [p.name for p in CALLS.iterdir() if p.suffix not in (".json", ".wav")]
    for name in others:
        err(f"unexpected file in calls/: {name}")
    for s in sorted(jsons.keys() - wavs.keys()):
        err(f"{s}.json has no matching .wav")
    for s in sorted(wavs.keys() - jsons.keys()):
        err(f"{s}.wav has no matching .json")

    cat_count, sent_count, multi = Counter(), Counter(), 0
    for stem, path in sorted(jsons.items()):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            err(f"{path.name}: invalid JSON/UTF-8 ({e})")
            continue
        if not isinstance(data, dict) or set(data) != {"transcript", "categories", "sentiment"}:
            err(f"{path.name}: must be an object with exactly transcript, categories, sentiment")
            continue
        t, cats, sent = data["transcript"], data["categories"], data["sentiment"]
        if not isinstance(t, str) or not t.strip():
            err(f"{path.name}: transcript must be a non-empty string")
        else:
            lines = t.split("\n")
            if not 8 <= len(lines) <= 20:
                err(f"{path.name}: transcript has {len(lines)} lines (need 8 to 20)")
            for n, line in enumerate(lines, 1):
                if not (line.startswith("ICR: ") or line.startswith("CUSTOMER: ")):
                    err(f"{path.name}: line {n} must start with 'ICR: ' or 'CUSTOMER: ': {line[:40]!r}")
                elif not line.split(": ", 1)[1].strip():
                    err(f"{path.name}: line {n} has no text after the prefix")
        if not isinstance(cats, list):
            err(f"{path.name}: categories must be a list")
        else:
            for c in cats:
                if c not in CATEGORIES:
                    err(f"{path.name}: unknown category {c!r}")
            if len(set(cats)) != len(cats):
                err(f"{path.name}: duplicate category")
            cat_count.update(set(cats))
            multi += len(set(cats)) >= 2
        if sent not in SENTIMENTS:
            err(f"{path.name}: unknown sentiment {sent!r}")
        else:
            sent_count[sent] += 1

    for stem, path in sorted(wavs.items()):
        try:
            with wave.open(str(path), "rb") as w:
                ch, sw, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        except (wave.Error, EOFError) as e:
            err(f"{path.name}: cannot read WAV ({e})")
            continue
        if ch != 1:
            err(f"{path.name}: {ch} channels, need mono")
        if rate != 16000:
            err(f"{path.name}: {rate} Hz, need 16000")
        if sw != 2:
            err(f"{path.name}: {sw * 8}-bit, need 16-bit")
        if frames == 0:
            err(f"{path.name}: WAV is empty")

    if multi < MIN_MULTI:
        err(f"coverage: only {multi} calls have 2+ categories (need {MIN_MULTI})")
    for c in CATEGORIES:
        if cat_count[c] < MIN_PER_CATEGORY:
            err(f"coverage: category {c!r} in {cat_count[c]} calls (need {MIN_PER_CATEGORY})")
    for s in SENTIMENTS:
        if sent_count[s] < MIN_PER_SENTIMENT:
            err(f"coverage: sentiment {s} in {sent_count[s]} calls (need {MIN_PER_SENTIMENT})")

    if errors:
        print(f"FAIL: {len(errors)} problem(s):")
        for e in errors:
            print("  -", e)
        return 1
    print(f"OK: {len(jsons)} calls, {len(wavs)} WAVs, {multi} calls with 2+ categories.")
    print("Categories:", dict(cat_count))
    print("Sentiments:", dict(sent_count))
    return 0


if __name__ == "__main__":
    sys.exit(main())
