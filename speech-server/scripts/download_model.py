"""Download the speech-to-text model into the project's models/ folder, once.

After this the speech server runs with no internet and no API: the model's
weights and its code are both in the folder.

    pip install huggingface_hub
    set HF_TOKEN=<a Hugging Face Read token>      (PowerShell: $env:HF_TOKEN = "...")
    python scripts/download_model.py                       # Flex -> ../models/indic-transcribe-flex
    python scripts/download_model.py --model core          # Core -> ../models/indic-transcribe-core

The models are gated: accept their terms on Hugging Face with the account the
token belongs to first. The models/ folder is git-ignored (about 4.6 GB each).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPOS = {
    "flex": "bodhan-ai/indic-transcribe-flex",
    "core": "bodhan-ai/indic-transcribe-core",
}
DEFAULT_DIR = Path(__file__).resolve().parents[2] / "models"


def main() -> int:
    parser = argparse.ArgumentParser(description="Download an Indic-Transcribe model folder.")
    parser.add_argument("--model", choices=sorted(REPOS), default="flex")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DIR, help=f"default: {DEFAULT_DIR}")
    args = parser.parse_args()

    token = os.environ.get("HF_TOKEN")
    if not token:
        print("Set HF_TOKEN to a Hugging Face Read token first.", file=sys.stderr)
        return 1
    from huggingface_hub import snapshot_download

    target = args.dest / f"indic-transcribe-{args.model}"
    print(f"Downloading {REPOS[args.model]} to {target} ...")
    # The repository also holds the same model as a NeMo checkpoint (about
    # 5 GB more) and pictures; the server needs neither.
    snapshot_download(
        REPOS[args.model],
        local_dir=str(target),
        token=token,
        ignore_patterns=["nemo/*", "*.nemo", "*.png"],
    )
    print(f"Done. Set MODEL_NAME_OR_PATH={target} for the speech server.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
