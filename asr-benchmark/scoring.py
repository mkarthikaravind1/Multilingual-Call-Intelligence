"""Scoring for the speech-to-text benchmark (used by pack_calls.py and the notebook).

Three error rates, all corpus-level (total mistakes / total reference units),
lower is better:

    WER   word mistakes, after light clean-up (see normalize)
    CER   character mistakes, spaces ignored
    xCER  "script-fair" CER: every word is first written in Latin letters
          (ISO 15919 for Indian scripts), accents dropped. A model that writes
          the English word "brake" in Tamil letters is then only charged for
          the sound difference, not for using another script. It is
          approximate (Tamil script has no b/p or g/k difference), so read it
          next to CER, not instead of it.

Error rates are scored per call: the pieces' texts are joined in order and
compared with the call's whole reference transcript.

Language detection is scored against the call's main language (its main
script: Tamil/Telugu/Kannada/Malayalam letters -> ta/te/kn/ml, Latin only ->
en), two ways: per piece, and per call by majority vote over its pieces
(like the product's language lock). A short all-English piece inside a Tamil
call ("Good morning sir") counts as wrong per piece, so per-piece numbers
are a little pessimistic.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

LANGS = ("ta", "te", "kn", "ml", "en")

# Unicode blocks of the four Indian scripts we expect.
_BLOCKS = {
    "ta": (0x0B80, 0x0BFF),
    "te": (0x0C00, 0x0C7F),
    "kn": (0x0C80, 0x0CFF),
    "ml": (0x0D00, 0x0D7F),
}
_ZERO_WIDTH = re.compile("[​-‍﻿]")
_SPACES = re.compile(r"\s+")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")


def char_script(ch: str) -> str | None:
    cp = ord(ch)
    for lang, (lo, hi) in _BLOCKS.items():
        if lo <= cp <= hi:
            return lang
    if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
        return "latin"
    return None


def _script_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for ch in text:
        s = char_script(ch)
        if s:
            counts[s] += 1
    return counts


def line_language(text: str) -> str:
    """Main language of a line from its letters: an Indian script wins over Latin."""
    counts = _script_counts(text)
    indic = {k: v for k, v in counts.items() if k != "latin"}
    return max(indic, key=indic.get) if indic else "en"


def is_code_mixed(text: str) -> bool:
    """An Indian-script line that also has English words in Latin letters."""
    counts = _script_counts(text)
    return any(k != "latin" for k in counts) and bool(_LATIN_WORD.search(text))


def normalize_language(code: str | None) -> str | None:
    """'ta-IN', 'TA', 'tamil' -> 'ta'; anything else unchanged (lower case)."""
    if not code:
        return None
    code = code.strip().lower()
    names = {"tamil": "ta", "telugu": "te", "kannada": "kn", "malayalam": "ml", "english": "en"}
    if code in names:
        return names[code]
    return code.split("-")[0].split("_")[0]


def normalize(text: str) -> str:
    """NFC, no zero-width marks, hyphens split words, no punctuation, lower case."""
    text = unicodedata.normalize("NFC", text or "")
    text = _ZERO_WIDTH.sub("", text)
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch in "-‐‑‒–—":
            out.append(" ")
        elif cat.startswith("P") or cat.startswith("S"):
            out.append(" ")
        else:
            out.append(ch)
    return _SPACES.sub(" ", "".join(out)).strip().lower()


_SCHEMES = None


def _schemes():
    global _SCHEMES
    if _SCHEMES is None:
        from indic_transliteration import sanscript  # pip install indic_transliteration

        _SCHEMES = (sanscript, {
            "ta": sanscript.TAMIL, "te": sanscript.TELUGU,
            "kn": sanscript.KANNADA, "ml": sanscript.MALAYALAM,
        })
    return _SCHEMES


def romanize(text: str) -> str:
    """Write every word in plain Latin letters (ISO 15919, accents dropped)."""
    sanscript, schemes = _schemes()
    words = []
    for word in normalize(text).split():
        lang = line_language(word)
        if lang in schemes and any(char_script(c) == lang for c in word):
            word = sanscript.transliterate(word, schemes[lang], sanscript.ISO)
        word = unicodedata.normalize("NFKD", word)
        word = "".join(c for c in word if not unicodedata.combining(c))
        words.append(word.lower())
    return " ".join(words)


def edit_distance(a: list, b: list) -> int:
    """Levenshtein distance between two sequences."""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def word_errors(reference: str, hypothesis: str) -> tuple[int, int]:
    ref, hyp = normalize(reference).split(), normalize(hypothesis).split()
    return edit_distance(ref, hyp), len(ref)


def char_errors(reference: str, hypothesis: str) -> tuple[int, int]:
    ref = list(normalize(reference).replace(" ", ""))
    hyp = list(normalize(hypothesis).replace(" ", ""))
    return edit_distance(ref, hyp), len(ref)


def script_fair_char_errors(reference: str, hypothesis: str) -> tuple[int, int]:
    ref = list(romanize(reference).replace(" ", ""))
    hyp = list(romanize(hypothesis).replace(" ", ""))
    return edit_distance(ref, hyp), len(ref)


def score_call(call: dict, pieces: list[dict]) -> dict:
    """call: a calls.jsonl row. pieces: that call's results in order, each
    {"text", "language", "compute_seconds", "error"}."""
    text = " ".join((p.get("text") or "").strip() for p in pieces)
    we, wn = word_errors(call["reference"], text)
    ce, cn = char_errors(call["reference"], text)
    xe, xn = script_fair_char_errors(call["reference"], text)
    detected = [normalize_language(p.get("language")) for p in pieces]
    detected = [d for d in detected if d]
    vote = max(set(detected), key=detected.count) if detected else None
    return {
        "call": call["call"], "dataset": call["dataset"], "language": call["language"],
        "code_mixed": call["code_mixed"], "seconds": call["seconds"],
        "compute_seconds": sum(p.get("compute_seconds") or 0.0 for p in pieces),
        "word_errors": we, "words": wn, "char_errors": ce, "chars": cn,
        "xchar_errors": xe, "xchars": xn,
        "pieces_with_language": len(detected),
        "pieces_language_correct": sum(d == call["language"] for d in detected),
        "call_language": vote,
        "failed_pieces": sum(bool(p.get("error")) for p in pieces),
        "pieces": len(pieces),
        "hypothesis": text,
    }


def summarize(scored: list[dict]) -> dict[str, dict]:
    """Totals per group: 'all', each language, and 'code-mixed' calls."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for s in scored:
        groups["all"].append(s)
        groups[s["language"]].append(s)
        if s["code_mixed"]:
            groups["code-mixed"].append(s)
    out = {}
    for name, rows in groups.items():
        def rate(err: str, n: str) -> float:
            total = sum(r[n] for r in rows)
            return round(100 * sum(r[err] for r in rows) / total, 1) if total else float("nan")

        with_lang = sum(r["pieces_with_language"] for r in rows)
        voted = [r for r in rows if r["call_language"]]
        audio = sum(r["seconds"] for r in rows)
        out[name] = {
            "calls": len(rows),
            "failed_pieces": sum(r["failed_pieces"] for r in rows),
            "WER": rate("word_errors", "words"),
            "CER": rate("char_errors", "chars"),
            "xCER": rate("xchar_errors", "xchars"),
            "LID_piece": round(100 * sum(r["pieces_language_correct"] for r in rows) / with_lang, 1)
            if with_lang else None,
            "LID_call": round(100 * sum(r["call_language"] == r["language"] for r in voted) / len(voted), 1)
            if voted else None,
            "RTF": round(sum(r["compute_seconds"] for r in rows) / audio, 3) if audio else None,
        }
    return out


