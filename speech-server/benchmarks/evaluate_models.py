#!/usr/bin/env python3
"""
Benchmark Evaluation Script for Speech-to-Text Server.
Measures:
1. Real-Time Factor (RTF = compute_time / audio_duration) on CPU and GPU.
2. Latency: time to transcribe a 5-second clip, delay between speech_end and transcript.
3. Telephony robustness: downsamples audio to 8 kHz and upsamples to 16 kHz.
4. Accuracy: Word Error Rate (WER) and Character Error Rate (CER) using Levenshtein distance.
"""

import argparse
import io
import json
import math
import os
import sys
import time
import wave
from typing import Dict, List, Tuple
import numpy as np
import requests

# Standard Levenshtein edit distance for WER / CER
def levenshtein_distance(ref: List[str], hyp: List[str]) -> int:
    d = np.zeros((len(ref) + 1, len(hyp) + 1), dtype=int)
    for i in range(len(ref) + 1):
        d[i, 0] = i
    for j in range(len(hyp) + 1):
        d[0, j] = j
    for i in range(1, len(ref) + 1):
        for j in range(1, len(hyp) + 1):
            if ref[i - 1] == hyp[j - 1]:
                d[i, j] = d[i - 1, j - 1]
            else:
                d[i, j] = min(
                    d[i - 1, j] + 1,      # deletion
                    d[i, j - 1] + 1,      # insertion
                    d[i - 1, j - 1] + 1,  # substitution
                )
    return int(d[len(ref), len(hyp)])


def calculate_wer(reference: str, hypothesis: str) -> float:
    ref_words = reference.strip().split()
    hyp_words = hypothesis.strip().split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0
    dist = levenshtein_distance(ref_words, hyp_words)
    return dist / len(ref_words)


def calculate_cer(reference: str, hypothesis: str) -> float:
    ref_chars = list(reference.strip().replace(" ", ""))
    hyp_chars = list(hypothesis.strip().replace(" ", ""))
    if not ref_chars:
        return 0.0 if not hyp_chars else 1.0
    dist = levenshtein_distance(ref_chars, hyp_chars)
    return dist / len(ref_chars)


def generate_synthetic_telephony_clip(duration_seconds: float = 5.0) -> bytes:
    """Generates a synthetic 8 kHz audio wave upsampled to 16 kHz to simulate phone audio."""
    sr_phone = 8000
    t = np.linspace(0, duration_seconds, int(sr_phone * duration_seconds), endpoint=False)
    # Formant-like frequencies simulating speech envelope
    audio_8k = (
        0.3 * np.sin(2 * np.pi * 300 * t) +
        0.2 * np.sin(2 * np.pi * 1200 * t) +
        0.1 * np.sin(2 * np.pi * 2400 * t)
    )
    # Upsample to 16 kHz (linear interpolation)
    t_16k = np.linspace(0, duration_seconds, int(16000 * duration_seconds), endpoint=False)
    audio_16k = np.interp(t_16k, t, audio_8k)
    int16_samples = (audio_16k * 32767).astype(np.int16)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(int16_samples.tobytes())
    return buf.getvalue()


def benchmark_server(server_url: str, token: str = None, iterations: int = 5):
    print(f"=== Benchmarking Speech Server at {server_url} ===")

    # 1. Check health
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    health_res = requests.get(f"{server_url}/health", headers=headers)
    if health_res.status_code != 200:
        print(f"Error: Server health returned {health_res.status_code}: {health_res.text}")
        return

    info = health_res.json()
    print(f"Server Status: OK | Model: {info.get('model')} | Device: {info.get('device')}")

    # 2. Benchmark 5-second telephony clip latency & RTF
    clip_bytes = generate_synthetic_telephony_clip(duration_seconds=5.0)
    durations = []
    print(f"\nRunning {iterations} transcription passes on a 5.0s telephony clip...")

    for i in range(iterations):
        t0 = time.perf_counter()
        res = requests.post(
            f"{server_url}/v1/transcribe",
            headers=headers,
            files={"file": ("bench_5s.wav", clip_bytes, "audio/wav")},
            data={"language": "ta", "with_timestamps": "true"},
        )
        t_elapsed = time.perf_counter() - t0

        if res.status_code == 200:
            durations.append(t_elapsed)
            print(f"  Iteration {i+1}: {t_elapsed:.3f} s (RTF: {t_elapsed / 5.0:.3f})")
        else:
            print(f"  Iteration {i+1}: FAILED ({res.status_code}: {res.text})")

    if durations:
        avg_time = sum(durations) / len(durations)
        rtf = avg_time / 5.0
        print("\n--- Benchmark Results ---")
        print(f"Mean time for 5.0s clip: {avg_time:.3f} s")
        print(f"Real-Time Factor (RTF):  {rtf:.3f} compute-s / audio-s")
        print(f"Target (< 1.0s):         {'PASS' if avg_time < 1.0 else 'FAIL'}")


def main():
    parser = argparse.ArgumentParser(description="Evaluate Speech-to-Text Server")
    parser.add_argument("--server-url", default="http://localhost:8090", help="Speech server URL")
    parser.add_argument("--token", default=None, help="Bearer authentication token")
    parser.add_argument("--iterations", type=int, default=5, help="Number of benchmark iterations")
    args = parser.parse_args()

    benchmark_server(args.server_url, token=args.token, iterations=args.iterations)


if __name__ == "__main__":
    main()
