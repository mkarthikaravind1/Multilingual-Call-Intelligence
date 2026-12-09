"""Checks for the benchmark's scoring and helpers (no models, no GPU).

    pip install numpy scipy indic_transliteration pytest
    python -m pytest asr-benchmark/test_benchmark.py -q
"""

import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import benchlib  # noqa: E402
import scoring  # noqa: E402


def test_normalize_splits_hyphens_and_drops_punctuation():
    assert scoring.normalize("Service-க்காக call, பண்ணுங்க Sir!") == "service க்காக call பண்ணுங்க sir"


def test_line_language_and_code_mixing():
    assert scoring.line_language("Good morning sir") == "en"
    assert scoring.line_language("வண்டி brake சரியா work ஆகல") == "ta"
    assert scoring.line_language("എന്റെ car-ന്റെ service") == "ml"
    assert scoring.is_code_mixed("வண்டி brake சரியா")
    assert not scoring.is_code_mixed("வண்டி சரியா")
    assert not scoring.is_code_mixed("Good morning sir")


def test_normalize_language_codes():
    assert scoring.normalize_language("ta-IN") == "ta"
    assert scoring.normalize_language("Tamil") == "ta"
    assert scoring.normalize_language(None) is None


def test_exact_match_scores_zero():
    text = "வண்டி brake சரியா work ஆகல sir"
    assert scoring.word_errors(text, text)[0] == 0
    assert scoring.char_errors(text, text)[0] == 0
    assert scoring.script_fair_char_errors(text, text)[0] == 0


def test_script_fair_cer_forgives_script_choice():
    ref = "வண்டி brake சரியா இல்ல"
    hyp = "வண்டி ப்ரேக் சரியா இல்ல"      # English word written in Tamil letters
    ce, cn = scoring.char_errors(ref, hyp)
    xe, xn = scoring.script_fair_char_errors(ref, hyp)
    assert xe / xn < ce / cn


def test_romanize_gives_latin_letters():
    out = scoring.romanize("வணக்கம் sir")
    assert out.isascii() and out.endswith("sir")


def test_score_call_and_summary():
    call = {"call": "c1", "dataset": "d", "language": "ta", "code_mixed": True,
            "reference": "வணக்கம் sir brake சரியா", "seconds": 4.0}
    pieces = [
        {"order": 1, "text": "வணக்கம் sir", "language": "ta-IN", "compute_seconds": 0.5},
        {"order": 2, "text": "brake சரியா", "language": "en", "compute_seconds": 0.5},
    ]
    s = scoring.score_call(call, pieces)
    assert s["word_errors"] == 0 and s["pieces_language_correct"] == 1
    summary = scoring.summarize([s])
    assert summary["all"]["WER"] == 0.0
    assert summary["ta"]["LID_piece"] == 50.0
    assert summary["code-mixed"]["RTF"] == 0.25
    report = scoring.markdown_report({"m": summary})
    assert "| m |" in report


def test_mulaw_roundtrip_is_close_but_lossy():
    x = np.linspace(-0.9, 0.9, 1000).astype(np.float32)
    y = benchlib.mulaw_roundtrip(x)
    assert np.max(np.abs(y - x)) < 0.05
    assert not np.allclose(x, y)


def test_phone_line_removes_high_frequencies():
    t = np.arange(16000) / 16000
    low = np.sin(2 * np.pi * 1000 * t) * 0.5
    high = np.sin(2 * np.pi * 6000 * t) * 0.5
    out_low, out_high = benchlib.phone_line(low), benchlib.phone_line(high)
    assert len(out_low) == len(low)
    assert np.std(out_high) < 0.05 * np.std(out_low)


