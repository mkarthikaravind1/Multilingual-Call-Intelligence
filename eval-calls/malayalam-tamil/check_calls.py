#!/usr/bin/env python3
"""
Validation script for evaluation calls and synthetic audio.
Checks:
1. Every .json has a matching .wav and vice versa.
2. JSON structure and validity:
   - categories must be subset of: Cost, Hygiene, Hospitality, Service Quality, Turnaround Time, Communication, Parts Availability, Staff Behaviour, Documentation, Other.
   - sentiment must be one of: POSITIVE, NEUTRAL, NEGATIVE, FRUSTRATED, ESCALATING.
3. Every transcript line starts with 'ICR: ' or 'CUSTOMER: '.
4. Audio format: mono, 16000 Hz, 16-bit PCM, duration between 30 and 180 seconds.
"""

import json
import os
import sys
import wave

CALLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls")

VALID_CATEGORIES = {
    "Cost",
    "Hygiene",
    "Hospitality",
    "Service Quality",
    "Turnaround Time",
    "Communication",
    "Parts Availability",
    "Staff Behaviour",
    "Documentation",
    "Other",
}

VALID_SENTIMENTS = {
    "POSITIVE",
    "NEUTRAL",
    "NEGATIVE",
    "FRUSTRATED",
    "ESCALATING",
}


def check_calls():
    errors = []

    if not os.path.isdir(CALLS_DIR):
        print(f"Error: Directory '{CALLS_DIR}' not found.")
        sys.exit(1)

    all_files = os.listdir(CALLS_DIR)
    json_files = {os.path.splitext(f)[0] for f in all_files if f.endswith(".json")}
    wav_files = {os.path.splitext(f)[0] for f in all_files if f.endswith(".wav")}

    other_files = [
        f for f in all_files
        if not f.endswith(".json") and not f.endswith(".wav") and not f.startswith(".")
    ]
    if other_files:
        errors.append(f"Unexpected files in calls/ directory: {other_files}")

    # 1. Pairing check
    missing_wavs = json_files - wav_files
    missing_jsons = wav_files - json_files
    if missing_wavs:
        for m in sorted(missing_wavs):
            errors.append(f"Missing WAV for {m}.json")
    if missing_jsons:
        for m in sorted(missing_jsons):
            errors.append(f"Missing JSON for {m}.wav")

    print(f"Checking {len(json_files)} call pairs...")

    # 2 & 3. Validate JSON and transcript lines
    for base in sorted(json_files):
        json_path = os.path.join(CALLS_DIR, f"{base}.json")
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            errors.append(f"Invalid JSON in {json_path}: {e}")
            continue

        if not isinstance(data, dict):
            errors.append(f"{base}.json: Root is not a JSON object")
            continue

        # Check required fields
        for field in ["transcript", "categories", "sentiment"]:
            if field not in data:
                errors.append(f"{base}.json: Missing field '{field}'")

        # Validate categories
        cats = data.get("categories", [])
        if not isinstance(cats, list):
            errors.append(f"{base}.json: 'categories' must be a list")
        else:
            invalid_cats = set(cats) - VALID_CATEGORIES
            if invalid_cats:
                errors.append(f"{base}.json: Invalid categories {invalid_cats}")

        # Validate sentiment
        sent = data.get("sentiment")
        if sent not in VALID_SENTIMENTS:
            errors.append(f"{base}.json: Invalid sentiment '{sent}' (must be one of {sorted(VALID_SENTIMENTS)})")

        # Validate transcript
        transcript = data.get("transcript", "")
        if not isinstance(transcript, str) or not transcript.strip():
            errors.append(f"{base}.json: 'transcript' is empty or not string")
        else:
            lines = transcript.split("\n")
            if len(lines) < 14 or len(lines) > 24:
                print(f"Notice: {base}.json has {len(lines)} lines (spec recommends 14-24).")
            for line_idx, line in enumerate(lines, 1):
                if not (line.startswith("ICR: ") or line.startswith("CUSTOMER: ")):
                    errors.append(
                        f"{base}.json (line {line_idx}): Line does not start with 'ICR: ' or 'CUSTOMER: ' -> {line[:40]!r}"
                    )

    # 4. Validate WAV files
    for base in sorted(wav_files):
        wav_path = os.path.join(CALLS_DIR, f"{base}.wav")
        try:
            with wave.open(wav_path, "rb") as wf:
                channels = wf.getnchannels()
                framerate = wf.getframerate()
                sampwidth = wf.getsampwidth()
                frames = wf.getnframes()
                duration = frames / float(framerate)

                if channels != 1:
                    errors.append(f"{base}.wav: Expected mono (1 channel), got {channels}")
                if framerate != 16000:
                    errors.append(f"{base}.wav: Expected sample rate 16000 Hz, got {framerate}")
                if sampwidth != 2:
                    errors.append(f"{base}.wav: Expected 16-bit PCM (2 bytes), got {sampwidth * 8}-bit ({sampwidth} bytes)")
                if duration < 30.0 or duration > 180.0:
                    errors.append(
                        f"{base}.wav: Duration {duration:.1f}s is out of range (must be between 30s and 180s)"
                    )
        except Exception as e:
            errors.append(f"Error opening WAV {wav_path}: {e}")

    if errors:
        print("\nCHECK FAILED! Found errors:")
        for err in errors:
            print(f"  - {err}")
        sys.exit(1)
    else:
        print(f"\nALL CHECKS PASSED successfully for {len(json_files)} calls!")
        sys.exit(0)


if __name__ == "__main__":
    check_calls()
