"""Make synthetic (text-to-speech) WAV files for every call JSON in calls/.

Usage:  python make_audio.py
Safe to re-run: calls that already have a WAV are skipped.
Output: mono, 16000 Hz, 16-bit PCM WAV, same name as the JSON.
The JSON files are only read, never changed.
"""
import asyncio
import json
import random
import subprocess
import sys
import tempfile
import wave
import zlib
from pathlib import Path

import edge_tts
import imageio_ffmpeg

if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is required.")

HERE = Path(__file__).resolve().parent
CALLS = HERE / "calls"
SAMPLE_RATE = 16000

# (male voice, female voice)
VOICES = {
    "english": ("en-IN-PrabhatNeural", "en-IN-NeerjaNeural"),
    "tamil": ("ta-IN-ValluvarNeural", "ta-IN-PallaviNeural"),
}


def language_of(path: Path) -> str:
    lang = path.name.split("_", 1)[0].lower()
    if lang not in VOICES:
        raise ValueError(f"{path.name}: file name must start with one of {sorted(VOICES)}")
    return lang


async def speak_to_pcm(text: str, voice: str, rate: str, ffmpeg: str, tmpdir: Path) -> bytes:
    """Synthesise one line and return raw 16 kHz mono 16-bit PCM bytes."""
    mp3 = tmpdir / "line.mp3"
    await edge_tts.Communicate(text, voice, rate=rate).save(str(mp3))
    proc = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(mp3), "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
        capture_output=True,
        check=True,
    )
    return proc.stdout


async def make_call(json_path: Path, index: int, ffmpeg: str) -> None:
    wav_path = json_path.with_suffix(".wav")
    lang = language_of(json_path)
    male, female = VOICES[lang]
    # Alternate which gender plays the ICR from call to call.
    icr_voice, cust_voice = (male, female) if index % 2 == 0 else (female, male)

    # Seed from the file name so a re-run of one call gives the same result.
    rng = random.Random(zlib.crc32(json_path.stem.encode("utf-8")))
    rate_pct = rng.randint(-10, 10)
    rate = f"{rate_pct:+d}%"

    data = json.loads(json_path.read_text(encoding="utf-8"))
    pcm = bytearray()
    with tempfile.TemporaryDirectory() as tmp:
        for line in data["transcript"].split("\n"):
            if line.startswith("ICR: "):
                voice, text = icr_voice, line[len("ICR: "):]
            elif line.startswith("CUSTOMER: "):
                voice, text = cust_voice, line[len("CUSTOMER: "):]
            else:
                raise ValueError(f"{json_path.name}: bad line: {line!r}")
            pcm += await speak_to_pcm(text, voice, rate, ffmpeg, Path(tmp))
            silence_s = rng.uniform(0.3, 0.9)
            pcm += b"\x00\x00" * int(SAMPLE_RATE * silence_s)

    tmp_wav = wav_path.with_suffix(".wav.part")
    with wave.open(str(tmp_wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(bytes(pcm))
    tmp_wav.replace(wav_path)  # only a finished file ever gets the .wav name
    print(f"made {wav_path.name} (ICR={icr_voice}, CUSTOMER={cust_voice}, rate={rate})")


async def main() -> int:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    files = sorted(CALLS.glob("*.json"))
    if not files:
        print(f"No .json files found in {CALLS}")
        return 1
    failures = 0
    for i, path in enumerate(files):
        if path.with_suffix(".wav").exists():
            print(f"skip {path.name} (WAV exists)")
            continue
        try:
            await make_call(path, i, ffmpeg)
        except Exception as exc:  # keep going; re-run to retry failures
            failures += 1
            print(f"FAILED {path.name}: {exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