@pytest.fixture
def packed(tmp_path):
    zip_path = HERE / "dist" / "asr_benchmark_data.zip"
    if not zip_path.exists():
        pytest.skip("run pack_calls.py first")
    with zipfile.ZipFile(zip_path) as z:
        manifest = [json.loads(line) for line in z.read("manifest.jsonl").decode("utf-8").splitlines()]
        calls = [json.loads(line) for line in z.read("calls.jsonl").decode("utf-8").splitlines()]
        first = [r for r in manifest if r["call"] == calls[0]["call"]]
        for r in first:
            z.extract(r["file"], tmp_path)
    # A manifest of the first call only, so tests touch a few files.
    (tmp_path / "manifest.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in first), encoding="utf-8")
    return tmp_path, calls, first


def test_packed_data_is_consistent(packed):
    _, calls, first = packed
    assert len(calls) == 50
    assert {c["language"] for c in calls} == {"ta", "te", "kn", "ml", "en"}
    assert [r["order"] for r in first] == list(range(1, len(first) + 1))
    assert all(r["seconds"] < 45 for r in first)


def test_runner_resumes_and_records_errors(packed, tmp_path):
    data, calls, first = packed
    phone = tmp_path / "phone"
    assert benchlib.make_phone_copies(data, phone) == len(first)
    assert benchlib.make_phone_copies(data, phone) == 0  # already there
    calls_seen = []

    def engine(path):
        calls_seen.append(path)
        if len(calls_seen) == 2:
            raise RuntimeError("boom")
        return {"text": "hello", "language": "en"}

    results = tmp_path / "results"
    out = benchlib.run_engine("mock", engine, first, phone, results, limit=3)
    assert len(benchlib.read_jsonl(out)) == 3
    benchlib.run_engine("mock", engine, first, phone, results)  # resumes, no repeats
    rows = benchlib.read_jsonl(out)
    assert len(rows) == len(first) == len({r["segment"] for r in rows})
    assert sum(1 for r in rows if r["error"]) == 1

    report, summaries, per_call = benchlib.build_report(calls, results)
    assert summaries["mock"]["all"]["calls"] == 1
    assert summaries["mock"]["all"]["failed_pieces"] == 1
    assert "## WER" in report


def test_cut_long_keeps_pieces_short_and_cuts_at_quiet_points():
    sr = benchlib.SAMPLE_RATE
    loud = np.full(sr * 12, 0.3, dtype=np.float32)
    quiet = np.zeros(sr // 2, dtype=np.float32)
    audio = np.concatenate([loud, quiet, loud, quiet, loud, quiet, loud])  # ~49.5 s
    pieces = benchlib.cut_long(audio)
    assert sum(len(p) for p in pieces) == len(audio)
    assert all(len(p) <= 25 * sr for p in pieces)
    # every cut except the end lands inside a quiet gap
    edge = 0
    for p in pieces[:-1]:
        edge += len(p)
        assert audio[edge] == 0.0


def test_prepare_real_and_side_by_side(tmp_path, monkeypatch):
    sr = benchlib.SAMPLE_RATE
    data = tmp_path / "data"
    data.mkdir()
    (data / "real.jsonl").write_text(
        json.dumps({"call": "real_a", "dataset": "real", "file": "real/real_a.mp3",
                    "reference": None, "language": None, "code_mixed": False}) + "\n"
        + json.dumps({"call": "real_b", "dataset": "real", "file": "real/real_b.mp3",
                      "reference": "வணக்கம் sir", "language": "ta", "code_mixed": True}) + "\n",
        encoding="utf-8")
    monkeypatch.setattr(benchlib, "decode_to_16k", lambda src: np.full(sr * 30, 0.1, dtype=np.float32))
    audio_dir = tmp_path / "audio"
    manifest, calls = benchlib.prepare_real(data, audio_dir)
    assert {r["call"] for r in manifest} == {"real_a", "real_b"}
    assert all((audio_dir / Path(r["file"]).name).exists() for r in manifest)

    results = tmp_path / "results"
    benchlib.run_engine("mock", lambda p: {"text": "வணக்கம் sir", "language": "ta"}, manifest, audio_dir, results)
    _, summaries, per_call = benchlib.build_report(calls, results)
    assert summaries["mock"]["all"]["calls"] == 1          # only the one with a reference is scored
    md = benchlib.real_transcripts_markdown(calls, results)
    assert "## real_a" in md and "## real_b" in md and "**mock**" in md


def test_build_report_can_leave_out_an_engine(tmp_path):
    call = {"call": "real_x", "dataset": "real", "language": "ta", "code_mixed": False,
            "reference": "வணக்கம்", "reference_source": "sarvam", "seconds": 1.0}
    results = tmp_path / "results"
    results.mkdir()
    for engine in ("sarvam-saaras-v3", "other"):
        (results / f"{engine}.jsonl").write_text(json.dumps(
            {"segment": "real_x__01", "call": "real_x", "order": 1, "text": "வணக்கம்",
             "language": "ta", "compute_seconds": 0.1, "error": None}) + "\n", encoding="utf-8")
    _, summaries, _ = benchlib.build_report([call], results, exclude=("sarvam-saaras-v3",))
    assert list(summaries) == ["other"]
    assert "Sarvam's transcript, not hand-checked" in benchlib.real_transcripts_markdown([call], results)
