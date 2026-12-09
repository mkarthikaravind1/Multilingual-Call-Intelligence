# Speech-to-text benchmark: Sarvam vs open-source models

The benchmark compares Sarvam `saaras:v3` (codemix) with open-source models that could replace it:
- Indic-Transcribe Core
- Indic-Transcribe Flex in mixed mode
- SraVaani-1.0
- Whisper large-v3-turbo

The research behind the choice is in [../docs/open-source-asr-alternatives-2026-12-08.md](../docs/open-source-asr-alternatives-2026-12-08.md).

## Steps

1. **Pack the test calls**, from the repository root, using the standard library only:

   ```
   python asr-benchmark/pack_calls.py
   ```

   This reads the 50 labelled calls from the three team branches, without checking them out or merging them. It cuts each call at its pauses and writes `asr-benchmark/dist/asr_benchmark_data.zip`: 929 pieces, 54 minutes, about 85 MB. `dist/` is ignored by git. The zip also holds the 8 real recordings, about 1 MB.
2. **Upload** the zip to Google Drive, in `MyDrive/asr-benchmark/`.
3. **Open the notebook in Google Colab**: `asr_benchmark.ipynb` (File → Upload notebook). Choose a T4 GPU runtime, add the `HF_TOKEN` secret (and `SARVAM_API_KEY` if you want the Sarvam baseline), then run all cells.
4. **Read the results** in `MyDrive/asr-benchmark/results-phone/`: `REPORT.md`, `per_call.csv`, and one `<model>.jsonl` of raw outputs per model.

## What is measured

- **Phone line:** every piece first goes through a simulated phone line, 300–3400 Hz at 8 kHz with G.711 μ-law and back to 16 kHz, as audio arrives from Asterisk. Set `PHONE_LINE = False` in the notebook for clean audio.
- **Error rates:** WER, CER and xCER, a script-fair CER computed after writing both texts in Latin letters. Each call's pieces are joined and scored against the whole reference transcript, grouped by the call's main language (ta, te, kn, ml, en). Every Indian-language call is code-mixed with English.
- **Language detection:** the share of pieces, and of whole calls by majority vote, whose language was detected correctly.
- **Speed and GPU memory:** RTF is compute seconds per audio second.

## Limits

- **Computer-generated voices:** the test audio is edge-tts, not real callers. It ranks the models, but real calls will score worse.
- **Number words:** references write numbers as words, so models that write digits (Flex mixed mode) are charged for it.
- **Real recordings:** the zip also holds the 8 real phone recordings from `test-audio/` (6 noisy clips, post-service and pre-booking calls), as `real/real_*.mp3`. The notebook decodes them, cuts them into pieces of at most 25 s, and runs them without phone simulation. Their references are Sarvam's own transcripts, made by `make_sarvam_references.py` into `test-audio/real-references-sarvam/` (uses the `.env` key, about 5 minutes of audio). Scores against them measure closeness to Sarvam, not accuracy, so Sarvam is left out of that table. A hand-checked transcript in `test-audio/real-references/<name>.txt` replaces Sarvam's after a repack. `REAL_TRANSCRIPTS.md` shows every model's text side by side. The recordings contain customers' details; with the user's OK, they go to Google Drive and Colab.

## Tests

```
pip install numpy scipy indic_transliteration pytest
python -m pytest asr-benchmark/test_benchmark.py -q
```
