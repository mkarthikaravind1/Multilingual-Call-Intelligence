"""Make reference transcripts for the real recordings with Sarvam.

The real recordings have no hand-checked transcripts. This writes Sarvam's
transcript of each one to test-audio/real-references-sarvam/<name>.txt, so
the other models can be scored against it. The scores then measure how
close each model comes to Sarvam, not true accuracy: correct a file by ear
and save it in test-audio/real-references/ to make it a true reference
(pack_calls.py prefers that folder).

Uses the product's settings: saaras:v3, mode codemix, language detected by
Sarvam. Each recording is cut into pieces of at most 25 s at quiet points,
because the REST endpoint takes short audio. The API key is read from the
repository's .env (SARVAM_API_KEY). It costs a few minutes of Sarvam credit.

    pip install numpy requests imageio-ffmpeg     (or have ffmpeg on PATH)
    python asr-benchmark/make_sarvam_references.py            # skips existing files
    python asr-benchmark/make_sarvam_references.py --force    # redo all
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import time
import wave
from pathlib import Path

import numpy as np
import requests

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import benchlib  # noqa: E402
from pack_calls import REAL_AUDIO, REAL_SOURCES  # noqa: E402

OUT_DIR = REAL_AUDIO / "real-references-sarvam"
URL = "https://api.sarvam.ai/speech-to-text"


def api_key() -> str:
    for line in (REPO / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("SARVAM_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("SARVAM_API_KEY not found in .env")


def wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(benchlib.SAMPLE_RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def transcribe(key: str, audio: np.ndarray) -> tuple[str, str | None]:
    for attempt in range(4):
        r = requests.post(
            URL, headers={"api-subscription-key": key},
            data={"model": "saaras:v3", "mode": "codemix", "language_code": "unknown"},
            files={"file": ("audio.wav", wav_bytes(audio), "audio/wav")}, timeout=60,
        )
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 ** attempt)
            continue
        if r.status_code >= 400:
            raise SystemExit(f"Sarvam answered {r.status_code}: {r.text[:300]}")
        body = r.json()
        return (body.get("transcript") or "").strip(), body.get("language_code")
    raise SystemExit(f"Sarvam kept failing ({r.status_code})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--force", action="store_true", help="redo recordings that already have a file")
    args = parser.parse_args()
    if "FFMPEG" not in os.environ:
        try:
            import imageio_ffmpeg

            os.environ["FFMPEG"] = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            pass  # use ffmpeg from PATH
    key = api_key()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    total = 0.0
    for name, rel in REAL_SOURCES:
        out = OUT_DIR / f"{name}.txt"
        if out.exists() and not args.force:
            print(f"{name}: already done")
            continue
        audio = benchlib.decode_to_16k(REAL_AUDIO / rel)
        pieces = benchlib.cut_long(audio)
        texts, langs = [], []
        for piece in pieces:
            text, lang = transcribe(key, piece)
            texts.append(text)
            langs.append(lang)
        out.write_text(" ".join(t for t in texts if t) + "\n", encoding="utf-8")
        seconds = len(audio) / benchlib.SAMPLE_RATE
        total += seconds
        print(f"{name}: {seconds:.0f} s in {len(pieces)} piece(s), language {sorted(set(map(str, langs)))}")
    print(f"done: {total / 60:.1f} min sent to Sarvam; files in {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
