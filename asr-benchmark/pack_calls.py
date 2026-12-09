"""Pack the 50 labelled test calls into one zip for the Colab benchmark.

The calls live on three team branches (not merged into main). This script
reads them straight from git, so nothing is checked out or merged:

    team/jsairam-labelled-calls      eval-calls/labelled-set     30 English + Tamil
    team/praveen-malayalam-tamil-calls eval-calls/malayalam-tamil 10 Malayalam + Tamil
    team/elakiya-telugu-kannada-calls  eval-calls/telugu-kannada  10 Telugu + Kannada

Each call's WAV was made by text-to-speech, one transcript line at a time,
with digital silence (exact zeros) between lines. Gaps inside a line are
often as long as gaps between lines, so the audio cannot be matched to
transcript lines reliably. Instead each call is cut at every silence of at
least 0.4 s (like the live pipeline's pause-based chunks), the pieces are
transcribed in order, and the joined text is scored against the whole call.

Run from the repository root (standard library only):

    python asr-benchmark/pack_calls.py

Writes asr-benchmark/dist/asr_benchmark_data.zip with:
    segments/<call>__<nn>.wav   16 kHz mono 16-bit, one per audio piece
    manifest.jsonl              one row per piece, in call order
    calls.jsonl                 one row per call: reference text, language,
                                categories and sentiment
    real/<name>.mp3             the real recordings from test-audio/, as they are
                                (the notebook decodes and cuts them with ffmpeg)
    real.jsonl                  one row per real recording. "reference" is the
                                hand-checked transcript from
                                test-audio/real-references/<name>.txt if it
                                exists ("reference_source": "hand"), else
                                Sarvam's transcript from
                                test-audio/real-references-sarvam/<name>.txt
                                ("sarvam", made by make_sarvam_references.py),
                                else null (transcribed, not scored)
    scoring.py, benchlib.py     the code the notebook imports
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import wave
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
from scoring import line_language, is_code_mixed  # noqa: E402

SOURCES = [
    ("labelled-set", "origin/team/jsairam-labelled-calls", "eval-calls/labelled-set/calls"),
    ("malayalam-tamil", "origin/team/praveen-malayalam-tamil-calls", "eval-calls/malayalam-tamil/calls"),
    ("telugu-kannada", "origin/team/elakiya-telugu-kannada-calls", "eval-calls/telugu-kannada/calls"),
]

# Real phone recordings (test-audio/ is git-ignored). Short names hide the
# original file names, which carry IDs.
REAL_AUDIO = REPO / "test-audio"
REAL_REFERENCES = REAL_AUDIO / "real-references"
SARVAM_REFERENCES = REAL_AUDIO / "real-references-sarvam"
REAL_SOURCES = [
    ("real_noisy_01", "noisy_recordings_real/1788952736886-7ac4cf60-389d-48bd-b6a6-d70999a578e8-13a239f052ffd57c008b9e4cb51057e3 (1).mp3"),
    ("real_noisy_02", "noisy_recordings_real/1788952744533-2a827bb7-cb66-4099-9ae3-7f981e646ca5-2e46669217921026750096b34dbdcf39 (1).mp3"),
    ("real_noisy_03", "noisy_recordings_real/1788952932039-e7a0d9c6-11bd-4235-965d-cf6e30f8a109-f6ecbcb9166612c38fca8d83beb10f30 (1).mp3"),
    ("real_noisy_04", "noisy_recordings_real/1788953016717-cc47f149-534c-40d9-b0b7-a119bf9ecc1d-aad3eb5dc020a0c3023e9df87110cb21.mp3"),
    ("real_noisy_05", "noisy_recordings_real/1788953233226-664db0c4-103a-4ae2-8b94-6cccfb04a6e6-2be74a51721b81c21266f454cc7ad4a6 (1).mp3"),
    ("real_noisy_06", "noisy_recordings_real/1788953787191-8cb36ac0-f463-4f37-82f3-46548f061932-f6e2be560df9edaa12ce4d3f19f81ed6 (1).mp3"),
    ("real_post_service", "recording_call_post_service-final.mp3"),
    ("real_pre_booking", "recording_call_pre_booking.mp3"),
]

SAMPLE_RATE = 16000
# Cut at 0.4 s or more of exact-zero samples.
MIN_GAP_SAMPLES = int(0.4 * SAMPLE_RATE)
_ZERO_RUN = re.compile(rb"(?:\x00\x00){%d,}" % MIN_GAP_SAMPLES)
_SPEAKER = re.compile(r"^\s*(ICR|CUSTOMER)\s*:\s*", re.IGNORECASE)


def git_bytes(ref: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(REPO), "show", f"{ref}:{path}"],
        check=True, capture_output=True,
    ).stdout


def git_list(ref: str, folder: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(REPO), "ls-tree", "--name-only", f"{ref}:{folder}"],
        check=True, capture_output=True, text=True,
    ).stdout
    return sorted(line for line in out.splitlines() if line.endswith(".json"))


def read_pcm(wav_bytes: bytes) -> bytes:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError("expected 16 kHz mono 16-bit WAV")
        return w.readframes(w.getnframes())


def split_on_silence(pcm: bytes) -> list[bytes]:
    """Cut 16-bit PCM at runs of exact-zero samples of at least 0.4 s."""
    pieces, start = [], 0
    for m in _ZERO_RUN.finditer(pcm):
        a, b = m.start(), m.end()
        if a % 2:  # keep sample alignment: the run began on a high byte
            a += 1
        if b % 2:
            b -= 1
        if b - a < MIN_GAP_SAMPLES * 2:
            continue
        if a > start:
            pieces.append(pcm[start:a])
        start = b
    if start < len(pcm):
        pieces.append(pcm[start:])
    # Drop near-empty slivers (under 0.1 s) left at the edges.
    return [p for p in pieces if len(p) >= 0.1 * SAMPLE_RATE * 2]


def to_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def transcript_lines(transcript: str) -> list[tuple[str, str]]:
    rows = []
    for raw in transcript.splitlines():
        if not raw.strip():
            continue
        m = _SPEAKER.match(raw)
        speaker = m.group(1).upper() if m else "UNKNOWN"
        rows.append((speaker, raw[m.end():].strip() if m else raw.strip()))
    return rows


def make_rows(dataset: str, call_id: str, pieces: list[bytes]) -> list[dict]:
    return [
        {
            "segment": f"{call_id}__{i:02d}",
            "file": f"segments/{call_id}__{i:02d}.wav",
            "call": call_id,
            "dataset": dataset,
            "order": i,
            "seconds": round(len(pcm) / 2 / SAMPLE_RATE, 3),
        }
        for i, pcm in enumerate(pieces, start=1)
    ]


def main() -> int:
    dist = HERE / "dist"
    dist.mkdir(exist_ok=True)
    out = dist / "asr_benchmark_data.zip"
    manifest, calls, skipped = [], [], []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for dataset, ref, folder in SOURCES:
            for name in git_list(ref, folder):
                call_id = name[:-5]
                label = json.loads(git_bytes(ref, f"{folder}/{name}").decode("utf-8"))
                lines = transcript_lines(label["transcript"])
                reference = " ".join(text for _, text in lines)
                pieces = split_on_silence(read_pcm(git_bytes(ref, f"{folder}/{call_id}.wav")))
                if not pieces:
                    skipped.append(f"{call_id}: no audio found")
                    continue
                rows = make_rows(dataset, call_id, pieces)
                for row, pcm in zip(rows, pieces):
                    z.writestr(row["file"], to_wav(pcm))
                manifest.extend(rows)
                calls.append({
                    "call": call_id, "dataset": dataset,
                    "language": line_language(reference),
                    "code_mixed": is_code_mixed(reference),
                    "reference": reference,
                    "seconds": round(sum(r["seconds"] for r in rows), 3),
                    "categories": label.get("categories", []),
                    "sentiment": label.get("sentiment"),
                })
        real = []
        for name, rel in REAL_SOURCES:
            src = REAL_AUDIO / rel
            if not src.exists():
                skipped.append(f"{name}: {src} not found")
                continue
            z.write(src, f"real/{name}.mp3")
            reference, source = None, None
            for folder, label in ((REAL_REFERENCES, "hand"), (SARVAM_REFERENCES, "sarvam")):
                ref_file = folder / f"{name}.txt"
                if ref_file.exists() and ref_file.read_text(encoding="utf-8").strip():
                    reference, source = ref_file.read_text(encoding="utf-8").strip(), label
                    break
            if reference:
                reference = " ".join(text for _, text in transcript_lines(reference))
            real.append({
                "call": name, "dataset": "real", "file": f"real/{name}.mp3",
                "reference": reference, "reference_source": source,
                "language": line_language(reference) if reference else None,
                "code_mixed": is_code_mixed(reference) if reference else False,
            })
        z.writestr("real.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in real))
        z.writestr("manifest.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in manifest))
        z.writestr("calls.jsonl", "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in calls))
        z.write(HERE / "scoring.py", "scoring.py")
        z.write(HERE / "benchlib.py", "benchlib.py")

    seconds = sum(c["seconds"] for c in calls)
    by_lang: dict[str, int] = {}
    for c in calls:
        by_lang[c["language"]] = by_lang.get(c["language"], 0) + 1
    longest = max((r["seconds"] for r in manifest), default=0)
    print(f"{len(calls)} calls, {len(manifest)} pieces, {seconds / 60:.1f} min of speech -> {out}")
    print("calls per language:", dict(sorted(by_lang.items())))
    print("code-mixed calls:", sum(c["code_mixed"] for c in calls), f"; longest piece {longest:.1f} s")
    sources = [r["reference_source"] or "none" for r in real]
    print(f"real recordings: {len(real)}; references:", {s: sources.count(s) for s in sorted(set(sources))})
    for s in skipped:
        print("SKIPPED", s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
