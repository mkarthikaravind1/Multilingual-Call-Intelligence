"""Shared helpers for the Colab benchmark notebook: phone-line simulation,
a resumable runner that calls one model on every audio piece, and scoring.

Packed into asr_benchmark_data.zip by pack_calls.py, next to scoring.py.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from scoring import markdown_report, score_call, summarize

SAMPLE_RATE = 16000


def read_jsonl(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def write_wav(path: Path, audio: np.ndarray, rate: int = SAMPLE_RATE) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def mulaw_roundtrip(x: np.ndarray, mu: int = 255) -> np.ndarray:
    """Encode to 8-bit G.711 mu-law and decode again (the phone codec's loss)."""
    x = np.clip(x, -1.0, 1.0)
    y = np.sign(x) * np.log1p(mu * np.abs(x)) / np.log1p(mu)
    q = np.round((y + 1.0) / 2.0 * mu) / mu * 2.0 - 1.0  # 256 levels
    return np.sign(q) * ((1.0 + mu) ** np.abs(q) - 1.0) / mu


def phone_line(audio16k: np.ndarray) -> np.ndarray:
    """16 kHz -> 8 kHz (300-3400 Hz band) -> mu-law -> back to 16 kHz,
    as audio arrives from Asterisk."""
    from scipy.signal import butter, resample_poly, sosfiltfilt

    x8 = resample_poly(audio16k, 1, 2)
    sos = butter(4, [300, 3400], btype="bandpass", fs=8000, output="sos")
    x8 = sosfiltfilt(sos, x8)
    x8 = mulaw_roundtrip(x8)
    return resample_poly(x8, 2, 1).astype(np.float32)


def make_phone_copies(data_dir: Path, out_dir: Path) -> int:
    """Write a phone-line copy of every piece; returns how many were made."""
    out_dir.mkdir(parents=True, exist_ok=True)
    made = 0
    for row in read_jsonl(data_dir / "manifest.jsonl"):
        dst = out_dir / Path(row["file"]).name
        if dst.exists():
            continue
        write_wav(dst, phone_line(read_wav(data_dir / row["file"])))
        made += 1
    return made


def decode_to_16k(src: Path) -> np.ndarray:
    """Any audio file -> 16 kHz mono float32, with ffmpeg (Colab has it)."""
    pcm = subprocess.run(
        [os.environ.get("FFMPEG", "ffmpeg"), "-v", "error", "-i", str(src), "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
        check=True, capture_output=True,
    ).stdout
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def cut_long(audio: np.ndarray, max_s: float = 25.0, min_s: float = 8.0, frame_s: float = 0.05) -> list[np.ndarray]:
    """Cut audio into pieces of at most max_s seconds, each cut at the
    quietest frame between min_s and max_s from the piece's start."""
    frame = int(frame_s * SAMPLE_RATE)
    max_n, min_n = int(max_s * SAMPLE_RATE), int(min_s * SAMPLE_RATE)
    pieces, start = [], 0
    while len(audio) - start > max_n:
        window = audio[start + min_n: start + max_n]
        n = len(window) // frame
        energy = np.sqrt(np.mean(window[: n * frame].reshape(n, frame) ** 2, axis=1))
        cut = start + min_n + int(np.argmin(energy)) * frame + frame // 2
        pieces.append(audio[start:cut])
        start = cut
    if len(audio) - start > 0.1 * SAMPLE_RATE:
        pieces.append(audio[start:])
    return pieces


def prepare_real(data_dir: Path, out_dir: Path) -> tuple[list[dict], list[dict]]:
    """Decode and cut the real recordings listed in real.jsonl into out_dir.
    They are real phone audio already, so no phone-line simulation.
    Returns (manifest rows, call rows); calls without a reference are
    transcribed but not scored."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest, calls = [], []
    for rec in read_jsonl(data_dir / "real.jsonl"):
        pieces = cut_long(decode_to_16k(data_dir / rec["file"]))
        rows = []
        for i, audio in enumerate(pieces, start=1):
            seg = f"{rec['call']}__{i:02d}"
            dst = out_dir / f"{seg}.wav"
            if not dst.exists():
                write_wav(dst, audio)
            rows.append({"segment": seg, "file": f"segments/{seg}.wav", "call": rec["call"],
                         "dataset": "real", "order": i, "seconds": round(len(audio) / SAMPLE_RATE, 3)})
        manifest.extend(rows)
        calls.append({**rec, "seconds": round(sum(r["seconds"] for r in rows), 3)})
    return manifest, calls


def real_transcripts_markdown(calls: list[dict], results_dir: Path) -> str:
    """Each real recording's text from every model, one under the other."""
    results = {p.stem: read_jsonl(p) for p in sorted(results_dir.glob("*.jsonl"))}
    out = ["# Real recordings: what each model heard", "",
           "Compare by ear. Recordings with a reference are also scored in REPORT.md.", ""]
    for call in calls:
        out += [f"## {call['call']} ({call['seconds']:.0f} s)", ""]
        if call.get("reference"):
            who = "Sarvam's transcript, not hand-checked" if call.get("reference_source") == "sarvam" else "hand-checked"
            out += [f"**Reference ({who}):** {call['reference']}", ""]
        for engine, rows in results.items():
            pieces = sorted((r for r in rows if r["call"] == call["call"]), key=lambda r: r["order"])
            if pieces:
                text = " ".join((r.get("text") or "").strip() for r in pieces)
                langs = sorted({r.get("language") or "-" for r in pieces})
                out += [f"**{engine}** (language: {', '.join(langs)}): {text}", ""]
    return "\n".join(out)


def run_engine(
    name: str,
    transcribe: Callable[[str], dict],
    manifest: list[dict],
    audio_dir: Path,
    results_dir: Path,
    sync: Callable[[], None] | None = None,
    limit: int | None = None,
) -> Path:
    """Call transcribe(path) -> {"text", "language"} on each piece, timing it.
    Results are appended to <results_dir>/<name>.jsonl as they come, so a
    disconnected session resumes where it stopped. Errors are recorded per
    piece and do not stop the run."""
    results_dir.mkdir(parents=True, exist_ok=True)
    out = results_dir / f"{name}.jsonl"
    done = {r["segment"] for r in read_jsonl(out)}
    todo = [r for r in manifest if r["segment"] not in done][: limit or None]
    started = time.time()
    with open(out, "a", encoding="utf-8") as f:
        for i, row in enumerate(todo, 1):
            path = str(audio_dir / Path(row["file"]).name)
            t0 = time.perf_counter()
            try:
                result = dict(transcribe(path) or {})
                error = None
            except Exception as exc:  # one bad piece must not stop the benchmark
                result, error = {}, f"{type(exc).__name__}: {exc}"[:300]
            if sync:
                sync()
            record = {
                "segment": row["segment"], "call": row["call"], "order": row["order"],
                "text": result.get("text") or "", "language": result.get("language"),
                "compute_seconds": round(time.perf_counter() - t0, 4), "error": error,
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            f.flush()
            if i % 50 == 0 or i == len(todo):
                print(f"  {name}: {i}/{len(todo)} pieces, {time.time() - started:.0f} s")
            if error and i <= 3:
                print(f"  {name}: piece {row['segment']} failed: {error}")
            if i <= 3 and not error:  # eyeball the first outputs: garbage shows up here
                print(f"  {name}: {row['segment']} [{record['language']}] {record['text'][:100]!r}")
    return out


def score_engine(calls: list[dict], results: list[dict]) -> list[dict]:
    """Score every call that has at least one result (pieces in order)."""
    by_call: dict[str, list[dict]] = {}
    for r in results:
        by_call.setdefault(r["call"], []).append(r)
    scored = []
    for call in calls:
        if not call.get("reference"):
            continue
        pieces = sorted(by_call.get(call["call"], []), key=lambda r: r["order"])
        if pieces:
            scored.append(score_call(call, pieces))
    return scored


def build_report(calls: list[dict], results_dir: Path, notes: dict[str, str] | None = None,
                 exclude: tuple[str, ...] = ()):
    """Returns (markdown, {engine: summary}, {engine: per-call scores}).
    Engines named in exclude are left out (e.g. Sarvam, when the references
    are Sarvam's own transcripts)."""
    summaries, per_call = {}, {}
    for path in sorted(results_dir.glob("*.jsonl")):
        if path.stem in exclude:
            continue
        scored = score_engine(calls, read_jsonl(path))
        if scored:
            per_call[path.stem] = scored
            summaries[path.stem] = summarize(scored)
    return markdown_report(summaries, notes), summaries, per_call
