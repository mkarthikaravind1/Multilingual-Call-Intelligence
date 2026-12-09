"""Builds the Colab notebook from the cells below.

    python asr-benchmark/make_notebook.py asr-benchmark/asr_benchmark.ipynb
"""
import json
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
cells = []


def md(text):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip("\n")})


def code(text):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None,
                  "outputs": [], "source": text.strip("\n")})


md(r"""
# Speech-to-text benchmark: Sarvam vs open-source models

The benchmark runs 50 labelled test calls (computer-generated speech) through each speech-to-text model. It plays them through a simulated phone line first. It then scores each model's text against the correct transcript.

It also runs 8 **real phone recordings** (6 short noisy clips and the post-service and pre-booking calls). They are real phone audio already, so they get no simulation. Their references are **Sarvam's own transcripts** (made with `make_sarvam_references.py`), unless a hand-checked one exists. Scores against Sarvam's text show **how close each model comes to Sarvam**, not true accuracy, so Sarvam is left out of that table. `REAL_TRANSCRIPTS.md` puts every model's text side by side to compare by ear.

| Model | What it is |
|---|---|
| `indic-transcribe-core` | Bodhan AI, 1.2B. Writes English words in Indian script. Detects language. |
| `indic-transcribe-flex-mixed` | Bodhan AI, 1.2B, mixed mode. English words in Latin letters, like Sarvam codemix. |
| `sravaani-1.0` | IISc/ARTPARK, 430M, MIT licence. Does not detect language. |
| `whisper-large-v3-turbo` | OpenAI, via faster-whisper. MIT licence. Detects language. |
| `sarvam-saaras-v3` | The paid API we use today (optional; needs `SARVAM_API_KEY`). |

**Before running**
1. **Runtime → Change runtime type → T4 GPU.**
2. Upload `asr_benchmark_data.zip` to Google Drive in the folder **`MyDrive/asr-benchmark/`**.
3. **🔑 Secrets**: add `HF_TOKEN`, a Hugging Face Read token. Optionally add `SARVAM_API_KEY` for the Sarvam baseline. Switch on notebook access for both.
4. On Hugging Face, request access to `bodhan-ai/indic-transcribe-core`, `bodhan-ai/indic-transcribe-flex` and `ARTPARK-IISc/SraVaani-1.0`.

Then run the cells from top to bottom. Each model's results are saved to Drive as they are made, so if Colab disconnects, re-run from the top: finished pieces are skipped. One model failing does not stop the others.

**Scores** (lower is better): WER (words), CER (characters) and xCER. xCER is a "script-fair" CER: both texts are first written in Latin letters, so writing *brake* in Tamil letters is not counted as a full mistake. LID is the % of language detections that were right. RTF is compute seconds per audio second.
""")

code(r"""
# ---- Settings ----
ENGINES = [                       # remove any you don't want to run
    "indic-transcribe-core",
    "indic-transcribe-flex-mixed",
    "sravaani-1.0",
    "whisper-large-v3-turbo",
    "sarvam-saaras-v3",           # skipped automatically without SARVAM_API_KEY
]
PHONE_LINE = True                 # play the audio through a simulated 8 kHz phone line first
LIMIT = None                      # e.g. 20 to try each model on 20 pieces first
REDO = []                         # model names whose saved results to delete and run again
DRIVE_DIR = "/content/drive/MyDrive/asr-benchmark"
ALLOW_CPU = False                 # True only to try the notebook without a GPU (very slow)
LANGS = ["ta", "te", "kn", "ml", "en"]
""")

code(r"""
# ---- Data and GPU ----
import os, sys, json, zipfile, subprocess
from pathlib import Path
from google.colab import drive

drive.mount("/content/drive")
DRIVE = Path(DRIVE_DIR)
ZIP = DRIVE / "asr_benchmark_data.zip"
assert ZIP.exists(), f"Upload asr_benchmark_data.zip to {DRIVE}"
DATA = Path("/content/data")
if not (DATA / "manifest.jsonl").exists():
    zipfile.ZipFile(ZIP).extractall(DATA)
sys.path.insert(0, str(DATA))

# v2: the first run's Indic-Transcribe results were broken (decoder cache bug), so start clean.
RESULTS = DRIVE / ("results-phone-v2" if PHONE_LINE else "results-clean-v2")
RESULTS.mkdir(parents=True, exist_ok=True)
for name in REDO:                 # throw away a model's saved results to run it again
    (RESULTS / f"{name}.jsonl").unlink(missing_ok=True)
def nvidia_smi(query):
    # One nvidia-smi value, or "" when there is no NVIDIA GPU.
    try:
        return subprocess.run(["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True).stdout.strip()
    except FileNotFoundError:
        return ""

GPU_NAME = nvidia_smi("name")
if not GPU_NAME and not ALLOW_CPU:
    raise SystemExit("No GPU in this runtime. Runtime -> Change runtime type -> T4 GPU -> Save, "
                     "then run all cells again. (Not a TPU: these models need an NVIDIA GPU.)")
print("GPU:", GPU_NAME or "none (CPU only, slow)", nvidia_smi("memory.total"), "MB")
""")

