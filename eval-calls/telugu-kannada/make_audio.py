import os
import re
import json
import wave
import random
import asyncio
import tempfile
import subprocess
import imageio_ffmpeg
import edge_tts

VOICES = {
    "telugu": {
        "male": "te-IN-MohanNeural",
        "female": "te-IN-ShrutiNeural"
    },
    "kannada": {
        "male": "kn-IN-GaganNeural",
        "female": "kn-IN-SapnaNeural"
    }
}

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

def convert_to_pcm(input_audio_path: str) -> bytes:
    """Converts audio file to 16000Hz, 16-bit mono signed PCM using imageio-ffmpeg."""
    cmd = [
        FFMPEG_EXE,
        "-y",
        "-i", input_audio_path,
        "-ar", "16000",
        "-ac", "1",
        "-f", "s16le",
        "-acodec", "pcm_s16le",
        "-"
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
    return res.stdout

def create_silence_pcm(duration_sec: float) -> bytes:
    """Generates silence in 16000Hz, 16-bit mono signed PCM."""
    num_samples = int(16000 * duration_sec)
    return b'\x00' * (num_samples * 2)

async def synthesize_line(text: str, voice: str, rate: str, temp_dir: str, idx: int) -> bytes:
    """Synthesizes a single spoken line and returns 16kHz PCM bytes."""
    mp3_path = os.path.join(temp_dir, f"line_{idx}.mp3")
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    await communicate.save(mp3_path)
    pcm_bytes = convert_to_pcm(mp3_path)
    if os.path.exists(mp3_path):
        os.remove(mp3_path)
    return pcm_bytes

async def process_call(json_path: str, call_index: int):
    base_name = os.path.splitext(os.path.basename(json_path))[0]
    calls_dir = os.path.dirname(json_path)

    # Skip if already processed with duration tag
    if re.search(r'_\d+s$', base_name):
        print(f"Skipping already generated call: {base_name}")
        return

    # Check if a matching wav already exists
    wav_path = os.path.join(calls_dir, f"{base_name}.wav")
    if os.path.exists(wav_path):
        print(f"Skipping call with existing WAV: {base_name}")
        return

    print(f"\nProcessing call [{call_index + 1}/10]: {base_name}")

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Determine language
    if base_name.startswith("telugu"):
        lang = "telugu"
    elif base_name.startswith("kannada"):
        lang = "kannada"
    else:
        raise ValueError(f"Unknown language in filename: {base_name}")

    # Alternate gender of ICR and Customer across calls
    if call_index % 2 == 0:
        icr_voice = VOICES[lang]["female"]
        cust_voice = VOICES[lang]["male"]
    else:
        icr_voice = VOICES[lang]["male"]
        cust_voice = VOICES[lang]["female"]

    lines = [line.strip() for line in data["transcript"].split("\n") if line.strip()]

    combined_pcm = bytearray()

    with tempfile.TemporaryDirectory() as temp_dir:
        for idx, line in enumerate(lines):
            if line.startswith("ICR: "):
                speaker = "ICR"
                text = line[len("ICR: "):].strip()
                voice = icr_voice
            elif line.startswith("CUSTOMER: "):
                speaker = "CUSTOMER"
                text = line[len("CUSTOMER: "):].strip()
                voice = cust_voice
            else:
                continue

            # Slight speaking rate variation (-10% to +10%)
            rate_delta = random.randint(-8, 8)
            rate_str = f"{rate_delta:+d}%"

            line_pcm = await synthesize_line(text, voice, rate_str, temp_dir, idx)
            combined_pcm.extend(line_pcm)

            # Insert silence between lines (0.3 to 0.9s), except after last line
            if idx < len(lines) - 1:
                silence_dur = random.uniform(0.35, 0.85)
                silence_pcm = create_silence_pcm(silence_dur)
                combined_pcm.extend(silence_pcm)

    # Write final WAV
    temp_wav = os.path.join(calls_dir, f"temp_{base_name}.wav")
    with wave.open(temp_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(16000)
        wf.writeframes(combined_pcm)

    # Calculate duration
    with wave.open(temp_wav, "rb") as wf:
        nframes = wf.getnframes()
        rate = wf.getframerate()
        duration_sec = round(nframes / float(rate))

    print(f"Generated audio duration: {duration_sec}s")

    # Target filenames with duration suffix
    new_base = f"{base_name}_{duration_sec}s"
    final_wav = os.path.join(calls_dir, f"{new_base}.wav")
    final_json = os.path.join(calls_dir, f"{new_base}.json")

    # Rename wav
    if os.path.exists(final_wav):
        os.remove(final_wav)
    os.rename(temp_wav, final_wav)

    # Rename json (never modify content)
    if json_path != final_json:
        if os.path.exists(final_json):
            os.remove(final_json)
        os.rename(json_path, final_json)

    print(f"Renamed to: {new_base}.json and {new_base}.wav")

async def main():
    calls_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls")
    json_files = sorted([os.path.join(calls_dir, f) for f in os.listdir(calls_dir) if f.endswith(".json")])
    
    print(f"Found {len(json_files)} call definitions in {calls_dir}")
    for idx, jf in enumerate(json_files):
        await process_call(jf, idx)
    print("\nAll calls processed successfully!")

if __name__ == "__main__":
    asyncio.run(main())
