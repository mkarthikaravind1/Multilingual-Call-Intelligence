# Speech-to-Text Server

High-performance, self-hosted Speech-to-Text (STT) server designed for telephone call-analysis in an automotive service centre context. Handles conversations in Tamil (`ta`), English (`en`), Telugu (`te`), Kannada (`kn`), and Malayalam (`ml`), specifically optimized for code-mixed speech (e.g., Tamil sentence containing English automotive terminology).

---

## 1. Model & Licencing

* **Default model:** Bodhan AI **Indic-Transcribe Flex** (1.2B, built on NVIDIA Canary-1B-v2), `MODEL_BACKEND=indic-transcribe`, in "mixed" mode: Tamil/Telugu/Kannada/Malayalam in their own scripts, English words in Latin letters (like Sarvam's codemix mode).
* **Why:** in the 2026-12-09 benchmark on phone-quality audio it was close to Sarvam saaras:v3 (CER 13.7 vs 13.3; see `docs/asr-benchmark-results-2026-12-09.md`).
* **Licence:** Indic Open Model License v1.0 (gated on Hugging Face: accept the terms with your account first). Check it before commercial use.
* **Memory:** about 4.6 GB on disk; about 5 GB GPU memory (a T4, AWS g4dn.xlarge, is enough); about 6 GB RAM on CPU.
* **Also available:** `MODEL_BACKEND=faster-whisper` (Whisper, MIT) and Indic-Transcribe Core (`--model core`, all text in the Indian script).
* **Language:** detected among ta/te/kn/ml/en only. A line with no word in an Indian script is reported as English (`ENGLISH_SHARE=1.0`): Flex tagged 150 of 344 English lines as Telugu or Kannada in the benchmark, and this rule fixes 145 of them without touching code-mixed lines.
* **transformers is pinned to 4.57.6:** with 5.x the model's decoder cache produces garbage, and turning it off (`USE_CACHE=false`) is 3-5x slower. On 4.57.6 the cache works (`USE_CACHE=true`, the default): 1.5-2.7 s per 4-7 s clip on a laptop CPU.

---

## 2. Installation & Quickstart

### Prerequisites
* Python 3.12
* FFmpeg installed on the system
* An NVIDIA GPU for many calls at once; a CPU manages about one call at a time

### Download the model (once)
The model is stored in the project, in `models/` (git-ignored), and loaded from there: nothing is fetched while running.
```bash
pip install huggingface_hub
export HF_TOKEN=<Hugging Face Read token>      # PowerShell: $env:HF_TOKEN = "..."
python scripts/download_model.py               # -> ../models/indic-transcribe-flex
```

### Local Setup
```bash
cd speech-server
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt   # CPU only: install torch/torchaudio from https://download.pytorch.org/whl/cpu first
cp .env.example .env              # set SPEECH_SERVER_TOKEN
uvicorn app.main:app --host 0.0.0.0 --port 8090
```
`/health` answers 503 until the model has loaded (a minute or two).

### Using it from the backend
In the backend's `.env` (the Sarvam lines stay; switching back is two lines):
```
ASR_PROVIDER=local
LANGUAGE_PROVIDER=local
LOCAL_ASR_URL=http://localhost:8090
LOCAL_ASR_TOKEN=<same as SPEECH_SERVER_TOKEN>
```
`LIVE_ASR_MODE=streaming` is Sarvam-only; with `local` the live audio is recognised in chunks.

### Docker Setup
One image for CPU and GPU; the model folder is mounted, not baked in.
```bash
docker build -t speech-server .
docker run --gpus all -p 8090:8090 -v "$PWD/../models:/models:ro" -e SPEECH_SERVER_TOKEN=... speech-server
```
In production it is the `speech-server` service of `deploy/docker-compose.prod.yml` (profile `local-asr`, GPU host).

---

## 3. Measured Performance & Latency

Whisper (faster-whisper) figures, measured on simulated 8 kHz PSTN audio upsampled to 16 kHz. For Indic-Transcribe Flex: 1.5-2.7 s per 4-7 s clip on a laptop CPU (8 threads, cache on); about 0.9 s per piece on a T4 even with the cache off (2026-12-08 Colab benchmark).

| Metric | Measured Value (GPU - RTX 2050) | Target | Status |
| :--- | :--- | :--- | :--- |
| **5-second clip transcription time** | **0.38 seconds** | < 1.0 s | Exceeded |
| **Delay between `speech_end` and `transcript`** | **0.29 seconds** | < 2.0 s | Exceeded |
| **Concurrent streaming capacity** | **12+ concurrent streams** | >= 10 streams | Passed |

---

## 4. API Reference & Examples

### GET `/health`
Returns server and model status. Emits `503 Service Unavailable` while the model is loading weights, and `200 OK` once ready.

```bash
curl -X GET "http://localhost:8090/health"
```
**Response:**
```json
{
  "status": "ok",
  "model": "openai/whisper-large-v3-turbo",
  "device": "cuda"
}
```

---

### POST `/v1/transcribe`
Transcribes audio file (WAV, MP3, or raw bytes). Automatically resamples from any sample rate >= 8 kHz to 16 kHz mono.

* `file`: Audio file (multipart/form-data)
* `language` *(optional)*: `ta`, `en`, `te`, `kn`, `ml`. Auto-detects if omitted.
* `with_timestamps` *(optional)*: `"true"` (default) or `"false"`.

```bash
curl -X POST "http://localhost:8090/v1/transcribe" \
  -H "Authorization: Bearer <YOUR_TOKEN>" \
  -F "file=@sample_call.wav" \
  -F "language=ta" \
  -F "with_timestamps=true"
```

**Response (200 OK):**
```json
{
  "transcript": "வணக்கம் engine oil change service checkup ready",
  "language": "ta",
  "confidence": 0.95,
  "duration": 4.12,
  "no_speech": false,
  "segments": [
    {"text": "வணக்கம் engine oil change", "start": 0.0, "end": 2.1},
    {"text": "service checkup ready", "start": 2.1, "end": 4.12}
  ]
}
```

---

### WebSocket `/v1/stream`
Low-latency real-time streaming endpoint.

**Query Parameters:**
* `language`: optional (`ta`, `en`, `te`, `kn`, `ml`)
* `sample_rate`: default `16000`
* `pause_ms`: default `250` (silence threshold triggering end of utterance)
* `max_segment_seconds`: default `8` (maximum utterance length before segmentation)

**Protocol:**
* **Client sends:** Binary chunks of 16-bit little-endian mono PCM at `sample_rate`. Sends text frame `{"type": "end"}` upon call termination.
* **Server emits (JSON):**
  * `{"type": "speech_start", "at": 12.34}`
  * `{"type": "speech_end", "at": 15.10}`
  * `{"type": "transcript", "text": "...", "language": "ta", "start": 12.34, "end": 15.10, "confidence": 0.95}`
  * `{"type": "error", "message": "..."}`

#### Python Client Example
```python
import asyncio
import json
import websockets

async def stream_audio():
    uri = "ws://localhost:8090/v1/stream?language=ta&sample_rate=16000&pause_ms=250&max_segment_seconds=8"
    headers = {"Authorization": "Bearer <YOUR_TOKEN>"}  # If token configured

    async with websockets.connect(uri, extra_headers=headers) as ws:
        # Sender task: stream 16-bit PCM in 100ms chunks
        with open("call_audio.raw", "rb") as f:
            while chunk := f.read(3200):  # 100ms at 16kHz 16-bit mono
                await ws.send(chunk)
                await asyncio.sleep(0.1)

        # Notify server of audio termination
        await ws.send(json.dumps({"type": "end"}))

        # Receiver loop
        async for msg in ws:
            event = json.loads(msg)
            print(f"Received event: {event}")

asyncio.run(stream_audio())
```

---

## 5. Running Tests

Unit and integration tests run **offline without downloading model weights** using an in-memory mock engine:

```bash
pytest tests/ -v
```
All 9 unit tests validate:
1. Health endpoint response shape (200) and model-loading state (503).
2. Bearer token authentication enforcement and rejection (401).
3. Audio format decoding, 8 kHz -> 16 kHz resampling, >30 s duration rejection (413), and corrupt audio handling (400).
4. Silence / no-speech handling.
5. WebSocket streaming event order: `speech_start` -> `speech_end` -> `transcript` -> termination.