code(r"""
# ---- Libraries (Colab already has torch and transformers) ----
!pip -q install indic_transliteration faster-whisper soundfile sentencepiece huggingface_hub
""")

code(r"""
# ---- Secrets ----
from google.colab import userdata
from huggingface_hub import login

HF_TOKEN = userdata.get("HF_TOKEN")
login(token=HF_TOKEN, add_to_git_credential=False)
try:
    SARVAM_API_KEY = userdata.get("SARVAM_API_KEY")
except Exception:
    SARVAM_API_KEY = None
print("Hugging Face: logged in.  Sarvam key:", "found" if SARVAM_API_KEY else "not set (Sarvam will be skipped)")
""")

code(r"""
# ---- Audio pieces (optionally through the phone line) ----
import benchlib, scoring
from benchlib import read_jsonl, run_engine

MANIFEST = read_jsonl(DATA / "manifest.jsonl")
CALLS = read_jsonl(DATA / "calls.jsonl")
if PHONE_LINE:
    AUDIO = Path("/content/phone")
    print("phone-line copies made:", benchlib.make_phone_copies(DATA, AUDIO))
else:
    AUDIO = DATA / "segments"
REAL_MANIFEST, REAL_CALLS = benchlib.prepare_real(DATA, AUDIO)
MANIFEST = MANIFEST + REAL_MANIFEST
print(f"{len(CALLS)} test calls, {sum(c['seconds'] for c in CALLS)/60:.1f} min; "
      f"{len(REAL_CALLS)} real recordings, {sum(c['seconds'] for c in REAL_CALLS)/60:.1f} min "
      f"(references: {sum(c.get('reference_source') == 'hand' for c in REAL_CALLS)} hand-checked, "
      f"{sum(c.get('reference_source') == 'sarvam' for c in REAL_CALLS)} from Sarvam); {len(MANIFEST)} pieces in all")
""")

code(r"""
# ---- Helpers: GPU memory and cleanup between models ----
import gc, torch

NOTES = {}
GPU_SYNC = torch.cuda.synchronize if torch.cuda.is_available() else None

def gpu_used_mb():
    out = nvidia_smi("memory.used")
    return int(out.splitlines()[0]) if out else None

def free(*names):
    for n in names:
        globals().pop(n, None)
    for mod in [m for m in sys.modules if m.split(".")[0] in ("indic_transcribe", "long_form")]:
        del sys.modules[mod]           # Core and Flex ship modules with the same names
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

def finish(name, extra=""):
    NOTES[name] = f"GPU memory used {gpu_used_mb()} MB. {extra}".strip()
    print(name, "->", NOTES[name])
""")

md(r"""
## Indic-Transcribe Core and Flex (Bodhan AI)
Each piece goes through one call that detects the language, limited to ta/te/kn/ml/en, and transcribes it in that language. This is what the product would do.

**`use_cache=False` is required.** Colab's transformers 5.x breaks this model's decoder cache, and the output turns into mixed-script garbage that loops until the token limit. That was seen on 2026-12-08. Without the cache the output is correct, at about 0.85 s per piece on a T4.
""")

