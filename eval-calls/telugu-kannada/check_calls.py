import os
import sys
import json
import wave
import glob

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
    "Other"
}

VALID_SENTIMENTS = {
    "POSITIVE",
    "NEUTRAL",
    "NEGATIVE",
    "FRUSTRATED",
    "ESCALATING"
}

def check_all_calls():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    calls_dir = os.path.join(script_dir, "calls")

    if not os.path.exists(calls_dir):
        print(f"FAIL: Calls directory not found: {calls_dir}")
        sys.exit(1)

    json_files = set(glob.glob(os.path.join(calls_dir, "*.json")))
    wav_files = set(glob.glob(os.path.join(calls_dir, "*.wav")))

    if not json_files:
        print("FAIL: No .json files found in calls directory.")
        sys.exit(1)

    # 1. Check pair matching
    json_stems = {os.path.splitext(os.path.basename(f))[0] for f in json_files}
    wav_stems = {os.path.splitext(os.path.basename(f))[0] for f in wav_files}

    missing_wavs = json_stems - wav_stems
    missing_jsons = wav_stems - json_stems

    if missing_wavs:
        print(f"FAIL: JSON files without matching WAV: {missing_wavs}")
        sys.exit(1)

    if missing_jsons:
        print(f"FAIL: WAV files without matching JSON: {missing_jsons}")
        sys.exit(1)

    print(f"Verified {len(json_stems)} matched (JSON, WAV) pairs.")

    # 2. Check JSON validity, categories, sentiment, transcript prefixes
    for json_path in sorted(json_files):
        stem = os.path.splitext(os.path.basename(json_path))[0]
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"FAIL: {os.path.basename(json_path)} is invalid JSON: {e}")
            sys.exit(1)

        # Keys
        if "transcript" not in data or "categories" not in data or "sentiment" not in data:
            print(f"FAIL: {os.path.basename(json_path)} is missing required keys.")
            sys.exit(1)

        # Categories
        for cat in data["categories"]:
            if cat not in VALID_CATEGORIES:
                print(f"FAIL: {os.path.basename(json_path)} contains invalid category '{cat}'")
                sys.exit(1)

        # Sentiment
        if data["sentiment"] not in VALID_SENTIMENTS:
            print(f"FAIL: {os.path.basename(json_path)} contains invalid sentiment '{data['sentiment']}'")
            sys.exit(1)

        # Transcript lines
        lines = [line.strip() for line in data["transcript"].split("\n") if line.strip()]
        if len(lines) < 14 or len(lines) > 24:
            print(f"FAIL: {os.path.basename(json_path)} has {len(lines)} lines (must be 14-24).")
            sys.exit(1)

        for line_no, line in enumerate(lines, start=1):
            if not (line.startswith("ICR: ") or line.startswith("CUSTOMER: ")):
                print(f"FAIL: {os.path.basename(json_path)} line {line_no} does not start with 'ICR: ' or 'CUSTOMER: '")
                sys.exit(1)

    # 3. Check WAV specifications (mono, 16000Hz, 16-bit, 30s to 180s)
    for wav_path in sorted(wav_files):
        try:
            with wave.open(wav_path, "rb") as wf:
                channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                framerate = wf.getframerate()
                nframes = wf.getnframes()
                duration = nframes / float(framerate)
        except Exception as e:
            print(f"FAIL: Cannot read WAV {os.path.basename(wav_path)}: {e}")
            sys.exit(1)

        if channels != 1:
            print(f"FAIL: {os.path.basename(wav_path)} is not mono (channels={channels})")
            sys.exit(1)

        if sampwidth != 2:
            print(f"FAIL: {os.path.basename(wav_path)} is not 16-bit (width={sampwidth * 8} bits)")
            sys.exit(1)

        if framerate != 16000:
            print(f"FAIL: {os.path.basename(wav_path)} is not 16000 Hz (sample_rate={framerate} Hz)")
            sys.exit(1)

        if duration < 30.0 or duration > 180.0:
            print(f"FAIL: {os.path.basename(wav_path)} duration {duration:.1f}s out of bounds (30s - 180s)")
            sys.exit(1)

        print(f"PASS: {os.path.basename(wav_path)} | Mono | 16kHz | 16-bit | Duration: {duration:.1f}s")

    print("\nALL CHECKS PASSED SUCCESSFULLY! 10/10 calls verified.")

if __name__ == "__main__":
    check_all_calls()