GROUP_ORDER = ["all", "ta", "te", "kn", "ml", "en", "code-mixed"]


def markdown_report(summaries: dict[str, dict], notes: dict[str, str] | None = None) -> str:
    """summaries: engine name -> summarize() output."""
    notes = notes or {}
    lines = ["# Speech-to-text benchmark", ""]
    lines += [
        "Lower is better for WER, CER and xCER (script-fair CER), in %. LID_piece / LID_call: % of",
        "audio pieces / whole calls whose language was detected correctly (blank: the model does",
        "not detect language). RTF: compute seconds per second of audio (lower is faster).",
        "Columns are the call's main language; every ta/te/kn/ml call is also code-mixed with English.",
        "",
    ]
    for metric in ("WER", "CER", "xCER", "LID_piece", "LID_call"):
        lines.append(f"## {metric}")
        lines.append("")
        lines.append("| Model | " + " | ".join(GROUP_ORDER) + " |")
        lines.append("|---|" + "---|" * len(GROUP_ORDER))
        for engine, summary in summaries.items():
            cells = []
            for g in GROUP_ORDER:
                v = summary.get(g, {}).get(metric)
                cells.append("" if v is None or v != v else f"{v}")
            lines.append(f"| {engine} | " + " | ".join(cells) + " |")
        lines.append("")
    lines.append("## Speed and failures")
    lines.append("")
    lines.append("| Model | calls | failed pieces | RTF | notes |")
    lines.append("|---|---|---|---|---|")
    for engine, summary in summaries.items():
        a = summary.get("all", {})
        lines.append(
            f"| {engine} | {a.get('calls')} | {a.get('failed_pieces')} | {a.get('RTF')} | {notes.get(engine, '')} |"
        )
    lines.append("")
    return "\n".join(lines)