code(r"""
from huggingface_hub import snapshot_download

def load_indic_transcribe(repo):
    model_dir = snapshot_download(repo, token=HF_TOKEN)
    sys.path.insert(0, model_dir)
    from indic_transcribe import IndicTranscribe
    device = "cuda" if torch.cuda.is_available() else "cpu"
    return IndicTranscribe.from_pretrained(model_dir, device=device), model_dir

def indic_transcribe_fn(asr, mode="native"):
    def fn(path):
        text, lid = asr.transcribe(path, mode=mode, return_lid=True, allowed_langs=LANGS,
                                   max_new_tokens=256, use_cache=False)
        return {"text": text, "language": lid.get("lang")}
    return fn

def looks_broken(text):
    # Leaked control tokens mean the decoder is misbehaving again.
    return "<|" in (text or "")

for name, repo, mode in [("indic-transcribe-core", "bodhan-ai/indic-transcribe-core", "native"),
                         ("indic-transcribe-flex-mixed", "bodhan-ai/indic-transcribe-flex", "mixed")]:
    if name not in ENGINES:
        continue
    try:
        asr, model_dir = load_indic_transcribe(repo)
        fn = indic_transcribe_fn(asr, mode)
        check = fn(str(AUDIO / Path(MANIFEST[2]["file"]).name))    # quick sanity check first
        print(f"{name} sanity check: {check}")
        if looks_broken(check["text"]):
            raise RuntimeError("output contains control tokens; decoder still broken, not running")
        run_engine(name, fn, MANIFEST, AUDIO, RESULTS, GPU_SYNC, LIMIT)
        finish(name)
    except Exception as exc:
        print(f"{name} could not run: {type(exc).__name__}: {exc}")
        NOTES[name] = f"could not run: {exc}"[:200]
    finally:
        free("asr")
        if "model_dir" in globals() and model_dir in sys.path:
            sys.path.remove(model_dir)
""")

md(r"""
## SraVaani-1.0 (IISc / ARTPARK)
This model has no language detection, so its LID columns stay blank.
""")

code(r"""
if "sravaani-1.0" in ENGINES:
    try:
        from transformers import AutoModel
        DEV = "cuda" if torch.cuda.is_available() else "cpu"
        srv = AutoModel.from_pretrained("ARTPARK-IISc/SraVaani-1.0", trust_remote_code=True,
                                        token=HF_TOKEN).to(DEV).eval()

        def sravaani_fn(path):
            with torch.inference_mode():
                hyps = srv.transcribe([path], return_hypotheses=True)
            h = hyps[0] if isinstance(hyps, (list, tuple)) else hyps
            if isinstance(h, (list, tuple)):  # some NeMo versions nest one more level
                h = h[0]
            return {"text": getattr(h, "text", h), "language": None}

        run_engine("sravaani-1.0", sravaani_fn, MANIFEST, AUDIO, RESULTS, GPU_SYNC, LIMIT)
        finish("sravaani-1.0")
    except Exception as exc:
        print(f"sravaani-1.0 could not run: {type(exc).__name__}: {exc}")
        NOTES["sravaani-1.0"] = f"could not run: {exc}"[:200]
    finally:
        free("srv")
""")

md(r"""
## Whisper large-v3-turbo (faster-whisper)
This is the speech server on Elakiya's branch. Language detection is Whisper's own and is not limited to our five languages.
""")

code(r"""
if "whisper-large-v3-turbo" in ENGINES:
    try:
        from faster_whisper import WhisperModel
        wm = WhisperModel("large-v3-turbo", device="cuda" if torch.cuda.is_available() else "cpu",
                          compute_type="float16" if torch.cuda.is_available() else "int8")

        def whisper_fn(path):
            # Pass samples, not the path: faster-whisper's own file decoding (PyAV)
            # failed on Colab with "open() got an unexpected keyword argument 'metadata_errors'".
            audio = benchlib.read_wav(path)
            segments, info = wm.transcribe(audio, beam_size=5, vad_filter=False,
                                           condition_on_previous_text=False)
            return {"text": " ".join(s.text.strip() for s in segments), "language": info.language}

        run_engine("whisper-large-v3-turbo", whisper_fn, MANIFEST, AUDIO, RESULTS, None, LIMIT)
        finish("whisper-large-v3-turbo")
    except Exception as exc:
        print(f"whisper-large-v3-turbo could not run: {type(exc).__name__}: {exc}")
        NOTES["whisper-large-v3-turbo"] = f"could not run: {exc}"[:200]
    finally:
        free("wm")
""")

md(r"""
## Sarvam saaras:v3, codemix (baseline, paid API)
The settings match the product: `saaras:v3`, `mode=codemix`, language left for Sarvam to detect. The full set is about 54 minutes of audio, so it costs a little Sarvam credit. Its RTF includes network time.
""")

