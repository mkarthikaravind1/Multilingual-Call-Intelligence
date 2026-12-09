"""Does Flex text give the same AI results as Sarvam text?

For each of the 50 labelled benchmark calls, the product's own complaint
detection and sentiment analysis (the same code and prompts as a live call,
on Groq) are run on the call as Sarvam heard it and as Flex heard it (the
Colab phone-line outputs in results/). Both are scored against the call's
labels and against each other.

Run from backend/ with the backend's environment (WSL), so `app` imports:

    cd backend
    PYTHONPATH=. pyannote-env/bin/python ../asr-benchmark/compare_ai_results.py

Groq keys: GROQ_API_KEY from the root .env, then GROQ_API_KEY_2,
GROQ_API_KEY_3, ... from asr-benchmark/.env.groq-keys (git-ignored; not in the
root .env, whose settings refuse unknown names and would stop the backend). When a key reaches its daily limit
the next one is used. Results are saved after every call
(results/ai-compare.jsonl), so a run stopped by the limits carries on where
it left off the next time. Keys are never printed.

Limits of the comparison: the transcripts have no speaker labels (the
benchmark pieces are not marked ICR/customer), so every line is analysed as
the customer's, the same for both. Summaries are not compared: there is no
label to score them against.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import zipfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCES = {
    "sarvam": HERE / "results" / "sarvam-saaras-v3.jsonl",
    "flex": HERE / "results" / "indic-transcribe-flex-mixed.jsonl",
}
OUT = HERE / "results" / "ai-compare.jsonl"
REPORT = HERE / "results" / "AI_COMPARE.md"
# A wait longer than this is a daily limit: move to the next key.
_DAILY_LIMIT_SECONDS = 90.0


def groq_keys(env_file: Path) -> list[str]:
    keys = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*GROQ_API_KEY(?:_(\d+))?\s*=\s*(.*)$", line)
        if m:
            value = m.group(2).strip().strip('"').strip("'")
            if value and not value.startswith("replace-with"):
                keys[int(m.group(1) or 1)] = value
    return [keys[n] for n in sorted(keys)]


def call_texts(path: Path) -> dict[str, list[str]]:
    pieces = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("text") and not row.get("error"):
            pieces[row["call"]].append((row["order"], row["text"].strip()))
    return {call: [t for _, t in sorted(p)] for call, p in pieces.items()}


class RotatingLLMClient:
    """The product's Groq client, over several keys in turn."""

    def __init__(self, keys: list[str], settings):
        from groq import Groq

        from app.ai.llm.groq_client import GroqLLMClient

        self._clients = []
        for key in keys:
            client = GroqLLMClient(max_retries=0)
            client._client = Groq(api_key=key, max_retries=0, timeout=settings.groq_timeout_seconds)
            self._clients.append(client)
        self._current = 0
        self.requests = 0

    def complete(self, request):
        from app.ai.llm.client import LLMRateLimitedError

        while self._current < len(self._clients):
            try:
                self.requests += 1
                return self._clients[self._current].complete(request)
            except LLMRateLimitedError as exc:
                wait = exc.retry_after_seconds
                if wait is not None and wait <= _DAILY_LIMIT_SECONDS:
                    time.sleep(wait + 1)  # a per-minute limit: wait and try again
                    continue
                self._current += 1
                if self._current < len(self._clients):
                    print(f"  key {self._current} reached its limit; using key {self._current + 1}", flush=True)
        raise SystemExit("Every Groq key has reached its limit. Run again later: finished calls are kept.")

    def report_unusable(self, response, reason: str) -> None:
        """As LLMClient: only a client that keeps a log cares."""


def conversation(name: str, lines: list[str], language: str):
    from app.domain.conversation import Conversation
    from app.domain.utterance import SpeakerRole, Utterance

    conv = Conversation(call_id=f"compare-{name}")
    for i, text in enumerate(lines):
        conv.add_utterance(Utterance(
            utterance_id=f"u{i + 1}", transcript=text, speaker_role=SpeakerRole.CUSTOMER,
            languages=(language,), start_time=float(i), end_time=i + 0.5,
        ))
    return conv


