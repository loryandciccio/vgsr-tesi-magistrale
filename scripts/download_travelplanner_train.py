"""Download only the pinned official train CSV; never overwrite an existing file."""

import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen

from autonomous_llm_planning.travelplanner import DATASET_REVISION, TRAIN_SHA256

TRAIN_URL = (
    "https://huggingface.co/datasets/osunlp/TravelPlanner/resolve/"
    f"{DATASET_REVISION}/train.csv"
)
DEFAULT_OUTPUT = Path("data/travelplanner/train.csv")


def download_train(destination: Path = DEFAULT_OUTPUT) -> Path:
    """Reuse an identical file or fetch and verify bytes before creating it."""
    if destination.exists():
        if hashlib.sha256(destination.read_bytes()).hexdigest() != TRAIN_SHA256:
            raise FileExistsError("Destination exists with a different SHA-256")
        return destination

    with urlopen(TRAIN_URL, timeout=60) as response:
        raw = response.read()
    if hashlib.sha256(raw).hexdigest() != TRAIN_SHA256:
        raise ValueError("Downloaded train CSV does not match the pinned SHA-256")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as output:
        output.write(raw)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    path = download_train(args.output)
    print(f"Verified {path} (SHA-256 {TRAIN_SHA256})")


if __name__ == "__main__":
    main()
