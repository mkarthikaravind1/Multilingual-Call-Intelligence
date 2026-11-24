#!/usr/bin/env python3
"""
Generate realistic synthetic audio for evaluation calls using edge-tts.
Produces mono, 16000 Hz, 16-bit PCM WAV files and synchronizes JSON and WAV naming.
"""

import asyncio
import difflib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import wave

import edge_tts
import imageio_ffmpeg

CALLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls")

VOICE_CONFIG = {
    "malayalam": {
        "Male": "ml-IN-MidhunNeural",
        "Female": "ml-IN-SobhanaNeural",
    },
    "tamil": {
        "Male": "ta-IN-ValluvarNeural",
        "Female": "ta-IN-PallaviNeural",
    },
}


async def verify_and_resolve_voices():
    """Verify desired voices exist, falling back to closest match if needed."""
    available_voices = await edge_tts.list_voices()
    names = {v["ShortName"]: v for v in available_voices}

    resolved = {}
    for lang, genders in VOICE_CONFIG.items():
        resolved[lang] = {}
        for gender, desired_voice in genders.items():
            if desired_voice in names:
                resolved[lang][gender] = desired_voice
            else:
                # Find closest voice for locale
                prefix = "ml-IN" if lang == "malayalam" else "ta-IN"
                candidates = [
                    v["ShortName"] for v in available_voices
                    if v.get("Locale", "").startswith(prefix) and v.get("Gender") == gender
                ]
                if candidates:
                    resolved[lang][gender] = candidates[0]
                else:
                    closest = difflib.get_close_matches(desired_voice, list(names.keys()), n=1)
                    resolved[lang][gender] = closest[0] if closest else desired_voice
                print(f"Notice: voice {desired_voice} resolved to {resolved[lang][gender]}")
    return resolved


def pcm_silence(duration_sec: float, sample_rate: int = 16000) -> bytes:
    """Generate 16-bit mono PCM silence."""
    num_samples = int(sample_rate * duration_sec)
    return b"\x00\x00" * num_samples


async def generate_line_audio(text: str, voice: str, rate: str, temp_mp3: str):
    """Synthesize text using edge-tts."""
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(temp_mp3)


def mp3_to_pcm16(ffmpeg_exe: str, mp3_path: str, sample_rate: int = 16000) -> bytes:
    """Convert MP3 to 16000 Hz, mono, 16-bit signed PCM bytes using imageio-ffmpeg."""
    cmd = [
        ffmpeg_exe,
        "-v", "error",
        "-y",
        "-i", mp3_path,
        "-ar", str(sample_rate),
        "-ac", "1",
        "-c:a", "pcm_s16le",
        "-f", "s16le",
        "pipe:1"
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    return proc.stdout


async def process_call(json_path: str, call_index: int, voices_map: dict, ffmpeg_exe: str):
    """Process a single dialogue JSON into audio and rename files."""
    filename = os.path.basename(json_path)
    base_name, _ = os.path.splitext(filename)

    # Check language
    if base_name.startswith("malayalam"):
        lang = "malayalam"
    elif base_name.startswith("tamil"):
        lang = "tamil"
    else:
        print(f"Skipping unknown language prefix in {filename}")
        return

    # Check if already processed (existing matching wav)
    existing_wav = os.path.join(CALLS_DIR, f"{base_name}.wav")
    if os.path.exists(existing_wav):
        print(f"Skipping {filename}: WAV already exists ({base_name}.wav)")
        return

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    transcript = data.get("transcript", "").strip()
    if not transcript:
        print(f"Empty transcript in {filename}")
        return

    lines = transcript.split("\n")

    # Alternate gender playing the ICR
    # Even calls: ICR Male, Customer Female
    # Odd calls: ICR Female, Customer Male
    if call_index % 2 == 0:
        icr_voice = voices_map[lang]["Male"]
        customer_voice = voices_map[lang]["Female"]
    else:
        icr_voice = voices_map[lang]["Female"]
        customer_voice = voices_map[lang]["Male"]

    # Vary speaking rate between -10% and +10%
    icr_rate_val = random.randint(-8, 8)
    cust_rate_val = random.randint(-8, 8)
    icr_rate = f"{icr_rate_val:+d}%"
    cust_rate = f"{cust_rate_val:+d}%"

    print(f"\nProcessing {filename} (ICR: {icr_voice} @ {icr_rate}, Customer: {customer_voice} @ {cust_rate})...")

    combined_pcm = bytearray()

    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, raw_line in enumerate(lines):
            raw_line = raw_line.strip()
            if not raw_line:
                continue

            if raw_line.startswith("ICR: "):
                text = raw_line[5:].strip()
                voice = icr_voice
                rate = icr_rate
            elif raw_line.startswith("CUSTOMER: "):
                text = raw_line[10:].strip()
                voice = customer_voice
                rate = cust_rate
            else:
                raise ValueError(f"Line does not start with ICR: or CUSTOMER:: {raw_line}")

            line_mp3 = os.path.join(tmpdir, f"line_{idx}.mp3")
            await generate_line_audio(text, voice, rate, line_mp3)

            pcm_bytes = mp3_to_pcm16(ffmpeg_exe, line_mp3)
            combined_pcm.extend(pcm_bytes)

            # Insert 0.3 to 0.9s silence between lines (not after the final line)
            if idx < len(lines) - 1:
                silence_dur = random.uniform(0.3, 0.9)
                silence = pcm_silence(silence_dur)
                combined_pcm.extend(silence)

    # Calculate duration
    total_samples = len(combined_pcm) // 2
    duration_sec = total_samples / 16000.0
    rounded_sec = int(round(duration_sec))

    # Strip existing duration suffix if any (e.g. _80s)
    clean_stem = re.sub(r"_\d+s$", "", base_name)
    target_stem = f"{clean_stem}_{rounded_sec}s"
    final_wav_path = os.path.join(CALLS_DIR, f"{target_stem}.wav")
    final_json_path = os.path.join(CALLS_DIR, f"{target_stem}.json")

    # Write WAV file
    with wave.open(final_wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(combined_pcm)

    print(f"Generated {os.path.basename(final_wav_path)} (duration: {duration_sec:.1f}s)")

    # Rename JSON to match final WAV
    if json_path != final_json_path:
        os.rename(json_path, final_json_path)
        print(f"Renamed JSON to {os.path.basename(final_json_path)}")


async def main():
    voices_map = await verify_and_resolve_voices()
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

    json_files = sorted([
        os.path.join(CALLS_DIR, f)
        for f in os.listdir(CALLS_DIR)
        if f.endswith(".json")
    ])

    print(f"Found {len(json_files)} call files to process.")
    for idx, jf in enumerate(json_files):
        await process_call(jf, idx, voices_map, ffmpeg_exe)


if __name__ == "__main__":
    asyncio.run(main())