def load_done() -> dict[tuple[str, str], dict]:
    if not OUT.exists():
        return {}
    rows = [json.loads(l) for l in OUT.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {(r["call"], r["source"]): r for r in rows}


def report(labels: dict[str, dict], done: dict[tuple[str, str], dict]) -> str:
    calls = sorted(c for c in labels if all((c, s) in done for s in SOURCES))
    out = [
        "# AI results: Flex text vs Sarvam text",
        "",
        f"{len(calls)} of {len(labels)} labelled calls analysed with both. Same product code and prompts "
        "for both; every line analysed as the customer's (no speaker labels).",
        "",
        "| | Sarvam | Flex |",
        "|---|---|---|",
    ]

    def stats(source, subset):
        both = either = multi_ok = multi_n = sent_ok = side_ok = sent_n = 0
        for c in subset:
            exp, got = set(labels[c]["categories"]), set(done[(c, source)]["categories"])
            both += len(exp & got); either += len(exp | got)
            if len(exp) >= 2:
                multi_n += 1; multi_ok += exp <= got
            if labels[c]["sentiment"]:
                sent_n += 1
                sent_ok += done[(c, source)]["sentiment"] == labels[c]["sentiment"]
                side_ok += _negative(done[(c, source)]["sentiment"]) == _negative(labels[c]["sentiment"])
        pct = lambda a, b: f"{100 * a / b:.0f}% ({a}/{b})" if b else "-"
        return pct(both, either), pct(multi_ok, multi_n), pct(sent_ok, sent_n), pct(side_ok, sent_n)

    s, f = stats("sarvam", calls), stats("flex", calls)
    for name, a, b in zip(
        ["Complaint categories right (SRD 92%)", "All categories on multi-category calls (SRD 88%)",
         "Sentiment exactly right (SRD 90%)", "Sentiment right side (negative or not)"], s, f):
        out.append(f"| {name} | {a} | {b} |")

    same_cat = sum(set(done[(c, "sarvam")]["categories"]) == set(done[(c, "flex")]["categories"]) for c in calls)
    same_sent = sum(done[(c, "sarvam")]["sentiment"] == done[(c, "flex")]["sentiment"] for c in calls)
    out += ["", f"Flex and Sarvam gave the same categories on {same_cat} of {len(calls)} calls "
            f"and the same sentiment on {same_sent} of {len(calls)}.", "",
            "## By language", "", "| Language | Calls | Categories Sarvam | Categories Flex | Sentiment Sarvam | Sentiment Flex |",
            "|---|---|---|---|---|---|"]
    by_lang = defaultdict(list)
    for c in calls:
        by_lang[labels[c]["language"]].append(c)
    for lang in sorted(by_lang):
        s, f = stats("sarvam", by_lang[lang]), stats("flex", by_lang[lang])
        out.append(f"| {lang} | {len(by_lang[lang])} | {s[0]} | {f[0]} | {s[2]} | {f[2]} |")
    out += ["", "## Calls where they differ", "", "| Call | Expected | Sarvam | Flex |", "|---|---|---|---|"]
    for c in calls:
        a, b = done[(c, "sarvam")], done[(c, "flex")]
        if set(a["categories"]) != set(b["categories"]) or a["sentiment"] != b["sentiment"]:
            fmt = lambda cats, sent: f"{', '.join(sorted(cats)) or '-'}; {sent}"
            out.append(f"| {c} | {fmt(labels[c]['categories'], labels[c]['sentiment'])} | "
                       f"{fmt(a['categories'], a['sentiment'])} | {fmt(b['categories'], b['sentiment'])} |")
    return "\n".join(out) + "\n"


def _negative(label: str | None) -> bool | None:
    from app.domain.sentiment import SentimentLabel

    return None if not label else SentimentLabel(label).is_negative


def main() -> int:
    parser = argparse.ArgumentParser(description="Flex vs Sarvam text through the AI analysis.")
    parser.add_argument("--limit", type=int, help="analyse at most this many more calls")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()

    with zipfile.ZipFile(HERE / "dist" / "asr_benchmark_data.zip") as z:
        labels = {r["call"]: r for r in map(json.loads, z.read("calls.jsonl").decode().splitlines())}
    texts = {name: call_texts(path) for name, path in SOURCES.items()}
    done = load_done()

    if not args.report_only:
        from app.composition.providers import create_complaint_provider, create_sentiment_provider
        from app.core.config import get_settings

        keys = groq_keys(ROOT / ".env")
        extra = HERE / ".env.groq-keys"
        if extra.exists():
            keys += [k for k in groq_keys(extra) if k not in keys]
        if not keys:
            raise SystemExit("No Groq key: GROQ_API_KEY in the root .env, more in asr-benchmark/.env.groq-keys.")
        print(f"{len(keys)} Groq key(s) found.", flush=True)
        settings = get_settings()
        llm = RotatingLLMClient(keys, settings)
        complaints = create_complaint_provider(llm, settings)
        sentiment = create_sentiment_provider(llm, settings)

        todo = [c for c in sorted(labels) if any((c, s) not in done for s in SOURCES)]
        for call in todo[: args.limit]:
            for source in SOURCES:
                if (call, source) in done:
                    continue
                lines = texts[source].get(call, [])
                conv = conversation(call, lines, labels[call]["language"])
                cats = sorted({d.category for d in complaints.detect(conv)})
                sent = sentiment.analyze(conv).label.value
                row = {"call": call, "source": source, "categories": cats, "sentiment": sent}
                with OUT.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                done[(call, source)] = row
                print(f"{call} [{source}]: {', '.join(cats) or 'no complaints'}; {sent}", flush=True)
        print(f"{llm.requests} Groq requests.", flush=True)

    text = report(labels, done)
    REPORT.write_text(text, encoding="utf-8")
    print("\n" + text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