code(r"""
import time, requests

if "sarvam-saaras-v3" in ENGINES and SARVAM_API_KEY:
    def sarvam_fn(path):
        for attempt in range(4):
            with open(path, "rb") as f:
                r = requests.post("https://api.sarvam.ai/speech-to-text",
                                  headers={"api-subscription-key": SARVAM_API_KEY},
                                  data={"model": "saaras:v3", "mode": "codemix", "language_code": "unknown"},
                                  files={"file": ("audio.wav", f, "audio/wav")}, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            body = r.json()
            return {"text": body.get("transcript", ""), "language": body.get("language_code")}
        r.raise_for_status()

    run_engine("sarvam-saaras-v3", sarvam_fn, MANIFEST, AUDIO, RESULTS, None, LIMIT)
    NOTES["sarvam-saaras-v3"] = "paid API; RTF includes network time"
elif "sarvam-saaras-v3" in ENGINES:
    print("Sarvam skipped: no SARVAM_API_KEY secret.")
""")

md(r"""
## Report
""")

code(r"""
import csv
from IPython.display import Markdown, display

report, summaries, per_call = benchlib.build_report(CALLS, RESULTS, NOTES)
header = (f"Audio: {'simulated phone line (8 kHz mu-law)' if PHONE_LINE else 'clean 16 kHz'}; "
          f"{len(CALLS)} computer-generated calls. GPU: "
          + (GPU_NAME or "none (CPU)") + "\n\n")
for source, title, exclude in [
    ("hand", "Real recordings, hand-checked references (true accuracy)", ()),
    ("sarvam", "Real recordings vs Sarvam's own transcript (closeness to Sarvam, not accuracy)",
     ("sarvam-saaras-v3",)),
]:
    group = [c for c in REAL_CALLS if c.get("reference_source") == source]
    if group:
        real_report, _, real_per_call = benchlib.build_report(group, RESULTS, NOTES, exclude)
        report += f"\n# {title}\n\n" + real_report.split("\n", 2)[2]
        for engine, rows in real_per_call.items():
            per_call.setdefault(engine, []).extend(rows)
(RESULTS / "REPORT.md").write_text(header + report, encoding="utf-8")
(RESULTS / "REAL_TRANSCRIPTS.md").write_text(benchlib.real_transcripts_markdown(REAL_CALLS, RESULTS),
                                            encoding="utf-8")
with open(RESULTS / "per_call.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["engine", "call", "language", "WER", "CER", "xCER", "call_language", "failed_pieces"])
    for engine, rows in per_call.items():
        for r in rows:
            w.writerow([engine, r["call"], r["language"],
                        round(100 * r["word_errors"] / max(r["words"], 1), 1),
                        round(100 * r["char_errors"] / max(r["chars"], 1), 1),
                        round(100 * r["xchar_errors"] / max(r["xchars"], 1), 1),
                        r["call_language"], r["failed_pieces"]])
display(Markdown(header + report))
print("Saved REPORT.md, REAL_TRANSCRIPTS.md and per_call.csv to", RESULTS)
""")

code(r"""
# ---- Real recordings: every model's text side by side ----
display(Markdown(benchlib.real_transcripts_markdown(REAL_CALLS, RESULTS)))
""")

code(r"""
# ---- Look at one test call side by side (change CALL to any call name) ----
CALL = next(c["call"] for c in CALLS if c["language"] == "ta")
ref = next(c for c in CALLS if c["call"] == CALL)["reference"]
print("REFERENCE:\n", ref, "\n")
for engine, rows in per_call.items():
    r = next((x for x in rows if x["call"] == CALL), None)
    if r:
        print(f"{engine}  (WER {100*r['word_errors']/max(r['words'],1):.1f}%):\n", r["hypothesis"], "\n")
""")

nb = {"cells": cells, "metadata": {
    "accelerator": "GPU", "colab": {"provenance": [], "gpuType": "T4"},
    "kernelspec": {"name": "python3", "display_name": "Python 3"},
    "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 0}
for c in nb["cells"]:
    c["source"] = [line + "\n" for line in c["source"].split("\n")]
    c["source"][-1] = c["source"][-1].rstrip("\n")
OUT.write_text(json.dumps(nb, indent=1, ensure_ascii=False), encoding="utf-8")
print("wrote", OUT, len(cells), "cells")
